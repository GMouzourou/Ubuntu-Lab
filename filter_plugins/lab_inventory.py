import ipaddress
import re

DIB_ADDRESS_KEYS = ("dib_primary_ip", "dib_secondary_ip", "dib_stork_ip")


def lab_inventory_errors(hosts, settings):
    errors = []
    if len(hosts) != 3:
        errors.append("rke2_servers must contain exactly three hosts")
    host_names = [str(host.get("inventory_hostname", "")) for host in hosts]

    rke2_version = settings.get("rke2_version")
    if not isinstance(rke2_version, str) or not re.fullmatch(
        r"v\d+\.\d+\.\d+\+rke2r\d+", rke2_version
    ):
        errors.append("rke2_version must be a pinned version like v1.36.6+rke2r1")
    initial_server = settings.get("rke2_initial_server")
    if initial_server not in host_names:
        errors.append("rke2_initial_server must name a host in rke2_servers")
    elif host_names and host_names[0] != initial_server:
        errors.append("rke2_initial_server must be first in rke2_servers inventory order")

    interface = str(settings.get("macvlan_interface", ""))
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", interface):
        errors.append("macvlan_interface must be a valid Linux interface name (1-15 characters)")
    for key in ("macvlan_route_table", "macvlan_rule_priority"):
        value = settings.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 2**31 - 1:
            errors.append(f"{key} must be a positive integer no greater than 2147483647")
    hugepage_count = settings.get("longhorn_v2_hugepages_2m")
    if not isinstance(hugepage_count, int) or isinstance(hugepage_count, bool) or hugepage_count < 1024:
        errors.append("longhorn_v2_hugepages_2m must be an integer of at least 1024 pages")

    proxy_ports = []
    for key in ("rke2_api_proxy_port", "rke2_registration_proxy_port"):
        value = settings.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 65535:
            errors.append(f"{key} must be an integer from 1 to 65535")
        else:
            proxy_ports.append(value)
    if len(proxy_ports) == 2 and proxy_ports[0] == proxy_ports[1]:
        errors.append("RKE2 API and registration proxy ports must be different")

    router_id = settings.get("keepalived_virtual_router_id")
    if not isinstance(router_id, int) or isinstance(router_id, bool) or not 1 <= router_id <= 255:
        errors.append("keepalived_virtual_router_id must be an integer from 1 to 255")
    for key in ("haproxy_package_version", "keepalived_package_version"):
        value = settings.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{key} must pin an Ubuntu package version")

    try:
        network = ipaddress.ip_network(str(settings.get("lab_subnet", "")), strict=True)
        if network.version != 4:
            raise ValueError("only IPv4 is supported")
    except ValueError:
        errors.append("lab_subnet must be a valid IPv4 network in CIDR notation")
        return errors

    addresses = {}

    def address(label, value):
        try:
            result = ipaddress.IPv4Address(str(value))
        except ipaddress.AddressValueError:
            errors.append(f"{label} must be a valid IPv4 address")
            return None
        if result not in network or result in (network.network_address, network.broadcast_address):
            errors.append(f"{label} must be a usable address in {network}")
        return result

    def reserve(label, value):
        result = address(label, value)
        if result is not None:
            if result in addresses:
                errors.append(f"{label} duplicates {addresses[result]} ({result})")
            else:
                addresses[result] = label
        return result

    for key in ("lab_gateway", "rke2_api_vip", *DIB_ADDRESS_KEYS):
        reserve(key, settings.get(key))
    primary_node = settings.get("dib_primary_node")
    secondary_node = settings.get("dib_secondary_node")
    for key, node in (("dib_primary_node", primary_node), ("dib_secondary_node", secondary_node)):
        if node not in host_names:
            errors.append(f"{key} must name a host in rke2_servers")
    if primary_node is not None and primary_node == secondary_node:
        errors.append("dib_primary_node and dib_secondary_node must be different hosts")

    ranges = {}
    for name in ("metallb", "dhcp"):
        start = address(f"{name}_start", settings.get(f"{name}_start"))
        end = address(f"{name}_end", settings.get(f"{name}_end"))
        if start is not None and end is not None:
            if start > end:
                errors.append(f"{name} range start must not exceed its end")
            else:
                ranges[name] = (start, end)
    if len(ranges) == 2 and max(ranges["metallb"][0], ranges["dhcp"][0]) <= min(ranges["metallb"][1], ranges["dhcp"][1]):
        errors.append("MetalLB and DHCP ranges must not overlap")

    names = set()
    mac_addresses = {}
    keepalived_priorities = set()
    for host in hosts:
        name = str(host.get("inventory_hostname", ""))
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,13}[A-Za-z0-9])?", name):
            errors.append(f"{name}: hostname must be 1-15 letters, digits or hyphens and cannot begin or end with a hyphen")
        if name.lower() in names:
            errors.append(f"{name}: hostname must be unique ignoring case")
        names.add(name.lower())
        for key in ("ansible_host", "macvlan_shim_ip"):
            reserve(f"{name}.{key}", host.get(key))
        interface = str(host.get("lan_interface", ""))
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", interface):
            errors.append(f"{name}: lan_interface must be a valid Linux interface name (1-15 characters)")
        elif interface == settings.get("macvlan_interface"):
            errors.append(f"{name}: lan_interface and macvlan_interface must differ")
        mac = str(host.get("lan_mac", "")).lower()
        if "lan_mac" in host and not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac):
            errors.append(f"{name}: set a valid lan_mac")
        elif mac and mac in mac_addresses:
            errors.append(f"{name}: lan_mac duplicates {mac_addresses[mac]}")
        elif mac:
            mac_addresses[mac] = name
        disk = str(host.get("longhorn_nvme_id", ""))
        if not disk.startswith("/dev/disk/by-id/") or "REPLACE_WITH" in disk or disk.endswith("/"):
            errors.append(f"{name}: set longhorn_nvme_id to a stable /dev/disk/by-id/ path")
        capacity = host.get("longhorn_nvme_capacity_bytes")
        if "longhorn_nvme_capacity_bytes" in host and (
            not isinstance(capacity, int) or isinstance(capacity, bool) or capacity <= 0
        ):
            errors.append(f"{name}: set longhorn_nvme_capacity_bytes to a positive integer")
        user = str(host.get("ansible_user", ""))
        if "ansible_user" in host and (not user or "REPLACE_WITH" in user):
            errors.append(f"{name}: set ansible_user")
        priority = host.get("keepalived_priority")
        if not isinstance(priority, int) or isinstance(priority, bool) or not 1 <= priority <= 254:
            errors.append(f"{name}: keepalived_priority must be an integer from 1 to 254")
        elif priority in keepalived_priorities:
            errors.append(f"{name}: keepalived_priority must be unique")
        else:
            keepalived_priorities.add(priority)

    for ip, label in addresses.items():
        for name, (start, end) in ranges.items():
            if start <= ip <= end:
                errors.append(f"{label} ({ip}) overlaps the {name} range")
    suffix = str(settings.get("lab_dns_suffix", ""))
    if not suffix or "REPLACE_WITH" in suffix:
        errors.append("set lab_dns_suffix")
    return errors


def lab_address_range_cidrs(start, end):
    return [
        str(network)
        for network in ipaddress.summarize_address_range(
            ipaddress.IPv4Address(str(start)), ipaddress.IPv4Address(str(end))
        )
    ]


class FilterModule:
    def filters(self):
        return {
            "lab_inventory_errors": lab_inventory_errors,
            "lab_address_range_cidrs": lab_address_range_cidrs,
        }