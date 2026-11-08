import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible.template import Templar, trust_as_template


ROOT = Path(__file__).resolve().parents[1]
SENSITIVE = re.compile(
    r"\b(?:application_credentials|rke2_credentials|external_dns_credentials|"
    r"workload_pki|rke2_pki|lab_vault_contents|lab_legacy_vault_contents|"
    r"application_secret_data|[a-z_]+_(?:password|token|key))\b"
)


def task_tree(tasks, inherited_become=False):
    for task in tasks:
        become = task.get("become", inherited_become)
        yield task, become
        for key in ("block", "rescue", "always"):
            yield from task_tree(task.get(key, []), become)

def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


class TaskSafetyTests(unittest.TestCase):
    def test_secret_bearing_tasks_suppress_output(self):
        for directory in ("playbooks", "tasks"):
            for path in (ROOT / directory).glob("*.yml"):
                documents = yaml.safe_load(path.read_text())
                tasks = documents if directory == "tasks" else [
                    task for play in documents for key in ("tasks", "pre_tasks", "post_tasks", "handlers")
                    for task in play.get(key, [])
                ]
                for task, _ in task_tree(tasks):
                    body = {key: value for key, value in task.items() if key not in ("name", "block", "rescue", "always")}
                    text = "\n".join(value for value in strings(body) if "{{" in value)
                    text += yaml.safe_dump(task.get("ansible.builtin.assert", {}))
                    references = {match.group() for match in SENSITIVE.finditer(text)}
                    references = {reference for reference in references if not reference.endswith("_public_key")}
                    if references:
                        with self.subTest(file=path.name, task=task.get("name")):
                            self.assertIs(True, task.get("no_log"))

    def test_local_delegated_tasks_never_inherit_sudo(self):
        for path in (ROOT / "playbooks").glob("*.yml"):
            for play in yaml.safe_load(path.read_text()):
                for task, become in task_tree(play.get("tasks", []), play.get("become", False)):
                    if task.get("delegate_to") == "localhost":
                        with self.subTest(file=path.name, task=task.get("name")):
                            self.assertFalse(become)

    def test_encryption_gate_rejects_disabled_unsynchronized_and_failed_servers(self):
        task = yaml.safe_load((ROOT / "tasks/require-secret-encryption.yml").read_text())[0]
        for rc, stdout, failed in (
            (0, "Encryption Status: Enabled\nAll hashes match", False),
            (0, "Encryption Status: Disabled\nAll hashes match", True),
            (0, "Encryption Status: Enabled\nHashes differ", True),
            (1, "Encryption Status: Enabled\nAll hashes match", True),
        ):
            result = Templar(variables={"lab_encryption_status": {"rc": rc, "stdout": stdout}}).evaluate_expression(
                trust_as_template(task["failed_when"])
            )
            self.assertEqual(failed, result)


class SharedGuardTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.state = self.root / "state.json"
        self.state.write_text(json.dumps({"namespace": None, "certificate": None, "leaf": False, "creates": 0, "applies": 0}))
        self.kubectl = self.root / "kubectl"
        self.kubectl.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys, yaml\n"
            "from pathlib import Path\n"
            "path = Path(os.environ['GUARD_STATE'])\n"
            "state = json.loads(path.read_text())\n"
            "args = sys.argv[1:]\n"
            "if args[0] == 'get':\n"
            "    resource = args[1].split('/')[0]\n"
            "    if resource == 'namespace' and state['namespace']: print(json.dumps(state['namespace']))\n"
            "    elif resource == 'certificate' and state['certificate']: print(json.dumps(state['certificate']))\n"
            "    elif resource == 'secret' and state['leaf']: print('grafana-tls')\n"
            "    elif resource == 'networkpolicy' and state.get('policy'): print(json.dumps(state['policy']))\n"
            "elif args[0] == 'create':\n"
            "    if state['namespace']: sys.exit(1)\n"
            "    state['namespace'] = json.load(sys.stdin)\n"
            "    state['creates'] += 1\n"
            "    path.write_text(json.dumps(state))\n"
            "elif args[0] == 'apply':\n"
            "    desired = yaml.safe_load(sys.stdin)\n"
            "    if desired['kind'] == 'NetworkPolicy':\n"
            "        if desired == state.get('policy'): print('networkpolicy unchanged')\n"
            "        else:\n"
            "            for direction in ('ingress', 'egress'):\n"
            "                if desired['spec'].get(direction) == []: desired['spec'].pop(direction)\n"
            "            state['policy'] = desired\n"
            "            state['applies'] += 1\n"
            "            path.write_text(json.dumps(state))\n"
            "            print('networkpolicy created')\n"
            "        sys.exit(0)\n"
            "    if desired == state['certificate']: print('certificate unchanged')\n"
            "    else:\n"
            "        state['certificate'] = desired\n"
            "        state['leaf'] = True\n"
            "        state['applies'] += 1\n"
            "        path.write_text(json.dumps(state))\n"
            "        print('certificate created')\n"
            "elif args[0] == 'wait':\n"
            "    if not state['certificate']: sys.exit(1)\n"
            "else: sys.exit(1)\n"
        )
        self.kubectl.chmod(0o700)

    def run_guards(self, mismatched_namespace=False, network_policy=False):
        tasks = [{"ansible.builtin.include_tasks": str(ROOT / "tasks/check-application-namespace.yml")}]
        if mismatched_namespace:
            tasks.append({"ansible.builtin.set_fact": {"application_namespace": "not-checked"}})
        tasks.extend([
            {"ansible.builtin.include_tasks": str(ROOT / "tasks/create-application-namespace.yml")},
            {"ansible.builtin.include_tasks": str(ROOT / "tasks/configure-application-certificate.yml")},
        ])
        if network_policy:
            tasks = [{"ansible.builtin.include_tasks": str(ROOT / "tasks/configure-application-network-policy.yml")}]
        playbook = self.root / "guards.yml"
        playbook.write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {
                "application_kubectl": [str(self.kubectl)], "application_namespace": "monitoring",
                "chart_namespace": "monitoring", "lab_dns_suffix": "synthetic.test",
                "lab_project_dir": str(ROOT), "application_certificate_name": "grafana-tls",
                "application_certificate_template": "grafana-certificate.yaml.j2",
                "application_network_policy_name": "ubuntu-lab-valkey-egress",
                "application_network_policy_selector": {"app.kubernetes.io/name": "valkey"},
                "application_network_policy_types": ["Egress"],
                "application_network_policy_egress": [],
            },
            "tasks": tasks,
        }]))
        return subprocess.run(
            [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(playbook)],
            cwd=ROOT, env=os.environ | {"ANSIBLE_CONFIG": str(ROOT / "ansible.cfg"), "GUARD_STATE": str(self.state)},
            text=True, capture_output=True, timeout=60,
        )

    def test_network_policy_retains_deny_all_after_api_normalization_and_reruns_without_changes(self):
        result = self.run_guards(network_policy=True)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        before = self.state.read_text()
        policy = json.loads(before)["policy"]
        self.assertEqual(["Egress"], policy["spec"]["policyTypes"])
        self.assertNotIn("egress", policy["spec"])
        self.assertNotIn("ingress", policy["spec"])
        result = self.run_guards(network_policy=True)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("changed=0", result.stdout)
        self.assertEqual(before, self.state.read_text())

    def test_network_policy_refuses_unowned_or_differently_selected_resources(self):
        for labels, selector in (
            ({}, {"matchLabels": {"app.kubernetes.io/name": "valkey"}}),
            ({"app.kubernetes.io/managed-by": "ubuntu-lab"}, {"matchLabels": {"app.kubernetes.io/name": "other"}}),
            ({"app.kubernetes.io/managed-by": "ubuntu-lab"}, {
                "matchLabels": {"app.kubernetes.io/name": "valkey"},
                "matchExpressions": [{"key": "tier", "operator": "Exists"}],
            }),
        ):
            with self.subTest(labels=labels, selector=selector):
                state = json.loads(self.state.read_text())
                state["policy"] = {"metadata": {"labels": labels}, "spec": {"podSelector": selector}}
                self.state.write_text(json.dumps(state))
                result = self.run_guards(network_policy=True)
                self.assertNotEqual(0, result.returncode)
                self.assertIn("not owned by this application", result.stdout + result.stderr)
                self.assertEqual(0, json.loads(self.state.read_text())["applies"])

    def test_first_install_and_zero_change_rerun(self):
        result = self.run_guards()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        before = self.state.read_text()
        state = json.loads(before)
        self.assertEqual((1, 1), (state["creates"], state["applies"]))
        self.assertEqual("monitoring", state["certificate"]["metadata"]["namespace"])
        result = self.run_guards()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("changed=0", result.stdout)
        self.assertEqual(before, self.state.read_text())

    def test_refuses_namespace_certificate_adoption_and_orphaned_leaf(self):
        for kind in ("namespace", "certificate", "orphaned-leaf"):
            with self.subTest(kind=kind):
                state = {"namespace": {"metadata": {"labels": {"app.kubernetes.io/managed-by": "ubuntu-lab"}}},
                         "certificate": None, "leaf": False, "creates": 0, "applies": 0}
                if kind == "namespace":
                    state["namespace"]["metadata"]["labels"] = {}
                elif kind == "certificate":
                    state["certificate"] = {"metadata": {"labels": {}}}
                else:
                    state["leaf"] = True
                self.state.write_text(json.dumps(state))
                result = self.run_guards()
                self.assertNotEqual(0, result.returncode)
                self.assertEqual(state, json.loads(self.state.read_text()))

    def test_namespace_creation_cannot_reuse_another_namespaces_check(self):
        result = self.run_guards(mismatched_namespace=True)
        self.assertNotEqual(0, result.returncode)
        self.assertEqual(0, json.loads(self.state.read_text())["creates"])
