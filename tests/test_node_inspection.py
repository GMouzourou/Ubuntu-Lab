import copy
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.inspect_node import (
    parse_cpuinfo,
    pci_bdf_for_block,
    read_holders,
    validate_observations,
)


class NodeInspectionTests(unittest.TestCase):
    def setUp(self):
        self.expected = {
            "hostname": "node1",
            "interface": "enp1s0",
            "ip": "192.168.2.1",
            "mac": "02:00:00:00:00:01",
            "nvme_id": "/dev/disk/by-id/nvme-test",
            "capacity_bytes": 4_000_000_000_000,
        }
        self.observed = {
            "hostname": "node1",
            "os_id": "ubuntu",
            "os_version": "26.04",
            "iommu_group_count": 1,
            "interface": {
                "name": "enp1s0",
                "mac": "02:00:00:00:00:01",
                "operstate": "up",
                "ipv4": ["192.168.2.1"],
            },
            "storage": {
                "path": "/dev/nvme0n1",
                "type": "disk",
                "transport": "nvme",
                "capacity_bytes": 4_000_000_000_000,
                "mounted_paths": [],
                "holders": [],
                "pci_bdf": "0000:01:00.0",
                "iommu_group": "42",
                "iommu_peers": [],
                "same_controller_disks": [],
                "in_use_disk_paths": ["/dev/sda"],
                "root_disk_paths": ["/dev/sda"],
                "shared_group_in_use_disks": [],
                "unmapped_in_use_disks": [],
            },
        }

    def test_accepts_matching_isolated_host_and_disk(self):
        self.assertEqual([], validate_observations(self.observed, self.expected))

    def test_optional_pins_do_not_disable_hardware_safety_checks(self):
        self.expected.pop("mac")
        self.expected.pop("capacity_bytes")
        self.assertEqual([], validate_observations(self.observed, self.expected))
        self.observed["storage"].update(
            mounted_paths=["/dev/nvme0n1p1"], iommu_peers=["0000:01:00.1"]
        )
        errors = validate_observations(self.observed, self.expected)
        self.assertTrue(any("mounted" in error for error in errors))
        self.assertTrue(any("IOMMU group contains" in error for error in errors))

    def test_unpinned_inspection_still_requires_valid_observed_mac_and_capacity(self):
        self.expected.update(mac=None, capacity_bytes=None)
        self.observed["interface"]["mac"] = None
        self.observed["storage"]["capacity_bytes"] = None
        errors = validate_observations(self.observed, self.expected)
        self.assertTrue(any("discover a valid primary interface MAC" in error for error in errors))
        self.assertTrue(any("discover a positive NVMe capacity" in error for error in errors))

    def test_accepts_only_the_configured_vip_alongside_the_primary_ip(self):
        self.expected["api_vip"] = "192.168.2.7"
        self.observed["interface"]["ipv4"].append("192.168.2.7")
        self.assertEqual([], validate_observations(self.observed, self.expected))
        self.observed["interface"]["ipv4"].append("192.168.2.99")
        self.assertTrue(validate_observations(self.observed, self.expected))

    def test_vip_does_not_replace_required_primary_ip(self):
        self.expected["api_vip"] = "192.168.2.7"
        self.observed["interface"]["ipv4"] = ["192.168.2.7"]
        self.assertTrue(validate_observations(self.observed, self.expected))

    def test_extracts_cpu_vendor_model_and_sse42(self):
        cpu = parse_cpuinfo(
            "processor : 0\n"
            "vendor_id : GenuineIntel\n"
            "model name : Example CPU\n"
            "flags : fpu sse4_2 avx\n"
        )
        self.assertEqual(
            {"vendor": "GenuineIntel", "model": "Example CPU", "sse4_2": True},
            cpu,
        )

    def test_reports_missing_sse42(self):
        cpu = parse_cpuinfo("vendor_id : AuthenticAMD\nflags : fpu avx\n")
        self.assertEqual("AuthenticAMD", cpu["vendor"])
        self.assertFalse(cpu["sse4_2"])

    def test_rejects_host_network_and_os_mismatches(self):
        observed = copy.deepcopy(self.observed)
        observed.update(hostname="wrong-node", os_version="24.04")
        observed["interface"].update(mac="02:00:00:00:00:99", ipv4=["192.168.2.99"])
        errors = validate_observations(observed, self.expected)
        self.assertTrue(any("host name" in error for error in errors))
        self.assertTrue(any("OS" in error for error in errors))
        self.assertTrue(any("MAC" in error for error in errors))
        self.assertTrue(any("IPv4" in error for error in errors))

    def test_rejects_wrong_capacity_or_mounted_disk_descendant(self):
        observed = copy.deepcopy(self.observed)
        observed["storage"].update(
            capacity_bytes=1,
            mounted_paths=["/dev/nvme0n1p1"],
        )
        errors = validate_observations(observed, self.expected)
        self.assertTrue(any("capacity" in error for error in errors))
        self.assertTrue(any("mounted" in error for error in errors))

    def test_rejects_os_disk_relationship_and_shared_iommu_group(self):
        observed = copy.deepcopy(self.observed)
        observed["storage"].update(
            in_use_disk_paths=["/dev/nvme0n1"],
            iommu_peers=["0000:01:00.1"],
            shared_group_in_use_disks=["/dev/sda"],
        )
        errors = validate_observations(observed, self.expected)
        self.assertTrue(any("mounted filesystem or swap" in error for error in errors))
        self.assertTrue(any("IOMMU group contains" in error for error in errors))
        self.assertTrue(any("in-use disks share" in error for error in errors))

    def test_pci_lookup_normalizes_lsblk_kernel_name_path(self):
        sysfs_path = Path("/sys/class/block/nvme0n1/device")
        resolved_path = Path("/sys/devices/pci0000:00/0000:01:00.0/nvme/nvme0")
        with (
            patch("scripts.inspect_node.Path.exists", autospec=True, return_value=True) as exists,
            patch(
                "scripts.inspect_node.Path.resolve",
                autospec=True,
                return_value=resolved_path,
            ) as resolve,
        ):
            self.assertEqual("0000:01:00.0", pci_bdf_for_block("/dev/nvme0n1"))

        self.assertEqual(sysfs_path, exists.call_args.args[0])
        self.assertEqual(sysfs_path, resolve.call_args.args[0])

    def test_holder_lookup_normalizes_lsblk_kernel_name_path(self):
        holders_path = Path("/sys/class/block/nvme0n1/holders")
        holder = Path("/sys/class/block/nvme0n1/holders/dm-0")
        with (
            patch(
                "scripts.inspect_node.Path.is_dir",
                autospec=True,
                return_value=True,
            ) as is_dir,
            patch(
                "scripts.inspect_node.Path.iterdir",
                autospec=True,
                return_value=[holder],
            ),
        ):
            self.assertEqual(["dm-0"], read_holders([{"kname": "/dev/nvme0n1"}]))

        self.assertEqual(holders_path, is_dir.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
