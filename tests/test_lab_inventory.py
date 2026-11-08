import copy
import ipaddress
import unittest

from filter_plugins.lab_inventory import lab_address_range_cidrs, lab_inventory_errors


class AddressRangeTests(unittest.TestCase):
    def test_cidrs_cover_only_the_configured_load_balancer_pool(self):
        cidrs = lab_address_range_cidrs("192.168.2.50", "192.168.2.99")
        actual = {address for cidr in cidrs for address in ipaddress.ip_network(cidr)}
        expected = {ipaddress.IPv4Address(f"192.168.2.{index}") for index in range(50, 100)}
        self.assertEqual(expected, actual)

    def test_invalid_ranges_are_rejected(self):
        for start, end in (
            ("192.168.2.99", "192.168.2.50"),
            ("invalid", "192.168.2.99"),
            ("::1", "::2"),
        ):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                lab_address_range_cidrs(start, end)


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.settings = {
            "macvlan_interface": "macvlan-host",
            "macvlan_route_table": 100,
            "macvlan_rule_priority": 100,
            "longhorn_v2_hugepages_2m": 2048,
            "rke2_version": "v1.36.6+rke2r1",
            "rke2_initial_server": "node1",
            "rke2_api_proxy_port": 7443,
            "rke2_registration_proxy_port": 7345,
            "keepalived_virtual_router_id": 4,
            "haproxy_package_version": "3.2.25-0ubuntu0.26.04.2",
            "keepalived_package_version": "1:2.3.4-1",
            "lab_subnet": "192.168.2.0/24",
            "lab_gateway": "192.168.2.254",
            "lab_dns_suffix": "domain.home.arpa",
            "rke2_api_vip": "192.168.2.7",
            "dib_primary_ip": "192.168.2.8",
            "dib_secondary_ip": "192.168.2.9",
            "dib_stork_ip": "192.168.2.10",
            "dib_primary_node": "node1",
            "dib_secondary_node": "node2",
            "metallb_start": "192.168.2.50",
            "metallb_end": "192.168.2.99",
            "dhcp_start": "192.168.2.100",
            "dhcp_end": "192.168.2.199",
        }
        self.hosts = [
            {
                "inventory_hostname": f"node{index}",
                "keepalived_priority": {1: 150, 2: 100, 3: 90}[index],
                "ansible_host": f"192.168.2.{index * 2 - 1}",
                "macvlan_shim_ip": f"192.168.2.{index * 2}",
                "lan_interface": "enp1s0",
                "lan_mac": f"02:00:00:00:00:0{index}",
                "longhorn_nvme_id": f"/dev/disk/by-id/nvme-test-{index}",
                "longhorn_nvme_capacity_bytes": 1000000000,
                "ansible_user": "operator",
            }
            for index in range(1, 4)
        ]

    def test_valid_inputs(self):
        self.assertEqual([], lab_inventory_errors(self.hosts, self.settings))

    def test_mac_capacity_and_ssh_account_are_optional_but_explicit_pins_are_validated(self):
        hosts = copy.deepcopy(self.hosts)
        for host in hosts:
            for key in ("lan_mac", "longhorn_nvme_capacity_bytes", "ansible_user"):
                host.pop(key)
        self.assertEqual([], lab_inventory_errors(hosts, self.settings))
        hosts[0].update(lan_mac="", longhorn_nvme_capacity_bytes=None, ansible_user="")
        errors = lab_inventory_errors(hosts, self.settings)
        for key in ("lan_mac", "longhorn_nvme_capacity_bytes", "ansible_user"):
            self.assertTrue(any(key in error for error in errors))

    def test_duplicates_and_pool_overlaps(self):
        hosts = copy.deepcopy(self.hosts)
        hosts[0]["macvlan_shim_ip"] = hosts[1]["ansible_host"]
        settings = dict(self.settings, dhcp_start="192.168.2.90")
        errors = lab_inventory_errors(hosts, settings)
        self.assertTrue(any("duplicates" in error for error in errors))
        self.assertTrue(any("ranges must not overlap" in error for error in errors))

    def test_rejects_placeholder_and_invalid_inputs(self):
        hosts = copy.deepcopy(self.hosts)
        hosts[0].update(lan_mac="REPLACE_WITH_NIC_MAC", longhorn_nvme_id="/dev/disk/by-id/REPLACE_WITH_NVME_ID", longhorn_nvme_capacity_bytes=0)
        hosts[1]["ansible_host"] = "192.168.3.1"
        errors = lab_inventory_errors(hosts, self.settings)
        self.assertTrue(any("lan_mac" in error for error in errors))
        self.assertTrue(any("longhorn_nvme_id" in error for error in errors))
        self.assertTrue(any("capacity" in error for error in errors))
        self.assertTrue(any("usable address" in error for error in errors))

    def test_rejects_static_address_inside_pool(self):
        settings = dict(self.settings, dib_stork_ip="192.168.2.60")
        self.assertTrue(any("overlaps the metallb range" in error for error in lab_inventory_errors(self.hosts, settings)))

    def test_requires_distinct_domain_controller_hosts_and_addresses(self):
        settings = dict(self.settings, dib_secondary_ip="192.168.2.8", dib_secondary_node="node1")
        errors = lab_inventory_errors(self.hosts, settings)
        self.assertTrue(any("dib_secondary_ip duplicates dib_primary_ip" in error for error in errors))
        self.assertTrue(any("must be different hosts" in error for error in errors))
        settings = dict(self.settings, dib_primary_node="node4")
        self.assertTrue(any("dib_primary_node must name a host" in error for error in lab_inventory_errors(self.hosts, settings)))

    def test_rejects_duplicate_mac_addresses_ignoring_case(self):
        hosts = copy.deepcopy(self.hosts)
        hosts[0]["lan_mac"] = "02:AA:00:00:00:01"
        hosts[1]["lan_mac"] = "02:aa:00:00:00:01"
        self.assertTrue(any("lan_mac duplicates" in error for error in lab_inventory_errors(hosts, self.settings)))

    def test_invalid_subnet_and_missing_nodes(self):
        errors = lab_inventory_errors(self.hosts[:1], dict(self.settings, lab_subnet="192.168.2.1/24"))
        self.assertTrue(any("exactly three" in error for error in errors))
        self.assertTrue(any("lab_subnet" in error for error in errors))

    def test_requires_explicit_macvlan_routing_settings(self):
        settings = dict(
            self.settings,
            macvlan_interface="interface-name-that-is-too-long",
            macvlan_route_table=True,
            macvlan_rule_priority=0,
            longhorn_v2_hugepages_2m=1023,
        )
        errors = lab_inventory_errors(self.hosts, settings)
        self.assertTrue(any("macvlan_interface" in error for error in errors))
        self.assertTrue(any("macvlan_route_table" in error for error in errors))
        self.assertTrue(any("macvlan_rule_priority" in error for error in errors))
        self.assertTrue(any("longhorn_v2_hugepages_2m" in error for error in errors))

    def test_requires_a_pinned_rke2_version_and_first_bootstrap_server(self):
        settings = dict(
            self.settings,
            rke2_version="latest",
            rke2_initial_server="node2",
        )
        errors = lab_inventory_errors(self.hosts, settings)
        self.assertTrue(any("rke2_version must be a pinned version" in error for error in errors))
        self.assertTrue(any("must be first in rke2_servers inventory order" in error for error in errors))

        settings["rke2_initial_server"] = "node4"
        errors = lab_inventory_errors(self.hosts, settings)
        self.assertTrue(any("must name a host in rke2_servers" in error for error in errors))

    def test_rejects_invalid_proxy_ports_and_duplicate_keepalived_priorities(self):
        hosts = copy.deepcopy(self.hosts)
        hosts[1]["keepalived_priority"] = hosts[0]["keepalived_priority"]
        settings = dict(
            self.settings,
            rke2_registration_proxy_port=7443,
            keepalived_virtual_router_id=256,
            haproxy_package_version="",
        )
        errors = lab_inventory_errors(hosts, settings)
        self.assertTrue(any("proxy ports must be different" in error for error in errors))
        self.assertTrue(any("virtual_router_id" in error for error in errors))
        self.assertTrue(any("haproxy_package_version" in error for error in errors))
        self.assertTrue(any("keepalived_priority must be unique" in error for error in errors))


if __name__ == "__main__":
    unittest.main()