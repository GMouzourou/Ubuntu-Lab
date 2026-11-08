import json
import unittest
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = Environment(
    loader=FileSystemLoader(ROOT / "templates"),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


class RKE2ConfigTemplateTests(unittest.TestCase):
    def setUp(self):
        self.context = {
            "rke2_token": "a" * 64,
            "rke2_api_vip": "192.168.2.7",
            "rke2_initial_server": "node1",
            "hostvars": {
                "node1": {"ansible_host": "192.168.2.1"},
                "node2": {"ansible_host": "192.168.2.3"},
            },
        }

    def render(self, inventory_hostname, ansible_host):
        return yaml.safe_load(
            TEMPLATES.get_template("rke2-config.yaml.j2").render(
                **self.context,
                inventory_hostname=inventory_hostname,
                ansible_host=ansible_host,
            )
        )

    def test_initial_server_bootstraps_cluster_and_includes_api_vip_san(self):
        config = self.render("node1", "192.168.2.1")
        self.assertEqual(self.context["rke2_token"], config["token"])
        self.assertEqual("192.168.2.1", config["node-ip"])
        self.assertTrue(config["secrets-encryption"])
        self.assertEqual("traefik", config["ingress-controller"])
        self.assertEqual(["multus", "canal"], config["cni"])
        self.assertEqual(["192.168.2.7"], config["tls-san"])
        self.assertTrue(config["cluster-init"])
        self.assertNotIn("server", config)

    def test_additional_server_joins_initial_server_and_includes_api_vip_san(self):
        config = self.render("node2", "192.168.2.3")
        self.assertEqual("192.168.2.3", config["node-ip"])
        self.assertTrue(config["secrets-encryption"])
        self.assertEqual("traefik", config["ingress-controller"])
        self.assertEqual(["multus", "canal"], config["cni"])
        self.assertEqual(["192.168.2.7"], config["tls-san"])
        self.assertEqual("https://192.168.2.1:9345", config["server"])
        self.assertNotIn("cluster-init", config)


class MultusSmokeTemplateTests(unittest.TestCase):
    def test_attachments_use_each_nodes_explicit_nic_without_ipam(self):
        nodes = {"node1": {"lan_interface": "eno1"}, "node2": {"lan_interface": "enp2s0"}}
        documents = list(
            yaml.safe_load_all(
                TEMPLATES.get_template("multus-smoke-test.yaml.j2").render(
                    groups={"rke2_servers": list(nodes)},
                    hostvars=nodes,
                    multus_test_namespace="test-networks",
                    multus_test_image="busybox:test",
                )
            )
        )
        self.assertEqual(len(nodes) * 2, len(documents))
        for index, (node, host) in enumerate(nodes.items()):
            network, pod = documents[index * 2:index * 2 + 2]
            config = json.loads(network["spec"]["config"])
            self.assertEqual(host["lan_interface"], config["master"])
            self.assertEqual("macvlan", config["type"])
            self.assertEqual({}, config["ipam"])
            self.assertNotIn("gateway", config)
            self.assertEqual(node, pod["spec"]["nodeName"])
            self.assertEqual(
                [{"name": network["metadata"]["name"], "interface": "net1"}],
                json.loads(pod["metadata"]["annotations"]["k8s.v1.cni.cncf.io/networks"]),
            )
            self.assertFalse(pod["spec"]["automountServiceAccountToken"])
            self.assertNotIn("hostNetwork", pod["spec"])


if __name__ == "__main__":
    unittest.main()
