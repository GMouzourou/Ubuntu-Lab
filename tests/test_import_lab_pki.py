import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml
from ansible.errors import AnsibleError
from ansible.parsing.vault import VaultLib, VaultSecret
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from action_plugins.lab_rke2_token import ensure_token
from scripts.import_lab_pki import import_intermediates


ROOT = Path(__file__).resolve().parents[1]
VAULT_PASSWORD = b"synthetic-vault-password"
KEY_PASSWORD = b"synthetic-key-password"


class ImportLabPKITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = {}
        cls.certs = {}
        now = datetime.now(timezone.utc)
        for role, length in (("root", 2), ("rke2", 1), ("workload", 0), ("other", 2)):
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            cls.keys[role] = key
            name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, role)])
            root = length == 2
            cls.certs[role] = (
                x509.CertificateBuilder().subject_name(name)
                .issuer_name(name if root else cls.certs["root"].subject)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=2))
                .add_extension(x509.BasicConstraints(ca=True, path_length=length), critical=True)
                .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False),
                               critical=True)
                .sign(key if root else cls.keys["root"], hashes.SHA256())
            )

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.path = self.directory / "vault.yml"
        self.rke2 = self.directory / "rke2.key"
        self.workload = self.directory / "workload.key"
        self.vault = VaultLib([("lab", VaultSecret(VAULT_PASSWORD))])
        self.original = {"applications": {"domain_admin_password": "synthetic-admin"},
                         "external_dns": {"external_dns_password": "synthetic-machine"}}
        self.store(self.original)
        for role in ("root", "rke2", "workload"):
            name = "root-ca.pem" if role == "root" else f"{role}-intermediate-ca.pem"
            (self.directory / name).write_bytes(self.certs[role].public_bytes(serialization.Encoding.PEM))
        for role, path in (("rke2", self.rke2), ("workload", self.workload)):
            path.write_bytes(self.keys[role].private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.BestAvailableEncryption(KEY_PASSWORD),
            ))

    def store(self, data):
        self.path.write_bytes(self.vault.encrypt(yaml.safe_dump(data).encode(), vault_id="lab"))

    def run_import(self, rke2=None, workload=None, vault_password=VAULT_PASSWORD):
        return import_intermediates(
            self.path, self.directory, rke2 or self.rke2, workload or self.workload,
            lambda message: vault_password if message == "Vault password: " else KEY_PASSWORD,
        )

    def test_import_preserves_sections_and_identity_and_supports_bootstrap(self):
        self.assertTrue(self.run_import())
        ciphertext = self.path.read_bytes()
        self.assertTrue(ciphertext.startswith(b"$ANSIBLE_VAULT;1.2;AES256;lab"))
        self.assertNotIn(b"PRIVATE KEY", ciphertext)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        imported = yaml.safe_load(self.vault.decrypt(ciphertext))
        self.assertEqual({key: imported[key] for key in self.original}, self.original)
        for role in ("rke2", "workload"):
            key = serialization.load_pem_private_key(imported["pki"][f"{role}_intermediate_ca_key"].encode(), None)
            self.assertEqual(key.private_numbers(), self.keys[role].private_numbers())
        self.assertFalse(self.run_import())
        self.assertEqual(self.path.read_bytes(), ciphertext)
        self.assertTrue(ensure_token(self.path, self.vault))
        persisted = yaml.safe_load(self.vault.decrypt(self.path.read_bytes()))
        self.assertRegex(persisted.pop("rke2")["rke2_token"], r"^[a-f0-9]{96}$")
        self.assertEqual(persisted, imported)

        password_file = self.directory / "vault-pass"
        password_file.write_bytes(VAULT_PASSWORD)
        password_file.chmod(0o600)
        play = self.directory / "check-import.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {"lab_vault_file": str(self.path), "lab_vault_section": "pki",
                     "lab_vault_legacy_file": str(self.directory / "absent"), "lab_vault_target": "test_pki"},
            "tasks": [
                {"ansible.builtin.include_tasks": str(ROOT / "tasks/load-vault.yml")},
                {"ansible.builtin.assert": {"that": [
                    "test_pki.rke2_intermediate_ca_key.startswith('-----BEGIN PRIVATE KEY-----')",
                    "test_pki.workload_intermediate_ca_key.startswith('-----BEGIN PRIVATE KEY-----')",
                ]}, "no_log": True},
            ],
        }]))
        result = subprocess.run(
            [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
             str(play), "--vault-id", f"lab@{password_file}"],
            cwd=ROOT, capture_output=True, timeout=30,
        )
        self.assertNotIn(b"-----BEGIN PRIVATE KEY-----", result.stdout + result.stderr)
        self.assertNotIn(VAULT_PASSWORD, result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0)

    def test_bad_password_swapped_key_or_untrusted_root_does_not_change_vault(self):
        before = self.path.read_bytes()
        for kwargs in ({"vault_password": b"wrong"}, {"workload": self.rke2}):
            with self.subTest(kwargs=kwargs), self.assertRaises(AnsibleError):
                self.run_import(**kwargs)
            self.assertEqual(self.path.read_bytes(), before)
        (self.directory / "root-ca.pem").write_bytes(self.certs["other"].public_bytes(serialization.Encoding.PEM))
        with self.assertRaisesRegex(AnsibleError, "staged public CA"):
            self.run_import()
        self.assertEqual(self.path.read_bytes(), before)

    def test_refuses_conflicting_key_and_unsafe_vault_formats(self):
        conflicting = {**self.original, "pki": {"rke2_intermediate_ca_key": "existing value"}}
        self.store(conflicting)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(AnsibleError, "Refusing to replace"):
            self.run_import()
        self.assertEqual(self.path.read_bytes(), before)
        for content in (
            b"applications: {}",
            self.vault.encrypt(b"applications: {}\napplications: {}", vault_id="lab"),
        ):
            self.path.write_bytes(content)
            with self.assertRaises(AnsibleError):
                self.run_import()
            self.assertEqual(self.path.read_bytes(), content)
        target = self.directory / "original.yml"
        self.path.rename(target)
        self.path.symlink_to(target)
        with self.assertRaisesRegex(AnsibleError, "symlink"):
            self.run_import()
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_bytes(), content)
