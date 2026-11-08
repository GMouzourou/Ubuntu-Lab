import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import yaml
from ansible.parsing.vault import VaultLib, VaultSecret

from filter_plugins.lab_credentials import lab_resolve_credential, lab_vault_encrypted


ROOT = Path(__file__).resolve().parents[1]


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.source = {"credential": "machine_password", "data_key": "password", "generate": True}
        self.value = "ExistingValueThatMustNeverRotate123"
        self.secret = {
            "type": "Opaque",
            "metadata": {"labels": {"app.kubernetes.io/managed-by": "ubuntu-lab"}},
            "data": {"password": base64.b64encode(self.value.encode()).decode()},
        }

    def test_reuses_existing_value_without_calling_generator(self):
        with patch("filter_plugins.lab_credentials.secrets.token_urlsafe") as generate:
            for overrides in ({}, {"machine_password": self.value}):
                self.assertEqual(self.value, lab_resolve_credential(self.secret, self.source, overrides))
            generate.assert_not_called()

    def test_generates_only_for_absent_machine_credentials(self):
        value = lab_resolve_credential(None, self.source, {})
        self.assertRegex(value, r"^[A-Za-z0-9_-]{64}$")
        with patch("filter_plugins.lab_credentials.secrets.token_urlsafe", return_value="generated") as generate:
            self.assertEqual("generated", lab_resolve_credential(None, self.source, {}))
            generate.assert_called_once_with(48)
        self.assertEqual("explicit", lab_resolve_credential(None, self.source, {"machine_password": "explicit"}))

    def test_refuses_replacement_adoption_and_invalid_credentials(self):
        cases = []
        for field, value in (
            ("type", "kubernetes.io/tls"), ("data", {}), ("metadata", {}),
            ("data", None), ("metadata", None), ("metadata", {"labels": None}),
        ):
            secret = deepcopy(self.secret)
            secret[field] = value
            cases.append(secret)
        for value in ("not-base64", "", base64.b64encode(b"\xff").decode()):
            secret = deepcopy(self.secret)
            secret["data"]["password"] = value
            cases.append(secret)
        cases.append({})
        with patch("filter_plugins.lab_credentials.secrets.token_urlsafe") as generate:
            for secret in cases:
                with self.subTest(secret=secret), self.assertRaises(ValueError):
                    lab_resolve_credential(secret, self.source, {})
            for override in ("changed", "", None, 123):
                with self.subTest(override=override), self.assertRaises(ValueError):
                    lab_resolve_credential(self.secret, self.source, {"machine_password": override})
            generate.assert_not_called()

    def test_refuses_missing_human_dependency_or_retained_data_credentials(self):
        for flags in ({"generate": False}, {"required": True}, {"persistent_data": True}):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                lab_resolve_credential(None, {**self.source, **flags}, {})
        with self.assertRaises(ValueError):
            lab_resolve_credential(None, {**self.source, "persistent_data": True}, {"machine_password": "override"})

    def test_accepts_encrypted_documents_but_not_plaintext_or_marker_comments(self):
        encrypted = "$ANSIBLE_VAULT;1.1;AES256\nciphertext\n"
        self.assertTrue(lab_vault_encrypted(encrypted))
        self.assertTrue(lab_vault_encrypted("key: !vault |\n  " + encrypted.replace("\n", "\n  ")))
        for plaintext in ("key: plaintext", "# !vault\nkey: plaintext", "{}", "key: !vault plaintext"):
            with self.subTest(plaintext=plaintext):
                self.assertFalse(lab_vault_encrypted(plaintext))
        self.assertFalse(lab_vault_encrypted(
            "key: !vault |\n  " + encrypted.replace("\n", "\n  ") + "\nother: plaintext\n"
        ))


class CredentialTaskTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.vault_file = self.root / "vault.yml"
        self.legacy = self.root / "legacy.yml"
        self.password_file = self.root / "vault-pass"
        self.password_file.write_text("synthetic-test-vault-password")
        self.password_file.chmod(0o600)
        self.vault = VaultLib([("default", VaultSecret(self.password_file.read_bytes()))])
        self.admin = "DO_NOT_LOG_THIS_SYNTHETIC_ADMIN123"
        self.write_vault({"applications": {"postgres_admin_password": self.admin}})
        self.state = self.root / "state.json"
        self.state.write_text(json.dumps({"secrets": {}, "creates": 0}))
        self.kubectl = self.root / "kubectl"
        self.kubectl.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "path = Path(os.environ['FAKE_KUBE_STATE'])\n"
            "state = json.loads(path.read_text())\n"
            "args = sys.argv[1:]\n"
            "if args[0] == 'get':\n"
            "    namespace = args[args.index('-n') + 1]\n"
            "    if namespace != state.get('namespace', namespace): sys.exit(1)\n"
            "    name = args[1].split('/', 1)[1]\n"
            "    if name in state['secrets']: print(json.dumps(state['secrets'][name]))\n"
            "elif args[0] == 'create':\n"
            "    secret = json.load(sys.stdin)\n"
            "    name = secret['metadata']['name']\n"
            "    if name in state['secrets']: sys.exit(1)\n"
            "    state['secrets'][name] = secret\n"
            "    state['creates'] += 1\n"
            "    path.write_text(json.dumps(state))\n"
            "else: sys.exit(1)\n"
        )
        self.kubectl.chmod(0o700)
        self.playbook = self.root / "test.yml"
        self.sources = [
            {"credential": "postgres_admin_password", "namespace": "test", "secret": "credentials", "data_key": "admin"},
            {"credential": "machine_password", "namespace": "test", "secret": "credentials", "data_key": "password", "generate": True},
        ]

    def write_vault(self, values):
        self.vault_file.write_bytes(self.vault.encrypt(yaml.safe_dump(values).encode()))
        self.vault_file.chmod(0o600)

    def run_tasks(self, persist=True):
        play = [{
            "name": "Test credential helpers without a cluster",
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {
                "lab_vault_file": str(self.vault_file),
                "application_kubectl": [str(self.kubectl)],
            },
            "tasks": [
                {"name": "Load test Vault", "ansible.builtin.include_tasks": str(ROOT / "tasks/load-vault.yml"),
                 "vars": {"lab_vault_section": "applications", "lab_vault_legacy_file": str(self.legacy),
                          "lab_vault_target": "application_credentials"}},
                {"name": "Resolve test credentials", "ansible.builtin.include_tasks": str(ROOT / "tasks/resolve-application-credential.yml"),
                 "loop": self.sources, "loop_control": {"loop_var": "credential_source", "label": "{{ credential_source.credential }}"}},
                {"name": "Create test Secret", "ansible.builtin.include_tasks": str(ROOT / "tasks/create-application-secret.yml"),
                 "vars": {"application_secret_namespace": "test", "application_secret_name": "credentials",
                          "application_secret_values": {"admin": "{{ application_credentials.postgres_admin_password }}",
                                                        "password": "{{ application_credentials.machine_password }}"},
                          "application_persistent_data_exists": False}},
            ],
        }]
        if not persist:
            play[0]["tasks"][-1] = {
                "name": "Record resolved synthetic test values",
                "ansible.builtin.copy": {
                    "content": "{{ application_credentials | to_json }}",
                    "dest": str(self.root / "resolved.json"), "mode": "0600",
                },
                "no_log": True,
            }
        self.playbook.write_text(yaml.safe_dump(play, sort_keys=False))
        return subprocess.run(
            [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
             str(self.playbook), "--vault-password-file", str(self.password_file)],
            cwd=ROOT, env=os.environ | {"ANSIBLE_CONFIG": str(ROOT / "ansible.cfg"), "FAKE_KUBE_STATE": str(self.state)},
            text=True, capture_output=True, timeout=60,
        )

    def test_generate_once_reuse_on_rerun_and_never_log_values(self):
        first = self.run_tasks()
        self.assertEqual(0, first.returncode, first.stdout + first.stderr)
        before = json.loads(self.state.read_text())
        value = base64.b64decode(before["secrets"]["credentials"]["data"]["password"]).decode()
        self.assertRegex(value, r"^[A-Za-z0-9_-]{64}$")
        second = self.run_tasks()
        self.assertEqual(0, second.returncode, second.stdout + second.stderr)
        self.assertEqual(before, json.loads(self.state.read_text()))
        self.assertEqual(1, before["creates"])
        self.assertIn("changed=0", second.stdout)
        for result in (first, second):
            self.assertNotIn(self.admin, result.stdout + result.stderr)
            self.assertNotIn(value, result.stdout + result.stderr)

    def test_mismatched_override_fails_without_writes_or_secret_logs(self):
        first = self.run_tasks()
        self.assertEqual(0, first.returncode, first.stdout + first.stderr)
        before = self.state.read_text()
        changed = "DO_NOT_LOG_THIS_CHANGED_OVERRIDE"
        self.write_vault({"applications": {"postgres_admin_password": self.admin, "machine_password": changed}})
        result = self.run_tasks()
        self.assertNotEqual(0, result.returncode)
        self.assertEqual(before, self.state.read_text())
        self.assertNotIn(changed, result.stdout + result.stderr)
        self.assertIn("recovery or rotation must be explicit", result.stdout)

    def test_legacy_inline_vault_and_partial_migration_remain_usable(self):
        self.write_vault({"pki": {}})
        encrypted = self.vault.encrypt(self.admin.encode()).decode()
        self.legacy.write_text("postgres_admin_password: !vault |\n  " + encrypted.replace("\n", "\n  ") + "\n")
        result = self.run_tasks()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertNotIn(self.admin, result.stdout + result.stderr)
        secret = json.loads(self.state.read_text())["secrets"]["credentials"]
        self.assertEqual(self.admin, base64.b64decode(secret["data"]["admin"]).decode())

    def test_missing_credentials_for_retained_data_and_plaintext_vault_fail_closed(self):
        self.sources[1]["persistent_data"] = True
        result = self.run_tasks()
        self.assertNotEqual(0, result.returncode)
        self.assertEqual(0, json.loads(self.state.read_text())["creates"])
        self.vault_file.write_text(yaml.safe_dump({"applications": {"postgres_admin_password": self.admin}}))
        result = self.run_tasks()
        self.assertNotEqual(0, result.returncode)
        self.assertNotIn(self.admin, result.stdout + result.stderr)
        self.assertIn("Cannot load encrypted Vault section", result.stdout)

    def test_installers_reuse_canonical_dependency_secrets_and_refuse_substitute_overrides(self):
        cases = (
            ("40-prepare-domain-in-a-box.yml", "stork_database_password", "postgres", "postgres-auth", "user-password"),
            ("50-install-gitea.yml", "gitea_valkey_password", "valkey", "valkey-auth", "gitea"),
            ("50-install-monitoring.yml", "gitea_metrics_token", "gitea", "gitea-metrics-auth", "token"),
        )
        for playbook, credential, namespace, name, key in cases:
            with self.subTest(credential=credential):
                tasks = yaml.safe_load((ROOT / "playbooks" / playbook).read_text())[0]["tasks"]
                self.sources = [next(
                    source for task in tasks for source in task.get("loop", [])
                    if isinstance(source, dict) and source.get("credential") == credential
                )]
                self.write_vault({"applications": {}})
                state = {"creates": 0, "namespace": namespace, "secrets": {name: {
                    "type": "Opaque",
                    "metadata": {"labels": {"app.kubernetes.io/managed-by": "ubuntu-lab"}},
                    "data": {key: base64.b64encode(self.admin.encode()).decode()},
                }}}
                self.state.write_text(json.dumps(state))
                result = self.run_tasks(persist=False)
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertEqual(self.admin, json.loads((self.root / "resolved.json").read_text())[credential])
                self.assertEqual(state, json.loads(self.state.read_text()))
                self.assertNotIn(self.admin, result.stdout + result.stderr)
                state["secrets"] = {}
                self.state.write_text(json.dumps(state))
                self.write_vault({"applications": {credential: self.admin}})
                result = self.run_tasks(persist=False)
                self.assertNotEqual(0, result.returncode)
                self.assertEqual(state, json.loads(self.state.read_text()))
                self.assertNotIn(self.admin, result.stdout + result.stderr)
