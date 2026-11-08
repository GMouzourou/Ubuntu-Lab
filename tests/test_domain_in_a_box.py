import base64
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible.template import Templar, trust_as_template


ROOT = Path(__file__).resolve().parents[1]


def trusted(value):
    if isinstance(value, str):
        return trust_as_template(value)
    if isinstance(value, dict):
        return {key: trusted(item) for key, item in value.items()}
    if isinstance(value, list):
        return [trusted(item) for item in value]
    return value


class DomainInABoxTests(unittest.TestCase):
    def setUp(self):
        inventory = yaml.safe_load((ROOT / "tests/inventory-valid.yml").read_text())
        nodes = inventory["all"]["children"]["rke2_servers"]["hosts"]
        self.variables = dict(inventory["all"]["vars"])
        self.variables["hostvars"] = {
            name: {**self.variables, **host} for name, host in nodes.items()
        }
        self.variables.update(trusted(yaml.safe_load((ROOT / "vars/domain-in-a-box.yml").read_text())))
        self.templar = Templar(variables=self.variables)

    def template(self, value):
        return self.templar.template(trust_as_template(value))

    def render(self, name):
        return self.template((ROOT / "templates" / name).read_text())

    def values(self, role):
        return self.template(
            "{{ dib_common_values | combine(dib_" + role + "_values, recursive=True) }}"
        )

    def test_secondary_joins_primary_and_reuses_its_stork_server(self):
        primary = self.values("primary")
        secondary = self.values("secondary")
        self.assertEqual("secondary", secondary["domain"]["controllerMode"])
        self.assertEqual(self.variables["dib_primary_ip"], secondary["domain"]["joinServer"])
        self.assertIs(False, secondary["domain"]["dhcpEnabled"])
        self.assertIs(False, secondary["storkServer"]["enabled"])
        self.assertEqual(
            "dib-primary-stork-server.dib.svc.cluster.local", secondary["storkServer"]["host"]
        )
        self.assertNotIn("storkServerNetworkName", secondary["multus"])
        self.assertEqual("dib-stork-macvlan", primary["multus"]["storkServerNetworkName"])
        for values in (primary, secondary):
            self.assertIs(True, values["dhcpHA"]["enabled"])
            self.assertEqual(
                [self.variables["dib_primary_ip"], self.variables["dib_secondary_ip"]],
                [values["dhcpHA"]["primaryAddress"], values["dhcpHA"]["standbyAddress"]],
            )
            self.assertEqual("dib-credentials", values["database"]["external"]["passwordSecret"]["name"])
        self.assertEqual(
            [self.variables["dib_primary_ip"] + "/24", self.variables["dib_secondary_ip"] + "/24"],
            [primary["multus"]["address"], secondary["multus"]["address"]],
        )

    def test_controller_certificates_allow_kea_peer_client_authentication(self):
        certificates = {
            document["metadata"]["name"]: document["spec"]
            for document in yaml.safe_load_all(self.render("dib-certificates.yaml.j2"))
            if document
        }
        for release, address in (("dib-primary", "dib_primary_ip"), ("dib-secondary", "dib_secondary_ip")):
            spec = certificates[release + "-controller-tls"]
            self.assertIn("client auth", spec["usages"])
            self.assertEqual([self.variables[address]], spec["ipAddresses"])
        stork = certificates["dib-primary-stork-server-tls"]
        self.assertNotIn("client auth", stork["usages"])
        self.assertEqual([self.variables["dib_stork_ip"]], stork["ipAddresses"])

    def test_stork_network_pins_only_its_reserved_address(self):
        network = yaml.safe_load(self.render("dib-stork-network.yaml.j2"))
        config = json.loads(network["spec"]["config"])
        self.assertEqual("macvlan", config["type"])
        self.assertEqual(
            [{"address": self.variables["dib_stork_ip"] + "/24"}], config["ipam"]["addresses"]
        )
        self.assertNotIn("routes", config["ipam"])

    def test_sysvol_verifier_rejects_values_without_trailing_newlines(self):
        script = self.render("dib-sysvol-keys.sh.j2")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("client", "host"):
                subprocess.run(
                    ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(root / name)],
                    check=True,
                )
            host_public = " ".join((root / "host.pub").read_text().split()[:2])
            secrets = {
                "dib-sysvol-writer": {
                    "ssh_host_ed25519_key": (root / "host").read_text(),
                    "id_ed25519.pub": (root / "client.pub").read_text(),
                },
                "dib-sysvol-reader": {
                    "id_ed25519": (root / "client").read_text(),
                    "known_hosts": f"{self.variables['dib_primary_ip']} {host_public}\n",
                },
            }
            fake = root / "kubectl"
            fake.write_text(
                "#!/usr/bin/env python3\n"
                "import base64, json, sys\n"
                f"secrets = json.load(open({str(root / 'secrets.json')!r}))\n"
                "args = sys.argv[1:]\n"
                "name = next(a for a in args if a.startswith('secret/'))[7:]\n"
                "key = next(a for a in args if a.startswith('jsonpath='))[16:-1].replace('\\\\.', '.')\n"
                "sys.stdout.write(base64.b64encode(secrets[name][key].encode()).decode())\n"
            )
            fake.chmod(0o755)
            script = script.replace(
                " ".join(self.variables["dib_kubectl"]), str(fake)
            ).replace("/var/lib/rancher/rke2/bin/kubectl", str(fake))
            for stripped in (None, "known_hosts"):
                with self.subTest(stripped=stripped):
                    if stripped:
                        secrets["dib-sysvol-reader"][stripped] = secrets["dib-sysvol-reader"][stripped].rstrip("\n")
                    (root / "secrets.json").write_text(json.dumps(secrets))
                    result = subprocess.run(
                        ["bash", "-s", "verify"], input=script, text=True, capture_output=True,
                        env={**os.environ, "PATH": f"{root}:{os.environ['PATH']}"},
                    )
                    if stripped:
                        self.assertNotEqual(0, result.returncode)
                        self.assertIn("trailing newline", result.stderr)
                    else:
                        self.assertEqual(0, result.returncode, result.stderr)

    def test_database_script_is_valid_bash(self):
        for reset in (False, True):
            self.variables["dib_reset_stork_database"] = reset
            rendered = Templar(variables=self.variables).template(
                trust_as_template((ROOT / "templates/dib-stork-database.sh.j2").read_text())
            )
            subprocess.run(["bash", "-n"], input=rendered, text=True, check=True)
            self.assertEqual(reset, "DROP DATABASE" in rendered)

    def test_validation_accepts_both_advertised_dns_servers(self):
        tasks = yaml.safe_load((ROOT / "playbooks/90-validate-domain-in-a-box.yml").read_text())[0]["tasks"]
        task = next(task for task in tasks if "dib_dhcp_dns" == task.get("register"))
        primary = self.variables["dib_primary_ip"]
        secondary = self.variables["dib_secondary_ip"]
        for version, configured, advertised, rejected in (
            ("0.5.1", "", primary, False),
            ("0.6.0", "", f"{primary}, {secondary}", False),
            ("0.6.0", f"{secondary},{primary}", f"{secondary}, {primary}", False),
            ("0.6.0", "", primary, True),
        ):
            with self.subTest(version=version, configured=configured, advertised=advertised):
                variables = dict(self.variables)
                variables["dib_version"] = version
                variables["item"] = {"release": "dib-primary", "address": primary}
                values = self.values("primary")
                values["domain"]["dhcpDNSServers"] = configured
                variables["dib_common_values"] = trusted(values)
                templar = Templar(variables=variables)
                command = templar.template(trust_as_template(task["ansible.builtin.command"]["argv"]))
                with tempfile.TemporaryDirectory() as directory:
                    config = Path(directory) / "kea.json"
                    config.write_text(json.dumps({"Dhcp4": {"option-data": [{"code": 6, "data": advertised}]}}))
                    code = command[-1].replace("/etc/kea/kea-dhcp4.conf", str(config))
                    result = subprocess.run(["python3", "-c", code], capture_output=True, text=True, check=True)
                variables["dib_dhcp_dns"] = {"rc": 0, "stdout": result.stdout}
                for key, value in task.get("vars", {}).items():
                    variables[key] = trust_as_template(value)
                failure = Templar(variables=variables).template(
                    trust_as_template("{{ " + task["failed_when"] + " }}")
                )
                self.assertEqual(rejected, failure)

    def test_validation_treats_unsent_count_as_diagnostic(self):
        tasks = yaml.safe_load((ROOT / "playbooks/90-validate-domain-in-a-box.yml").read_text())[0]["tasks"]
        task = next(task for task in tasks if "dib_dhcp_status" == task.get("register"))
        for state, scopes, unsent, accepted in (
            ("hot-standby", ["dib-primary"], 0, True),
            ("hot-standby", ["dib-primary"], 7, True),
            ("partner-down", ["dib-primary"], 7, False),
            ("hot-standby", [], 0, False),
        ):
            with self.subTest(state=state, scopes=scopes, unsent=unsent):
                variables = {
                    **self.variables,
                    "item": {"release": "dib-primary"},
                    "dib_dhcp_status": {"stdout": json.dumps({
                        "state": state, "scopes": scopes, "unsent-update-count": unsent,
                    })},
                }
                actual = Templar(variables=variables).template(
                    trust_as_template("{{ " + task["until"] + " }}")
                )
                self.assertEqual(accepted, actual)


if __name__ == "__main__":
    unittest.main()
