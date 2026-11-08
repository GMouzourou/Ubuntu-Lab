import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


class PlaybookLayoutTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.inventory = self.root / "lab.yml"
        (self.root / "group_vars").symlink_to(ROOT / "inventory/group_vars", target_is_directory=True)
        example = yaml.safe_load((ROOT / "inventory/example.yml").read_text())
        fixture = yaml.safe_load((ROOT / "tests/inventory-valid.yml").read_text())
        example["all"]["vars"].update(fixture["all"]["vars"])
        for name, host in fixture["all"]["children"]["rke2_servers"]["hosts"].items():
            example["all"]["children"]["rke2_servers"]["hosts"][name].update(fixture["all"]["vars"])
            example["all"]["children"]["rke2_servers"]["hosts"][name].update(host)
        self.values = example
        self.inventory.write_text(yaml.safe_dump(example, sort_keys=False))

    def run_playbook(self, *args):
        return subprocess.run(
            [
                str(Path(sys.executable).with_name("ansible-playbook")),
                "-i", str(self.inventory), *args,
            ],
            cwd=ROOT,
            env=os.environ | {"ANSIBLE_CONFIG": str(ROOT / "ansible.cfg")},
            text=True,
            capture_output=True,
            timeout=60,
        )

    def test_direct_and_imported_preflight_load_defaults_and_find_resources(self):
        for args in (
            ("playbooks/00-preflight.yml",),
            ("site.yml", "--tags", "preflight"),
        ):
            with self.subTest(args=args):
                result = self.run_playbook(*args)
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertIn("changed=0", result.stdout)
                self.assertIn("Check the shared project resource directory", result.stdout)

    def test_inventory_overrides_project_defaults(self):
        self.values["all"]["vars"]["macvlan_route_table"] = 0
        self.inventory.write_text(yaml.safe_dump(self.values, sort_keys=False))
        result = self.run_playbook("site.yml", "--tags", "preflight")
        self.assertNotEqual(0, result.returncode)
        self.assertIn("macvlan_route_table must be a positive integer", result.stdout + result.stderr)

    def test_minimal_inventory_derives_controller_order_and_distinct_priorities(self):
        optional = (
            "rke2_initial_server", "dib_primary_node", "dib_secondary_node",
            "keepalived_priority", "ansible_user", "lan_mac", "longhorn_nvme_capacity_bytes",
        )
        for values in (
            self.values["all"]["vars"],
            *self.values["all"]["children"]["rke2_servers"]["hosts"].values(),
        ):
            for key in optional:
                values.pop(key, None)
        self.inventory.write_text(yaml.safe_dump(self.values, sort_keys=False))
        result = self.run_playbook("playbooks/00-preflight.yml")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("changed=0", result.stdout)
        playbook = self.root / "defaults.yml"
        playbook.write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "tasks": [{"ansible.builtin.assert": {"that": [
                "rke2_initial_server == 'node1'",
                "dib_primary_node == 'node1'",
                "dib_secondary_node == 'node2'",
                "hostvars['node1'].keepalived_priority > hostvars['node2'].keepalived_priority",
                "hostvars['node2'].keepalived_priority > hostvars['node3'].keepalived_priority",
            ]}}],
        }]))
        result = self.run_playbook(str(playbook))
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_default_site_excludes_reboots_enrollment_and_optional_bridge(self):
        result = self.run_playbook("site.yml", "--list-tasks")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertNotIn("Reboot host and wait", result.stdout)
        self.assertNotIn("Require explicit operator approval for dedicated whole-NVMe use", result.stdout)
        self.assertNotIn("Collect and validate host and storage observations", result.stdout)
        self.assertNotIn("Load the dedicated encrypted DNS Vault", result.stdout)
        self.assertIn("Install pinned standalone PostgreSQL", result.stdout)
        self.assertLess(
            result.stdout.index("Install pinned standalone PostgreSQL"),
            result.stdout.index("Prepare Domain-In-A-Box"),
        )
        selected = self.run_playbook("site.yml", "--list-tasks", "--tags", "host-inspection,external-dns")
        self.assertEqual(0, selected.returncode, selected.stdout + selected.stderr)
        self.assertIn("Collect and validate host and storage observations", selected.stdout)
        self.assertIn("Load the dedicated encrypted DNS Vault", selected.stdout)
