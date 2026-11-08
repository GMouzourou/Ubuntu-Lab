import copy
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible.errors import AnsibleError
from ansible.parsing.vault import VaultLib, VaultSecret

from action_plugins.lab_rke2_token import ensure_token


ROOT = Path(__file__).resolve().parents[1]


class RKE2TokenTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.path = self.root / "vault.yml"
        self.password = self.root / "vault-pass"
        self.password.write_text("synthetic-test-password")
        self.password.chmod(0o600)
        self.vault = VaultLib([("default", VaultSecret(self.password.read_bytes()))])

    def test_generates_and_persists_once_with_protected_permissions(self):
        self.assertTrue(ensure_token(self.path, self.vault))
        before = self.path.read_bytes()
        self.assertTrue(before.startswith(b"$ANSIBLE_VAULT;"))
        token = yaml.safe_load(self.vault.decrypt(before))["rke2"]["rke2_token"]
        self.assertRegex(token, r"^[a-f0-9]{96}$")
        self.assertEqual(0o600, self.path.stat().st_mode & 0o777)
        self.assertFalse(ensure_token(self.path, self.vault))
        self.assertEqual(before, self.path.read_bytes())

    def test_preserves_other_vault_sections_when_adding_token(self):
        original = {"applications": {"postgres_admin_password": "synthetic-admin"}, "pki": {"key": "synthetic-key"}}
        self.path.write_bytes(self.vault.encrypt(yaml.safe_dump(original).encode()))
        self.assertTrue(ensure_token(self.path, self.vault))
        result = yaml.safe_load(self.vault.decrypt(self.path.read_bytes()))
        self.assertEqual(original, {key: result[key] for key in original})

    def test_named_vault_identity_is_used_and_preserved(self):
        vault = VaultLib([("lab", VaultSecret(self.password.read_bytes()))])
        self.assertTrue(ensure_token(self.path, vault))
        self.assertTrue(self.path.read_bytes().startswith(b"$ANSIBLE_VAULT;1.2;AES256;lab"))
        self.assertFalse(ensure_token(self.path, vault))

    def test_refuses_invalid_tokens_plaintext_symlinks_and_missing_password(self):
        for content in (b"rke2: plaintext", self.vault.encrypt(b"rke2:\n  rke2_token: invalid\n")):
            with self.subTest(content=content):
                self.path.write_bytes(content)
                with self.assertRaises(AnsibleError):
                    ensure_token(self.path, self.vault)
                self.assertEqual(content, self.path.read_bytes())
        self.path.unlink()
        other = self.root / "other"
        other.write_bytes(b"unchanged")
        self.path.symlink_to(other)
        with self.assertRaises(AnsibleError):
            ensure_token(self.path, self.vault)
        self.assertEqual(b"unchanged", other.read_bytes())
        self.path.unlink()
        with self.assertRaises(AnsibleError):
            ensure_token(self.path, VaultLib())
        self.assertFalse(self.path.exists())

    def test_action_runs_locally_and_does_not_return_token_material(self):
        playbook = self.root / "token.yml"
        playbook.write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "tasks": [{
                "name": "Persist test token",
                "lab_rke2_token": {"path": str(self.path)},
                "no_log": True,
            }],
        }]))
        for changed in (1, 0):
            result = subprocess.run(
                [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
                 str(playbook), "--vault-password-file", str(self.password)],
                cwd=ROOT, env=os.environ | {"ANSIBLE_CONFIG": str(ROOT / "ansible.cfg")},
                text=True, capture_output=True, timeout=60,
            )
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn(f"changed={changed}", result.stdout)
            token = yaml.safe_load(self.vault.decrypt(self.path.read_bytes()))["rke2"]["rke2_token"]
            self.assertNotIn(token, result.stdout + result.stderr)

    def test_bootstrap_checks_every_server_and_reloads_the_persisted_token(self):
        source = yaml.safe_load((ROOT / "playbooks/20-bootstrap-rke2.yml").read_text())[0]
        generation = copy.deepcopy(next(
            task for task in source["tasks"] if task.get("name") ==
            "Generate the token only before any RKE2 server has been initialized"
        ))
        generation["block"][0]["ansible.builtin.stat"]["path"] = "{{ test_root ~ '/' ~ item.0 ~ item.1 }}"
        generation["block"][-1]["ansible.builtin.include_tasks"] = str(ROOT / "tasks/load-vault.yml")
        initial_load = copy.deepcopy(next(
            task for task in source["tasks"] if task.get("name") == "Load the encrypted RKE2 cluster token"
        ))
        initial_load["ansible.builtin.include_tasks"] = str(ROOT / "tasks/load-vault.yml")
        inventory = self.root / "inventory.yml"
        inventory.write_text(yaml.safe_dump({"all": {"children": {"rke2_servers": {"hosts": {
            name: {"ansible_connection": "local"} for name in ("node1", "node2", "node3")
        }}}}}))
        playbook = self.root / "bootstrap-token.yml"
        playbook.write_text(yaml.safe_dump([{
            "hosts": "node1", "gather_facts": False,
            "vars": {
                "rke2_credentials": {}, "rke2_initial_server": "node1",
                "lab_project_dir": str(ROOT), "lab_vault_file": str(self.path),
                "rke2_token_vault_file": str(self.root / "absent.yml"),
                "test_root": str(self.root),
            },
            "tasks": [initial_load, generation, {"ansible.builtin.assert": {
                "that": ["rke2_credentials.rke2_token is match('^[a-f0-9]{96}$')"],
            }, "no_log": True}],
        }]))
        existing = self.root / "node2/var/lib/rancher/rke2/server/token"
        existing.parent.mkdir(parents=True)
        existing.write_text("synthetic-existing-state")

        def run():
            return subprocess.run(
                [str(Path(sys.executable).with_name("ansible-playbook")), "-i", str(inventory),
                 str(playbook), "--vault-password-file", str(self.password)],
                cwd=ROOT, env=os.environ | {"ANSIBLE_CONFIG": str(ROOT / "ansible.cfg")},
                text=True, capture_output=True, timeout=60,
            )

        result = run()
        self.assertNotEqual(0, result.returncode)
        self.assertIn("restore the original encrypted token", result.stdout)
        self.assertFalse(self.path.exists())
        existing.unlink()
        self.path.write_bytes(self.vault.encrypt(b"applications:\n  domain_admin_password: synthetic-admin\n"))
        result = run()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual("synthetic-admin", yaml.safe_load(self.vault.decrypt(self.path.read_bytes()))["applications"]["domain_admin_password"])
