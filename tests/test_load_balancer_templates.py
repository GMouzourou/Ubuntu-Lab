import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = Environment(
    loader=FileSystemLoader(ROOT / "templates"),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


class LoadBalancerTemplateTests(unittest.TestCase):
    def setUp(self):
        self.hosts = ["node1", "node2", "node3"]
        self.context = {
            "groups": {"rke2_servers": self.hosts},
            "hostvars": {
                "node1": {"ansible_host": "192.168.2.1"},
                "node2": {"ansible_host": "192.168.2.3"},
                "node3": {"ansible_host": "192.168.2.5"},
            },
            "inventory_hostname": "node1",
            "ansible_host": "192.168.2.1",
            "lan_interface": "enp1s0",
            "keepalived_priority": 150,
            "keepalived_virtual_router_id": 4,
            "rke2_api_vip": "192.168.2.7",
            "lab_subnet": "192.168.2.0/24",
            "rke2_api_proxy_port": 7443,
            "rke2_registration_proxy_port": 7345,
        }

    def test_haproxy_config_proxies_all_servers_on_expected_ports(self):
        rendered = TEMPLATES.get_template("haproxy.cfg.j2").render(**self.context)
        self.assertIn("bind :7443", rendered)
        self.assertIn("bind :7345", rendered)
        self.assertIn("default_backend rke2_api_backend", rendered)
        self.assertIn("default_backend rke2_supervisor_api_backend", rendered)
        for address in ("192.168.2.1", "192.168.2.3", "192.168.2.5"):
            self.assertIn(f"{address}:6443", rendered)
            self.assertIn(f"{address}:9345", rendered)

    def test_keepalived_config_tracks_the_vip_and_only_remote_peers(self):
        rendered = TEMPLATES.get_template("keepalived.conf.j2").render(**self.context)
        self.assertIn("weight -70", rendered)
        self.assertIn("192.168.2.7/24 dev enp1s0", rendered)
        peer_block = rendered.split("unicast_peer {", 1)[1].split("}", 1)[0]
        peers = [line.strip() for line in peer_block.strip().splitlines()]
        self.assertEqual(["192.168.2.3", "192.168.2.5"], peers)
        self.assertIn("check_haproxy_backends.py", rendered)


if __name__ == "__main__":
    unittest.main()
