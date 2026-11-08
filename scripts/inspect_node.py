import json
import os
import platform
import re
import socket
import subprocess
import sys
from pathlib import Path


PCI_BDF = re.compile(r"(?<![0-9a-f])[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7](?![0-9a-f])")


def command_output(argv):
    return subprocess.run(argv, check=True, capture_output=True, text=True).stdout


def flatten(rows):
    for row in rows:
        yield row
        yield from flatten(row.get("children") or [])


def filesystem_rows(rows):
    for row in rows:
        yield row
        yield from filesystem_rows(row.get("children") or [])


def canonical(path):
    return os.path.realpath(path)


def device_ancestors(source, cache):
    source = source.partition("[")[0]
    if not source.startswith("/dev/"):
        return set()
    if source not in cache:
        output = command_output(
            [
                "lsblk",
                "--json",
                "--paths",
                "--inverse",
                "--output",
                "PATH,TYPE",
                "--",
                source,
            ]
        )
        rows = flatten(json.loads(output).get("blockdevices", []))
        cache[source] = {
            canonical(row["path"])
            for row in rows
            if row.get("type") == "disk" and row.get("path")
        }
    return cache[source]


def pci_bdf_for_block(kname):
    device_path = Path("/sys/class/block") / Path(kname).name / "device"
    if not device_path.exists():
        return None
    matches = PCI_BDF.findall(str(device_path.resolve(strict=True)))
    return matches[-1] if matches else None


def iommu_group_for_pci(bdf):
    if not bdf:
        return None
    group_link = Path("/sys/bus/pci/devices") / bdf / "iommu_group"
    if not group_link.exists():
        return None
    return group_link.resolve(strict=True).name


def read_holders(rows):
    holders = set()
    for row in rows:
        kname = Path(row["kname"]).name if row.get("kname") else None
        if not kname:
            continue
        holder_dir = Path("/sys/class/block") / kname / "holders"
        if holder_dir.is_dir():
            holders.update(path.name for path in holder_dir.iterdir())
    return sorted(holders)


def parse_meminfo():
    values = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, _, remainder = line.partition(":")
        value = remainder.strip().split()[0]
        if key in {"MemTotal", "HugePages_Total", "HugePages_Free", "Hugepagesize"}:
            values[key] = int(value)
    return values


def parse_cpuinfo(contents):
    fields = {}
    for line in contents.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip() in {"vendor_id", "model name", "flags"}:
            fields[key.strip()] = value.strip()
    flags = set(fields.get("flags", "").split())
    return {
        "vendor": fields.get("vendor_id"),
        "model": fields.get("model name"),
        "sse4_2": "sse4_2" in flags,
    }


def collect_observations(expected):
    release = platform.freedesktop_os_release()
    interface_path = Path("/sys/class/net") / expected["interface"]
    ip_data = json.loads(
        command_output(
            ["ip", "-json", "-4", "address", "show", "dev", expected["interface"]]
        )
    )
    ipv4 = sorted(
        address["local"]
        for interface in ip_data
        for address in interface.get("addr_info", [])
        if address.get("family") == "inet" and address.get("scope") == "global"
    )

    block_data = json.loads(
        command_output(
            [
                "lsblk",
                "--json",
                "--bytes",
                "--paths",
                "--output",
                "PATH,KNAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,PKNAME,TRAN",
            ]
        )
    )
    block_rows = list(flatten(block_data.get("blockdevices", [])))
    target_path = str(Path(expected["nvme_id"]).resolve(strict=True))
    target_rows = [
        row for row in block_rows if row.get("path") and canonical(row["path"]) == target_path
    ]
    if len(target_rows) != 1:
        raise RuntimeError("stable NVMe identifier did not resolve to exactly one block device")
    target = target_rows[0]
    target_tree = list(flatten([target]))

    mounts_data = json.loads(
        command_output(
            [
                "findmnt",
                "--json",
                "--real",
                "--evaluate",
                "--output",
                "SOURCE,TARGET,FSTYPE",
            ]
        )
    )
    mounts = list(filesystem_rows(mounts_data.get("filesystems", [])))
    root_sources = [
        row.get("source")
        for row in mounts
        if row.get("target") == "/" and row.get("source")
    ]
    if len(root_sources) != 1:
        raise RuntimeError("could not identify exactly one root filesystem source")

    swap_sources = [
        line.strip()
        for line in command_output(
            ["swapon", "--show", "--noheadings", "--raw", "--output", "NAME"]
        ).splitlines()
        if line.strip()
    ]
    ancestor_cache = {}
    root_disks = device_ancestors(root_sources[0], ancestor_cache)
    if not root_disks:
        raise RuntimeError("could not identify physical disks backing the root filesystem")
    in_use_disks = set(root_disks)
    for row in mounts:
        in_use_disks.update(device_ancestors(row.get("source", ""), ancestor_cache))
    for source in swap_sources:
        in_use_disks.update(device_ancestors(source, ancestor_cache))

    target_mounts = sorted(
        row["path"]
        for row in target_tree
        if row.get("path")
        and any(
            point
            for point in (
                row.get("mountpoints")
                if isinstance(row.get("mountpoints"), list)
                else [row.get("mountpoints")]
            )
        )
    )
    target_kname = target.get("kname")
    target_bdf = pci_bdf_for_block(target_kname) if target_kname else None
    target_group = iommu_group_for_pci(target_bdf)

    group_peers = []
    if target_bdf and target_group:
        devices_dir = (
            Path("/sys/kernel/iommu_groups") / target_group / "devices"
        )
        if devices_dir.is_dir():
            group_peers = sorted(
                path.name for path in devices_dir.iterdir() if path.name != target_bdf
            )

    disks = [row for row in block_rows if row.get("type") == "disk"]
    same_controller_disks = sorted(
        canonical(row["path"])
        for row in disks
        if row.get("path")
        and canonical(row["path"]) != target_path
        and row.get("kname")
        and target_bdf
        and pci_bdf_for_block(row["kname"]) == target_bdf
    )
    shared_group_in_use_disks = []
    unmapped_in_use_disks = []
    for row in disks:
        path = canonical(row["path"]) if row.get("path") else None
        if not path or path == target_path or path not in in_use_disks:
            continue
        other_bdf = pci_bdf_for_block(row.get("kname", ""))
        if other_bdf is None:
            unmapped_in_use_disks.append(path)
        elif iommu_group_for_pci(other_bdf) == target_group:
            shared_group_in_use_disks.append(path)

    target_mount_holders = read_holders(target_tree)
    memory = parse_meminfo()
    cpu = parse_cpuinfo(Path("/proc/cpuinfo").read_text())
    return {
        "hostname": socket.gethostname(),
        "os_id": release.get("ID"),
        "os_version": release.get("VERSION_ID"),
        "kernel_release": platform.release(),
        "architecture": platform.machine(),
        "cpu_count": os.cpu_count(),
        "cpu_vendor": cpu["vendor"],
        "cpu_model": cpu["model"],
        "cpu_sse4_2": cpu["sse4_2"],
        "memory_total_kib": memory.get("MemTotal"),
        "hugepages_total": memory.get("HugePages_Total"),
        "hugepages_free": memory.get("HugePages_Free"),
        "hugepages_size_kib": memory.get("Hugepagesize"),
        "iommu_group_count": len(list(Path("/sys/kernel/iommu_groups").iterdir()))
        if Path("/sys/kernel/iommu_groups").is_dir()
        else 0,
        "interface": {
            "name": expected["interface"],
            "mac": (interface_path / "address").read_text().strip().lower(),
            "operstate": (interface_path / "operstate").read_text().strip().lower(),
            "ipv4": ipv4,
        },
        "storage": {
            "stable_id": expected["nvme_id"],
            "path": target_path,
            "type": target.get("type"),
            "transport": (target.get("tran") or "").lower(),
            "capacity_bytes": target.get("size"),
            "mounted_paths": target_mounts,
            "holders": target_mount_holders,
            "pci_bdf": target_bdf,
            "iommu_group": target_group,
            "iommu_peers": group_peers,
            "same_controller_disks": same_controller_disks,
            "in_use_disk_paths": sorted(in_use_disks),
            "root_disk_paths": sorted(root_disks),
            "shared_group_in_use_disks": sorted(shared_group_in_use_disks),
            "unmapped_in_use_disks": sorted(unmapped_in_use_disks),
        },
    }


def validate_observations(observed, expected):
    errors = []
    if observed.get("hostname") != expected["hostname"]:
        errors.append("host name does not match inventory")
    if observed.get("os_id") != "ubuntu" or observed.get("os_version") != "26.04":
        errors.append("host OS must be Ubuntu 26.04")

    interface = observed.get("interface", {})
    if interface.get("name") != expected["interface"]:
        errors.append("primary interface does not match inventory")
    if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", str(interface.get("mac", ""))):
        errors.append("could not discover a valid primary interface MAC")
    if expected.get("mac") and interface.get("mac") != expected["mac"].lower():
        errors.append("primary interface MAC does not match inventory")
    if interface.get("operstate") != "up":
        errors.append("primary interface is not up")
    addresses = interface.get("ipv4", [])
    allowed_addresses = {expected["ip"]}
    if expected.get("api_vip"):
        allowed_addresses.add(expected["api_vip"])
    if expected["ip"] not in addresses or not set(addresses) <= allowed_addresses:
        errors.append("primary interface IPv4 addresses do not exactly match inventory")

    storage = observed.get("storage", {})
    if storage.get("type") != "disk" or storage.get("transport") != "nvme":
        errors.append("stable identifier does not resolve to an NVMe disk")
    capacity = storage.get("capacity_bytes")
    if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity <= 0:
        errors.append("could not discover a positive NVMe capacity")
    if expected.get("capacity_bytes") is not None and capacity != expected["capacity_bytes"]:
        errors.append("NVMe capacity does not match inventory")
    if storage.get("mounted_paths"):
        errors.append("selected NVMe or one of its descendants is mounted")
    if storage.get("holders"):
        errors.append("selected NVMe or one of its descendants has active holders")
    if storage.get("path") in storage.get("in_use_disk_paths", []):
        errors.append("selected NVMe backs a mounted filesystem or swap device")
    if storage.get("path") in storage.get("root_disk_paths", []):
        errors.append("selected NVMe backs the root filesystem")
    if not storage.get("pci_bdf"):
        errors.append("could not identify the NVMe PCI controller")
    if not storage.get("iommu_group") or not observed.get("iommu_group_count"):
        errors.append("could not verify an active IOMMU group for the NVMe")
    if storage.get("iommu_peers"):
        errors.append("NVMe IOMMU group contains other PCI devices")
    if storage.get("same_controller_disks"):
        errors.append("other block disks share the NVMe controller")
    if storage.get("shared_group_in_use_disks"):
        errors.append("other in-use disks share the NVMe IOMMU group")
    if storage.get("unmapped_in_use_disks"):
        errors.append("could not verify PCI/IOMMU relationships for in-use disks")
    return errors


def main():
    expected = {
        "hostname": os.environ["LAB_EXPECTED_HOSTNAME"],
        "interface": os.environ["LAB_PRIMARY_INTERFACE"],
        "ip": os.environ["LAB_EXPECTED_IP"],
        "api_vip": os.environ.get("LAB_API_VIP"),
        "mac": os.environ.get("LAB_EXPECTED_MAC") or None,
        "nvme_id": os.environ["LAB_NVME_ID"],
        "capacity_bytes": int(os.environ["LAB_NVME_CAPACITY_BYTES"]) if os.environ.get("LAB_NVME_CAPACITY_BYTES") else None,
    }
    try:
        observed = collect_observations(expected)
    except (OSError, ValueError, subprocess.CalledProcessError, json.JSONDecodeError) as error:
        print(f"read-only host inspection failed: {error}", file=sys.stderr)
        return 1
    observed["errors"] = validate_observations(observed, expected)
    print(json.dumps(observed, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
