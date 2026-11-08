# Inventory and validation

For setup and checks in first-install order, see the
[fresh deployment walkthrough](deployment.md). Run from the repository root so
[ansible.cfg](../ansible.cfg) supplies plugins, inventory and group-variable precedence.

Edit the ignored local inventory, never the public example with real credentials.
Its hardware placeholders deliberately fail validation. An external inventory
must also have access to the project's `group_vars`. Use `-i` on each Ansible
command to select a different inventory.

## Required facts and choices

| Scope | Required fields | Meaning |
| --- | --- | --- |
| Each of three `rke2_servers` hosts | Inventory hostname, `ansible_host` | Actual short hostname and persistent static physical LAN IPv4 |
| Each host | `lan_interface`, `macvlan_shim_ip` | Physical NIC name and independently reserved shim address |
| Each host | `longhorn_nvme_id` | Full stable `/dev/disk/by-id/` path to the dedicated whole NVMe |
| LAN | `lab_subnet`, `lab_gateway`, `lab_dns_suffix` | Network CIDR, gateway and intended domain suffix |
| Cluster/domain | `rke2_api_vip`, `dib_primary_ip`, `dib_secondary_ip`, `dib_stork_ip` | Four independently reserved addresses |
| Pools | `metallb_start`, `metallb_end`, `dhcp_start`, `dhcp_end` | Inclusive unused, non-overlapping service and lease ranges |

Do not derive static addresses by arithmetic or infer a NIC/disk from its name.
Both controller nodes must differ. Stork can run on any node, so DIB preparation
currently requires the same physical LAN interface name on all three.

## Optional and derived inputs

| Field | Default / purpose |
| --- | --- |
| `ansible_user` | SSH configuration or current account; override for another sudo-capable account |
| `lan_mac` | Discovered from the selected NIC; an explicit value is a strict safety assertion |
| `longhorn_nvme_capacity_bytes` | Discovered exact byte capacity; an explicit integer is a strict safety assertion |
| `rke2_initial_server` | First inventory server; an override must still be first |
| `dib_primary_node`, `dib_secondary_node` | Initial server and second server respectively |
| `keepalived_priority` | 150, 140, 130 in inventory order; overrides must be unique integers 1-254 |
| `keepalived_virtual_router_id` | 4; select another unused VRRP group ID if necessary |
| `macvlan_interface`, `macvlan_route_table`, `macvlan_rule_priority` | `macvlan-host`, 100, 100; override only for real conflicts |
| `rke2_api_proxy_port`, `rke2_registration_proxy_port` | 7443 and 7345, distinct from RKE2's 6443/9345 |
| `longhorn_v2_hugepages_2m` | 2048; confirm adequate RAM before preparation |

[defaults.yml](../inventory/group_vars/all/defaults.yml) holds shared defaults;
[versions.yml](../inventory/group_vars/all/versions.yml) holds artifact pins.
Explicit inventory overrides retain precedence. Check port listeners with
`sudo ss -lntp`, policy rules with `ip rule show`, and package availability with
`apt-cache policy haproxy keepalived`. Do not silently substitute missing pins.
Passwords and private keys belong in [encrypted custody](credentials.md), not here.

## Collect physical network facts

Run these read-only commands on each node:

```bash
hostnamectl --static
id -un
ip addr show
ip -4 route show default
```

Choose the physical interface carrying the required static address, not loopback,
a CNI/bridge interface or the macvlan shim. The heading gives `lan_interface`,
`link/ether` gives the optional MAC pin, and `inet` without its CIDR gives
`ansible_host`. Inspect just that interface once identified.

The default route's `via` gives the gateway and `dev` should match the LAN NIC.
Derive the network CIDR from the address/prefix, not the host address. Confirm
these settings are persistent static configuration, not temporary DHCP leases.

## Identify the whole NVMe

```bash
ls -l /dev/disk/by-id
lsblk --bytes --paths --output NAME,TYPE,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINTS
findmnt /
swapon --show
```

Match model, serial, capacity, symlink target and all descendants against the
dedicated disposable disk. Prefer a unique namespace identifier such as
`nvme-eui.*` when available. The resolved target must be `TYPE disk`, such as
`/dev/nvme1n1`, not `TYPE part`, `/dev/nvme1n1p1` or a `-partN` alias.
Do not use the changeable kernel name as the inventory identifier.

After selecting the actual stable ID:

```bash
disk=/dev/disk/by-id/REPLACE_WITH_WHOLE_NVME_ID
readlink -f -- "$disk"
lsblk --bytes --paths --output NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS -- "$disk"
lsblk --bytes --nodeps --noheadings --output SIZE -- "$disk"
```

The optional capacity pin is an integer of exact bytes, not advertised GB/TB.
Partitions, signatures, LVM, RAID, swap, mounts or shared controllers require
investigation. An unmounted disk is not necessarily unused. Never wipe or format
during discovery; these commands do not authorize enrollment.

## Validation

```bash
.venv/bin/ansible-playbook site.yml --tags preflight
.venv/bin/ansible-playbook site.yml --tags host-inspection
```

The first command runs only locally: it validates structure, resources, ranges
and required fields, not real address conflicts or disk safety.

The second connects over SSH without escalation or changes. It checks host/OS,
NIC/address/link, disk type/capacity, root/mount/swap/holder relationships, PCI
controller and IOMMU isolation, and reports CPU/SSE4.2, memory and hugepages.
The configured API VIP may coexist with the primary address; unrelated extra
addresses are rejected. It does not detect another LAN DHCP server.

Run host inspection **before Longhorn takes ownership**. After enrollment the
kernel disk/by-id path can disappear; use the protected identity record and
[Longhorn validation](components/storage.md), not disk reinitialization.
