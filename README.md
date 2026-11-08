# Ubuntu-Lab

A three-node RKE2 home lab running two Domain-In-A-Box domain controllers on Longhorn V2 block storage, with replicated directory services, manual DHCP takeover, and an optional ExternalDNS bridge.

## Repository Layout and Deployment Order

Playbooks now live in [`playbooks/`](playbooks/) with stage prefixes. Run commands
from the repository root so [`ansible.cfg`](ansible.cfg) supplies the inventory,
filter plugins and SSH pipelining. Existing commands using root-level playbook
names must use the new paths shown below.

Shared defaults live in [`inventory/group_vars/all/defaults.yml`](inventory/group_vars/all/defaults.yml).
All tested artifact versions and checksums are collected in
[`inventory/group_vars/all/versions.yml`](inventory/group_vars/all/versions.yml).
Explicit inventory values still override those defaults; the configuration sets
Ansible's group-variable precedence accordingly. Existing local inventories and
Vault files need not be changed.

[`site.yml`](site.yml) provides stage tags and puts PostgreSQL before DIB, and
PostgreSQL/Valkey before Gitea. It is **not an unattended fresh-host installer**:
reboot and explicitly approved whole-NVMe enrollment remain separate operations.
The optional ExternalDNS stage is excluded by default, and its unpublished chart
checksum remains a blocking gate. See the [deployment order and safety boundaries](docs/deployment.md).

## Current Development Deployment

The live lab is testing **unreleased v0.6.0**. Both controllers and Stork use the
locally built `0.6.0-development-80360d05` image; the ExternalDNS bridge uses
`0.6.0-development-80360d05.2`. The existing controller volumes and credentials
were preserved during the upgrade. These images were sideloaded on all three nodes,
not published.

The normal Domain-In-A-Box defaults remain pinned to published **v0.5.1**.
Keep using the active development values override when installing or validating
this lab: an ordinary install without it is not an approved downgrade.
Never substitute a development artifact for a published checksum.
The bridge's default checksum is deliberately unset until a verified release
artifact is available.

Real-LAN Ubuntu checks pass for DHCP-learned `.8,.9` DNS servers, A/PTR registration,
verified LDAPS/GSSAPI, `adcli --use-ldaps` join and machine trust, ticket renewal,
SYSVOL reads, and online SSSD/NSS/PAM authentication (including wrong-password
rejection). Container resolver hooks intended for systemd-resolved were disabled
only inside the disposable non-systemd client. Two genuine primary-controller
outages also pass online Ubuntu authentication, renewal and SYSVOL reads, manual
DHCP takeover/resume, and ExternalDNS lifecycle/failover. The cluster was restored
and all disposable client/AD/DNS resources removed. These checks are not Windows or
physical-node disaster acceptance; see [PROJECT_PLAN.md](PROJECT_PLAN.md).

## Prerequisites

Start with three fresh, minimal Ubuntu Server 26.04 LTS installations. Before running the planned automation, each server must have:

- A unique hostname of no more than 15 characters and a DNS suffix appropriate for the domain being created.
- A unique static IP address and subnet mask on the same LAN subnet as the other servers, with a working default gateway and internet access. Addresses must not be used by other devices.
- Working DNS resolution independent of Domain-In-A-Box for bootstrap and recovery, including after a full cluster shutdown. A gateway that provides DNS is suitable.
- Working host time synchronization independent of Domain-In-A-Box.
- SSH access from the Ansible control machine and an account with sudo privileges.
- A dedicated NVMe drive for Longhorn V2, separate from the OS drive. **All data on this drive must be considered disposable and may be destroyed.** Back up anything needed before provisioning.

The hardware and firmware must meet the chosen Longhorn version's V2 requirements, including IOMMU, drivers, memory, and hugepages. These requirements and the disk identities must be verified before storage is configured; destructive operations require explicit confirmation.

## Information To Supply

The Ansible inventory requires, for each server, its hostname, static IP, primary NIC name and MAC address, a separate static IP for the host macvlan shim, the dedicated NVMe's stable identifier and capacity in bytes, and a unique Keepalived priority. Project defaults supply the shim interface name, route-table ID, source-rule priority, API and registration proxy ports, VRRP ID, and Longhorn V2 2 MiB hugepage count: `macvlan-host`, table `100`, priority `100`, ports `7443`/`7345`, VRRP ID `4`, and `2048` hugepages (4 GiB). Override them in the inventory only when necessary. The shim and its routes allow host services to reach the Domain-In-A-Box controller and Stork LAN addresses.

Also prepare the LAN subnet and gateway, DNS suffix/domain, API virtual IP, the two Domain-In-A-Box controller addresses and the Stork LAN address, the MetalLB address range, and the Kea DHCP range. All addresses and ranges must be unused and non-overlapping.

Domain-In-A-Box/Kea is intended to be the **only active DHCP server** on the target LAN. Disable any existing DHCP server before enabling Kea; during rollback, stop Kea before re-enabling another DHCP server.

## Inventory Preflight

On the Ansible control machine, use Python 3.13 or newer and install the pinned Ansible dependency in a virtual environment:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp inventory/example.yml inventory/lab.yml
```

Fill in `inventory/lab.yml` with the actual addresses and hardware details. It is ignored by Git; do not put passwords, tokens, or private keys in it. The example addresses are illustrative, and its hardware placeholders deliberately fail validation.

### Collecting Inventory Values

Run the following read-only commands over SSH on **each node**. Record results against that node's entry in `inventory/lab.yml`; hardware names and identifiers may differ between nodes.

```bash
hostnamectl --static
id -un
ip addr show
ip -4 route show default
```

- Use the node's short hostname as its inventory name (for example, `node1`); it must match the configured hostname and be no more than 15 characters.
- Omit `ansible_user` to use SSH configuration or the current account, or set it to the actual sudo-capable SSH account when different.
- In `ip addr show`, find the physical LAN interface carrying the node's static IPv4 address. Its heading gives `lan_interface` (for example, `enp130s0`), its `link/ether` value gives `lan_mac`, and its `inet` address **without** the CIDR suffix gives `ansible_host`. Do not select `lo`, `macvlan-host`, a bridge, or a CNI interface. Once selected, inspect just that interface with `ip addr show dev enp130s0`, replacing the example name.
- The default route's `via` address gives `lab_gateway`; its `dev` should match the intended LAN interface. Derive `lab_subnet` from the address and prefix: for example, `192.168.2.1/24` belongs to `192.168.2.0/24`. Do not copy the host address into `lab_subnet`.
- Confirm these are the intended persistent static settings, not temporary addresses or a DHCP lease.

#### Identifying the Longhorn NVMe (Not a Partition)

Inspect the disks before selecting anything:

```bash
ls -l /dev/disk/by-id
lsblk --bytes --paths --output NAME,TYPE,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINTS
findmnt /
swapon --show
```

Choose the **dedicated disposable NVMe**, not the OS disk. Match the by-id symlink target to `lsblk`, checking model, serial, capacity, and all child devices.

- Set `longhorn_nvme_id` to the full stable path, for example `/dev/disk/by-id/nvme-eui.EXAMPLE`. Use an actual identifier from that node, not this placeholder.
- A whole NVMe namespace resolves to a device such as `/dev/nvme1n1` with `TYPE` **`disk`**. A partition resolves to `/dev/nvme1n1p1` with `TYPE` **`part`**; its by-id name usually ends in `-part1`, `-part2`, etc. **Do not select a partition or a `-partN` symlink.** Longhorn V2 requires the whole dedicated block device for this project.
- Multiple by-id aliases can refer to the same disk. Prefer a unique namespace identifier such as an `nvme-eui.*` alias when available; confirm its resolved target rather than trusting the filename alone. Do not use the changeable `/dev/nvme1n1` name as the inventory identifier.
- If the candidate already contains partitions, filesystems, LVM, RAID, swap, or mounted descendants, **stop and investigate**. An unmounted disk is not necessarily unused. Do not delete partitions, wipe signatures, or format it while collecting inventory. The later provisioning step requires separate safety checks and explicit destruction approval.
- Never select an OS disk just because one of its partitions is unused. Use a separate NVMe and confirm controller/IOMMU isolation with the host preflight.

After choosing the stable path, replace the example below and check the whole device and its exact byte capacity:

```bash
disk=/dev/disk/by-id/REPLACE_WITH_WHOLE_NVME_ID
readlink -f -- "$disk"
lsblk --bytes --paths --output NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS -- "$disk"
lsblk --bytes --nodeps --noheadings --output SIZE -- "$disk"
```

Optionally pin `lan_mac` and `longhorn_nvme_capacity_bytes` to the observed MAC and exact byte capacity. Capacity must be an integer without units or thousands separators, not advertised GB/TB or a partition's capacity. If omitted, inspection discovers and reports these values; enrollment still records the verified capacity and enforces all storage-isolation and ownership checks. Listing commands alone do not authorize disk use.

#### Values Chosen for the Lab

These are design choices, not values to discover from `ip addr show`:

| Inventory field | How to choose or confirm it |
| --- | --- |
| `lab_dns_suffix` | Choose the intended domain, such as `domain.home.arpa`; do not blindly copy the current resolver's search suffix. |
| `macvlan_shim_ip` | Reserve one additional unused LAN address per node, distinct from its `ansible_host`. |
| `rke2_api_vip` | Reserve an unused LAN address for the Kubernetes API virtual IP. |
| `dib_primary_ip`, `dib_secondary_ip`, `dib_stork_ip` | Reserve three more unused LAN addresses: one per domain controller and one for the Stork monitoring server. Clients use both controller addresses for DNS. Choose them carefully: Helm upgrades do not reconcile persisted Kea HA, BIND, Chrony or Samba network settings. Changing an address requires a backed-up, coordinated offline migration or tearing down and redeploying the domain ([Domain-In-A-Box #52](https://github.com/GMouzourou/Domain-In-A-Box/issues/52)); changing inventory alone is unsafe. |
| `dib_primary_node`, `dib_secondary_node` | Default to the first and second `rke2_servers` hosts; optional overrides must name different hosts. Each controller's directory volume and LAN address are pinned to its node. |
| `metallb_start`, `metallb_end` | Reserve an inclusive unused LAN range for load-balancer services. |
| `dhcp_start`, `dhcp_end` | Choose the inclusive Kea lease range, outside all static reservations and the MetalLB range. |
| `keepalived_priority` | Defaults to 150, 140, 130 in inventory order. Optional overrides must be unique integers from 1 to 254; higher priority is preferred. |
| `keepalived_virtual_router_id` | Choose an ID from 1 to 255 not used by another VRRP group on the LAN. |
| `rke2_initial_server` | Defaults to the first `rke2_servers` host; an override must still be first in inventory order. |
| `macvlan_interface`, `macvlan_route_table`, `macvlan_rule_priority` | Retain the example values only if they do not conflict with existing interfaces, route tables, or policy rules. Inspect `ip link show`, `ip rule show`, and `ip route show table all`. |
| `rke2_api_proxy_port`, `rke2_registration_proxy_port` | Retain 7443/7345 if available; check existing listeners with `sudo ss -lntp`. Do not use RKE2's own 6443/9345 listener ports. |
| `longhorn_v2_hugepages_2m` | The example reserves 2048 pages (4 GiB) per node. Confirm sufficient RAM with `free -h` and the selected Longhorn requirements. |
| `rke2_version` | Use the project-tested pin in `inventory/group_vars/all/versions.yml` unless deliberately validating a different release. |
| `haproxy_package_version`, `keepalived_package_version` | Use the tested pins if available for the target Ubuntu release; inspect availability with `apt-cache policy haproxy keepalived`. Do not silently substitute versions. |

Check router reservations, existing DHCP leases/ranges, and your address records before allocating addresses. A failed ping does not establish that an address is unused. Keep the existing bootstrap DNS/time sources working; do not disable the existing DHCP service until the planned Kea cutover.

### Validating the Completed Inventory

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/00-preflight.yml
```

This check runs only on the control machine and validates the inventory's structure, address ranges, and required fields. It does **not** connect to servers, detect other devices or DHCP servers, or verify that an NVMe is safe to use. Host and disk checks must pass before any destructive storage operation.

## Read-Only Host and NVMe Checks

After SSH key authentication is configured and the offline preflight passes, inspect the nodes without changing their configuration or disks:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/00-host-preflight.yml
```

The check verifies each node's hostname, Ubuntu version, configured NIC name/MAC/IPv4 address and link state, plus the selected NVMe's stable identifier, device type, exact capacity, mounts, holders, relationship to mounted/swap/root storage, PCI controller, and IOMMU group isolation. The configured API VIP may coexist with the required primary IP after Keepalived is deployed; unrelated extra addresses are rejected. It also reports CPU vendor/model, architecture, kernel, SSE4.2 support, memory, and current hugepage size/count. It runs without privilege escalation; it does not install packages, configure the host, or initialize or modify disks. An ambiguous or shared storage relationship fails closed and needs investigation before provisioning. It does not detect LAN address conflicts or other DHCP servers. Run this before Longhorn claims an NVMe controller; afterward the kernel disk/by-id path can disappear as described below.

Later tasks that need sudo can use Ansible's `--ask-become-pass`; Ansible prompts once per playbook invocation, not once per privileged task. Enter that password in the local terminal, never in the inventory or chat.

## HAProxy and Keepalived

`playbooks/20-configure-load-balancer.yml` installs the pinned Ubuntu package versions, templates HAProxy and Keepalived from the explicit inventory, and validates both configurations before applying them. Its Keepalived check reads HAProxy's local Unix stats socket and demotes a node only if HAProxy is unavailable or either the API or registration backend has no healthy server; it does not store or read the RKE2 agent token.

The playbook updates one server at a time and changes VIP ownership as required. Syntax-check it with:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/20-configure-load-balancer.yml --syntax-check
```

Do not apply it until the RKE2 API VIP is included in every server's `tls-san` and a maintenance window is planned. Syntax checks and local template tests do not replace a live VIP failover test.

## Host Preparation

`playbooks/10-prepare-hosts.yml` installs the RKE2/Longhorn host packages (including `cryptsetup` and `dmsetup`), validates the Intel x86_64/SSE4.2 and kernel prerequisites, loads and persists kernel modules, applies sysctls, disables swap, configures 4 GiB of 2 MiB hugepages with Intel IOMMU, and creates the macvlan shim with guarded route/policy-rule setup. It has been applied and verified on all three nodes. Syntax-check it with:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/10-prepare-hosts.yml --syntax-check
```

It does not reboot hosts or configure disks. A reboot is required before hugepages and IOMMU settings take effect. After host preparation is verified, use `playbooks/10-reboot-hosts.yml` to reboot one host at a time and wait for each to return:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/10-reboot-hosts.yml --ask-become-pass
```

The reboot play stops if a node fails to return. Verify hugepages, IOMMU, and routing after the reboot before installing Longhorn. The preparation playbook changes host configuration and routes, so inspect the inventory and plan a maintenance window before applying it with `--ask-become-pass`.

The shim uses `noprefixroute` and removes a matching legacy kernel-connected shim subnet route so it cannot take over ordinary LAN traffic. The explicit controller `/32` route stays on the shim; the shim source-policy table uses an on-link gateway. Before RKE2 bootstrap, check `ip -4 route get PEER_NODE_IP` for every other server: it must report the physical `lan_interface` and that node's primary `ansible_host` as `src`, not its shim IP. Incorrect source selection can cause etcd peer TLS rejection even when the certificate chain is valid.

Read-only checks on all three Ubuntu 26.04.1 nodes confirmed that `open-iscsi` 2.1.11-3ubuntu3.1 provides `iscsid.service`, and that `update-grub` invokes `grub-mkconfig`, which sources `/etc/default/grub.d/*.cfg`. The staged service name and GRUB drop-in path therefore match the installed system. The inventory user requires sudo authentication; `--ask-become-pass` prompts once per playbook invocation. These checks did not change the nodes.

## RKE2 Bootstrap

`playbooks/20-bootstrap-rke2.yml` installs the inventory-pinned RKE2 version, starts the initial server first, and joins the remaining servers one at a time through the initial server's LAN address. Every server config includes the API VIP in `tls-san`. HAProxy/Keepalived is now deployed separately to proxy API and registration traffic through the VIP. The token is rendered only to a root-owned mode-`0600` config file, and secret-bearing Ansible tasks suppress output.

The planned home CA hierarchy will use one root trust anchor for both RKE2 and workload TLS, with separate RKE2 and workload intermediate CAs. The selected RKE2 bootstrap helper is the official [`generate-custom-ca-certs.sh`](https://github.com/k3s-io/k3s/blob/9980504196ce0cb53c8e04756598d6f8982a5756/contrib/util/generate-custom-ca-certs.sh), pinned by commit and checksum in `inventory/group_vars/all/versions.yml`. The playbook generates RKE2 component CAs in a private control-machine temporary directory and copies only the required artifacts to the initial server. The root private key stays offline; the RKE2 intermediate private key is held in the encrypted `inventory/pki-vault.yml` and used only during generation. The separate workload intermediate is reserved for cert-manager. RKE2 cautions about using a private CA as a cluster CA and the absence of certificate revocation lists, so the shared-root trust implications must be accepted and documented.

The selected path is to rebuild RKE2 with its custom CA staged before the first server starts. This will destroy the current cluster state; do not begin teardown until the backup, exact scope, and recovery steps are documented and explicitly approved. `playbooks/20-prepare-rke2-ca.yml` refuses to stage keys while existing RKE2 binaries or state remain. It requires the public files `inventory/pki/root-ca.pem` and `inventory/pki/rke2-intermediate-ca.pem`, plus `rke2_intermediate_ca_key` in the encrypted Vault file. The private key value must be an unencrypted PEM inside that encrypted Vault file so OpenSSL can use it non-interactively. Create/edit the Vault file locally; never paste keys into chat. The playbook verifies the generated certificate chains and removes its temporary key material after staging.

### Creating and Protecting the CA Keys

Do this once for a new CA hierarchy, **before the first RKE2 bootstrap**, not on each deployment or playbook rerun. Reuse the protected CA material for subsequent operations. Do not create a replacement hierarchy for an existing cluster without a separate migration plan.

For the selected hierarchy, issue the root with `CA:TRUE,pathlen:2`, the RKE2 intermediate with `CA:TRUE,pathlen:1`, and the workload intermediate with `CA:TRUE,pathlen:0`; each CA certificate needs critical `keyCertSign,cRLSign` key usage. The RKE2 path length allows the helper's component-specific CA beneath its intermediate. Generate and retain the root key offline, encrypted, and backed up; do not put it in `inventory/pki` or any Vault file. Keep the two intermediate private keys protected, and move them into encrypted custody before using or storing them on the control machine.

#### 1. Prepare Offline Storage and Generate

On a trusted Linux system, copy the helper while preserving its `scripts/` directory layout, have Bash/OpenSSL/GNU coreutils available, confirm the clock is correct, then disconnect networking. Mount encrypted storage and confirm it is actually mounted before using its path; the helper cannot detect whether the destination is encrypted. Use a private session without terminal recording or shell tracing (`set -x`). Do not generate the root key on a cluster node.

The helper `scripts/create_lab_ca.sh` creates the selected 20-year root / 15-year RKE2 intermediate / 10-year workload intermediate hierarchy. Run it on an offline system with OpenSSL, directing output to a new directory on encrypted storage outside this repository. OpenSSL prompts for passphrases; keep them offline and unique. The root and both intermediate private keys are encrypted at rest. The script creates no real keys unless you run it:

```bash
scripts/create_lab_ca.sh /absolute/path/on/encrypted/offline-storage/home-lab-ca
```

The parent directory must already exist and the final `home-lab-ca` directory must not exist. The helper uses RSA-4096 keys encrypted with AES-256-CBC. Expect prompts to create/confirm each key's passphrase, unlock it for its certificate request, and unlock the root key when signing each intermediate. Enter passphrases only at OpenSSL's prompts, never as command arguments, environment variables, or chat messages.

The resulting directory contains:

| File | Purpose and custody |
| --- | --- |
| `root-ca.key` | Encrypted root signing key; offline only, never on a node or control machine. |
| `root-ca.pem` | Public root certificate; distribute as the trust anchor after verifying its fingerprint. |
| `rke2-intermediate-ca.key` | Encrypted RKE2 signing key; import into Ansible Vault for component-CA generation. |
| `rke2-intermediate-ca.pem` | Public RKE2 intermediate certificate. |
| `workload-intermediate-ca.key` | Encrypted workload signing key; import into Vault for later cert-manager setup. |
| `workload-intermediate-ca.pem` | Public workload intermediate certificate. |
| `root-ca.srl` | Public serial-number state; retain with the offline CA records. |

The helper verifies both intermediate chains and removes its temporary requests/configuration. On failure it may leave partial output: investigate the error and do not use that output or overwrite a working CA.

#### 2. Verify and Back Up Offline

From the generated directory, inspect public certificates only:

```bash
openssl verify -CAfile root-ca.pem rke2-intermediate-ca.pem workload-intermediate-ca.pem
for cert in root-ca.pem rke2-intermediate-ca.pem workload-intermediate-ca.pem; do
  openssl x509 -in "$cert" -noout -subject -issuer -dates -fingerprint -sha256
  openssl x509 -in "$cert" -noout -ext basicConstraints,keyUsage
done
```

Expect both intermediates to report `OK`, the intended identities/lifetimes, critical CA constraints with root/RKE2/workload path lengths 2/1/0, and certificate/CRL signing usage. Record the SHA-256 fingerprints and expiry dates, and schedule renewal well before expiry. The RKE2 generator issues component CAs for 3700 days, so its signing intermediate needs a longer remaining lifetime; do not reuse it indefinitely.

Make an independent encrypted offline backup of the complete CA directory. Verify the backup's certificates/fingerprints and that its encrypted keys can be unlocked with `openssl pkey -in root-ca.key -check -noout` (repeat for both intermediate keys). These checks prompt for passphrases and do not print keys. Store recovery passphrases separately from the media. Loss of a key/passphrase or compromise of the root requires a recovery/rotation plan, not silent regeneration.

#### 3. Transfer Only the Required Material

Transfer the public root and intermediate certificates and the **encrypted intermediate keys only** to protected control-machine storage. Never transfer `root-ca.key`; retain it and its independent backups offline. Copy `root-ca.pem` and `rke2-intermediate-ca.pem` into the ignored `inventory/pki/` directory; keep the workload intermediate certificate available for the later cert-manager setup. Do not copy any private key there. To place the encrypted intermediate keys into the ignored Ansible Vault file without writing decrypted keys to disk or printing them, pipe each encrypted key through OpenSSL and `ansible-vault encrypt_string`:

On the control machine, from the project root, create the public-certificate directory with `install -d -m 0700 inventory/pki`, copy the two public certificates there, and compare the transferred certificates' SHA-256 fingerprints with the offline records. Then run the following in a fresh Bash subshell, replacing the source paths with the protected transferred **intermediate-only** directory. `noclobber` prevents replacing an existing Vault file; stop if it already exists and use `ansible-vault edit` for a whole-file-encrypted Vault instead. For an existing inline-encrypted Vault, follow a deliberate key-update procedure rather than appending duplicate variables.

```bash
(
set -e
set -o pipefail
set -o noclobber
umask 077
openssl pkey -in /absolute/path/to/home-lab-ca/rke2-intermediate-ca.key -outform PEM |
  .venv/bin/ansible-vault encrypt_string --ask-vault-pass --stdin-name rke2_intermediate_ca_key > inventory/pki-vault.yml
openssl pkey -in /absolute/path/to/home-lab-ca/workload-intermediate-ca.key -outform PEM |
  .venv/bin/ansible-vault encrypt_string --ask-vault-pass --stdin-name workload_intermediate_ca_key >> inventory/pki-vault.yml
)
```

OpenSSL prompts for each key's passphrase, and Ansible Vault prompts for the Vault password; use the **same Vault password** for both values. The Vault file is YAML with inline `!vault` encrypted values, not a whole-file Vault envelope. Each decrypted value is unencrypted PEM, as required by the consumers, but no decrypted private key is written to disk by these commands. The RKE2 preparation playbook uses only `rke2_intermediate_ca_key`. If either pipeline fails, stop and investigate; the output may be empty or incomplete and must not be used. Do not rerun by appending duplicate variables.

Keep the encrypted original keys and root key offline with independent backups. The workload intermediate is reserved for later cert-manager setup; do not put its key into Kubernetes until Secret encryption has been verified. Git-ignore is not encryption or backup, and the Vault password must not be stored in this repository. Do not use `cat`, `debug`, or `ansible-vault view` to display private keys for troubleshooting.

#### 4. Stage Before Bootstrap

Review the [RKE2 token and Vault workflow](docs/credentials.md#rke2-recovery-token) before bootstrap. On a fresh installation, run CA staging before starting RKE2. For the existing lab only, first complete the separately approved clean rebuild: verify a recoverable snapshot and token backup, document workloads/data and teardown scope, and obtain explicit approval. The rebuild is a one-time migration, not part of normal deployments or reruns.

After those prerequisites are met, run:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/20-prepare-rke2-ca.yml --ask-become-pass --ask-vault-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/10-configure-ca-trust.yml --ask-become-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/20-bootstrap-rke2.yml --ask-become-pass --ask-vault-pass
```

`playbooks/10-configure-ca-trust.yml` installs only the public root certificate in Ubuntu's host trust store and updates the certificate bundle when it changes. Verify its SHA-256 fingerprint against your CA records before applying it. Clients outside the cluster need the same public root installed through their operating system's trust-management procedure; never distribute a private key. RKE2's own API clients continue to validate their configured cluster CA chain.

The RKE2 configuration enables Kubernetes Secret encryption at rest for the fresh cluster and explicitly selects its bundled Traefik ingress controller. Verify encryption before adding application credentials. The old manual installation used `ingress-controller: none` and disabled ingress-nginx before installing a separate Traefik release; do not copy those settings into this setup or install a second ingress controller. On an existing cluster, applying bootstrap configuration can restart servers: schedule that separately rather than rerunning bootstrap just to make the ingress selection explicit.

The readiness check uses RKE2's bundled `kubectl` with the root-only local admin kubeconfig to authenticate and validate the local API's TLS certificate. An unauthenticated `/readyz` request can return `401 Unauthorized` even when the API is healthy. If a previous run stopped at that check, rerun the playbook with the same Vault token; it retains the existing installation and cluster state.

### Operator kubectl Access

On a node, use the bundled binary and protected local kubeconfig directly:

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml get nodes
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml get pods -A
```

From the control machine, use an authenticated SSH connection to a node and run the same command there. This does not require copying cluster-admin credentials to the control machine. The original notes' PATH/alias changes and copying the administrator kubeconfig into every user's home directory are not automated. Optional user or development-PC access needs a separate, least-privilege credential and lifecycle review; do not make the root kubeconfig world-readable or distribute it for convenience.

### RKE2 Cluster Token and Vault

Follow the [credential and Vault guide](docs/credentials.md). On an unequivocally fresh cluster, bootstrap generates and persists the token in the encrypted consolidated Vault before starting RKE2, without printing it. Any existing RKE2 state on any server prevents generation when its recovery token is missing.

Existing consolidated and legacy tokens are reused unchanged. Never regenerate a live cluster's token or signing keys. Keep independent encrypted backups and access to the Vault password: the matching token is required with etcd snapshots for recovery. The legacy `rke2_token_vault_file` override remains supported.

Supply Vault unlock credentials when bootstrapping; add `--ask-become-pass` only when the SSH account requires a sudo password:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/20-bootstrap-rke2.yml --ask-vault-pass
```

Syntax-check the playbook without starting the cluster:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/20-bootstrap-rke2.yml --syntax-check
```

Official references: [RKE2 high availability](https://docs.rke2.io/install/ha), [configuration options](https://docs.rke2.io/install/configuration), [certificate management and custom CA guidance](https://docs.rke2.io/security/certificates), and [installation quick start](https://docs.rke2.io/install/quickstart).

## Containerd AppArmor Compatibility

On the Ubuntu 26.04 development nodes, `kernel.apparmor_restrict_unprivileged_unconfined=1` stacks containerd's default profile as `cri-containerd.apparmor.d//&unconfined`. The pinned RKE2 containerd profile allowed signals only to the unstacked profile name. PostgreSQL then stalled during startup/authentication while the kernel logged denied `SIGURG`/`SIGTERM` between processes in the same container. This matches the containerd [issue #14485](https://github.com/containerd/containerd/issues/14485).

Before deploying workloads that need normal child-process signaling, apply the narrow local profile correction to every RKE2 server:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/20-configure-containerd-apparmor.yml --ask-become-pass
```

The playbook adapts the profile for the pinned containerd release and adds only the exact stacked same-container signal and ptrace peers. It validates the profile, reloads it without restarting RKE2, and installs a systemd pre-start check so future RKE2 starts load it first. AppArmor stays enforcing and Ubuntu's restriction stays enabled; do not disable the sysctl or run workloads unconfined. The workaround passed PostgreSQL recovery and authenticated TLS-query checks on this lab, and the playbook is idempotent. Recheck the upstream [containerd PR #14487](https://github.com/containerd/containerd/pull/14487) and remove the local override only after a supported runtime fix is present and validated.

## Helm and Bundled Multus

The shared RKE2 config selects `cni: [multus, canal]`: Multus must be first, with Canal retained as the primary network. Fresh bootstraps enable both from first startup. On an existing cluster, rerunning `playbooks/20-bootstrap-rke2.yml` applies configuration changes with serial restarts and waits for each node to be Ready before continuing. Use a maintenance window and the existing token Vault; this is not a teardown or CA replacement.

After bootstrap, install the pinned Helm 3 client and validate secondary links:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/20-install-helm.yml --ask-become-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/90-validate-multus.yml --ask-become-pass
```

`playbooks/20-install-helm.yml` installs Helm `v3.22.1` on the initial server only, from the official Linux-amd64 archive verified against its pinned SHA-256. It refuses to overwrite an unexpected installed version, verifies cluster release access using the existing root-only kubeconfig, and makes zero changes on rerun. Future chart deployment automation remains separate; no admin kubeconfig is copied to the control machine.

`playbooks/20-bootstrap-rke2.yml` also installs an `rke2-multus` HelmChartConfig that sets `cleanupConfigOnExit: false`. By default the bundled Multus deletes its CNI configuration when it stops, so after a node reboot kubelet can recreate pods with only Canal before Multus starts. Pods such as Stork then run without their LAN attachment. `playbooks/90-validate-multus.yml` fails if the setting is missing.

Use the Multus chart bundled with the pinned RKE2 release, not a separately installed upstream chart. For `v1.36.6+rke2r1`, the deployed chart is `rke2-multus-v4.3.118`, using `rancher/hardened-multus-cni:v4.3.1-build20261022`. Recheck the bundled chart when changing RKE2 versions.

`playbooks/90-validate-multus.yml` runs on the initial server and waits for both Multus and Canal DaemonSets. It creates `ubuntu-lab-multus-test`, refusing to use or delete an existing namespace with that name. Inside its own namespace it creates one network attachment and one node-pinned pod per server, using each server's explicit `lan_interface`. The official BusyBox `1.37.0` diagnostic image is pinned by digest in `inventory/group_vars/all/versions.yml`.

The attachments use macvlan bridge mode and empty IPAM (`ipam: {}`): **no LAN IPv4 addresses are allocated, and DHCP is not used**. Tests verify the primary `eth0` IPv4 address, secondary `net1`, matching Multus network-status annotation, no secondary IP allocation, and default routing only through `eth0`. The namespace and all owned test resources are removed on success or validation failure; deletion is verified. If an interrupted run leaves the namespace behind, inspect it and confirm ownership before removing it manually and rerunning.

These are link-only checks, not LAN IP-connectivity tests. They do not prove host-to-pod access to the future controller at `.8`, LAN client reachability, or Stork connectivity; those remain application-stage acceptance gates. Live checks passed on all three development nodes, including cleanup after an intentionally failed validation. Helm and the Multus-enabled bootstrap both passed zero-change reruns.

References: [RKE2 Multus guidance](https://docs.rke2.io/networking/multus_sriov), [macvlan and empty IPAM](https://www.cni.dev/plugins/current/main/macvlan/), and [Helm v3.22.1 release checksums](https://github.com/helm/helm/releases/tag/v3.22.1).

## MetalLB

After Helm and Multus validation, confirm the inventory's MetalLB range is reserved and unused on the LAN, then run:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/00-preflight.yml
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/30-install-metallb.yml --ask-become-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/90-validate-metallb.yml --ask-become-pass
```

The install uses chart/app `0.16.2` from its checksum-pinned official release archive. It configures Layer-2 mode only (no FRR/BGP deployment), one `lan` address pool from `metallb_start` through `metallb_end`, and advertisements restricted to each inventory node's own physical `lan_interface`. It does not advertise through the macvlan shim. It does not change Traefik's service type or expose management UIs.

The shared chart installer lints the chart with its deployment values, rejects unexpected installed versions or failed releases, waits for deployment, and skips Helm upgrades when version and user values already match. Values and verified archives are retained under root-only `/var/lib/ubuntu-lab/charts` on the initial server. There are no application credentials in these infrastructure values.

The validation refuses an existing `ubuntu-lab-metallb-test` namespace, creates an HTTP pod and a disposable LoadBalancer service, checks the allocated address is in the inventory pool, and requires the expected HTTP response from every node **and the control machine**. It deletes its namespace/resources afterward, including on validation failure. The control machine therefore needs direct LAN access to that pool. Live validation and a zero-change installer rerun passed in development.

## Longhorn V2 Provisioning

**Enrollment initializes the dedicated whole NVMe and can destroy its contents.** Approval applies only to the per-node `longhorn_nvme_id` and verified whole-device identity, with an optional exact capacity pin, never to the OS disk or an inferred device name. Obtain explicit operator approval before using the flag below. The operator approved these development disks; that approval is not blanket permission for future deployments.

After host preparation/reboot, RKE2/Multus, Helm, and MetalLB have passed their checks:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/00-host-preflight.yml
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/30-install-longhorn.yml --ask-become-pass \
  -e '{"longhorn_provision_approved":true}'
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/90-validate-longhorn.yml --ask-become-pass
```

Without explicit `longhorn_provision_approved=true`, the install stops before changing anything. Before first enrollment it rechecks the stable identifier, exact capacity, OS/mount/swap/holder relationships, controller sharing, IOMMU isolation, CPU/kernel, free hugepages, loaded modules, and absence of partitions and disk signatures. **It does not run `wipefs -a`, format physical disks, or silently clean unexpected data.** If it finds signatures or partitions, investigate and separately approve any targeted cleanup. Enrollment uses the PCI BDF discovered from the verified inventory disk, not a guessed BDF or `/dev/nvmeXnY`.

The chart/app pin is `1.13.0`, verified against the official chart-index checksum. Settings select V2, two replicas on distinct nodes for both the default StorageClass and new volumes (`default-replica-count`), 100% storage overprovisioning, two SPDK polling cores with a 12% CPU reservation, and a V2 default `longhorn` StorageClass. Kubernetes must expose at least 2 GiB of 2 MiB hugepages and enough CPU for that reservation. Host preparation reserves 4 GiB; the V2 engine uses its default 2 GiB allocation. V1 is disabled and automatic default-disk creation is restricted to labeled nodes; the installer refuses any such labels and enrolls only the approved block disks. Longhorn's management UI remains ClusterIP-only, without public ingress.

External Longhorn usage telemetry is disabled declaratively; this does not disable local Prometheus metrics. The current last-replica drain policy, 600-second failed-replica reuse wait, V2 `0x3` CPU mask and 12% V2 instance-manager reservation match Longhorn 1.13 defaults. Retain the conservative drain policy rather than allowing loss of the last healthy copy. Two replicas are an intentional lab choice instead of the default three. The original notes' 900-second wait, one-core mask and historical detach timeout are not automatically reapplied; see the [tuning review](PROJECT_PLAN.md#historical-longhorn-tuning-review).

The replica settings apply to new volumes only. The lab originally used three replicas; to bring an existing volume down to two, patch `spec.numberOfReplicas` on its `volumes.longhorn.io` object, confirm it stays healthy, then delete one surplus running replica. Longhorn keeps extra healthy replicas while `replica-auto-balance` is disabled.

Each node retains a root-owned mode-`0600` identity record at `/var/lib/ubuntu-lab/longhorn-approved-disk.json`, recording the verified stable ID, capacity, controller and subsequently the Longhorn disk UUID. Once the native NVMe driver takes over, the original Linux disk and by-id paths may disappear. This is expected: do not recreate paths, manually rebind the controller, or wipe it to make the initial preflight pass again. On reruns the installer checks the protected identity record, unchanged disk configuration/UUID and current IOMMU isolation instead of reinitializing storage. A missing/mismatched record, removed enrollment, or interrupted enrollment without a verified UUID requires investigation rather than automatic adoption. These records are safety guards, not storage backups.

Read status through Longhorn instead, on the initial server:

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  get nodes.longhorn.io -n longhorn-system
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  get pods -n longhorn-system
```

`playbooks/90-validate-longhorn.yml` refuses an existing `ubuntu-lab-longhorn-test` namespace. It creates a disposable 1 GiB PVC, writes and syncs data on node1, requires a healthy V2 volume with two running replicas on distinct approved nodes, then detaches normally and verifies the same data after mounting on node2. It deletes only its owned test namespace/PVC and waits for the disposable Longhorn volume to be reclaimed. This validation and a zero-change installer rerun passed in development; all three approved disks report the native NVMe driver, Ready and Schedulable. This does not establish crash recovery, node-drain behavior, disk-loss recovery, or off-cluster restore capability; those remain separate acceptance gates. Replication is not a backup.

References: [Longhorn 1.13 installation/V2 requirements](https://longhorn.io/docs/1.13.0/deploy/install/), [block disks and NVMe controller ownership](https://longhorn.io/docs/1.13.0/nodes-and-volumes/nodes/multidisk/), [official Longhorn chart index](https://charts.longhorn.io/index.yaml), and [official MetalLB chart index](https://raw.githubusercontent.com/metallb/metallb/gh-pages/index.yaml).

## Cert-manager and Workload TLS

After Helm, MetalLB and the shared CA hierarchy are ready, run:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/30-install-cert-manager.yml --ask-become-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/30-configure-workload-ca.yml --ask-become-pass --ask-vault-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/30-configure-workload-tls.yml --ask-become-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/90-validate-workload-tls.yml --ask-become-pass
```

The installer verifies the official cert-manager `v1.21.3` chart archive's pinned SHA-256, retains its CRDs, and configures two replicas each for the controller, webhook and cainjector. Its cluster-resource namespace is explicitly `cert-manager`.

The CA playbook requires the public certificates in `inventory/pki/` and the inline-encrypted `workload_intermediate_ca_key` in `inventory/pki-vault.yml`, prepared using the CA procedure above. It verifies RKE2 Secret encryption on every server, the public CA chain, critical signing constraints, at least 90 days of remaining CA validity, and the vaulted private key's match to the workload certificate. It imports only the **workload intermediate**, not the root or RKE2 intermediate, into `cert-manager/workload-ca-key-pair` and creates the `domain-ca-issuer` ClusterIssuer. The Secret contains the intermediate/root public chain and an unencrypted PEM signing key inside Kubernetes' encrypted-at-rest storage. The controller and privileged cluster/node administrators can access that key; this is online intermediate custody, not offline protection.

Signing material is decrypted in memory and sent through stdin with Ansible pipelining and secret-bearing task logging disabled. The playbook does not write a plaintext key or Secret manifest, and refuses to replace a different existing signing Secret or repoint an existing issuer implicitly. Do not dump Ansible variables, Kubernetes Secrets, or decrypted Vault values during troubleshooting. CA rotation requires a separate reviewed procedure; rerunning the installer is not a rotation mechanism.

The TLS configuration customizes **only RKE2's bundled Traefik**, using a persistent `HelmChartConfig` on the initial server. It refuses unrelated existing overrides or default TLS resources. The override targets bundled chart `40.1.022` with RKE2 `v1.36.6+rke2r1`; recheck chart schemas before upgrading. In this chart, the service type is `service.spec.type`, redirects use `ports.web.http.redirections.entryPoint`, and HTTPS uses `ports.websecure.http.tls.enabled`.

Traefik's Service becomes a MetalLB LoadBalancer using pool `lan`, exposing HTTP/HTTPS on ports 80/443 with permanent HTTP-to-HTTPS redirects. No new fixed address is guessed or reserved: the playbook reports the allocated address. The development allocation is currently `192.168.2.50`; query the live Service rather than treating that observation as a permanent pin:

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  get service rke2-traefik -n kube-system
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  get clusterissuer domain-ca-issuer
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  get certificate traefik-workload-tls -n kube-system
```

`kube-system/traefik-workload-tls` requests an RSA-2048, 90-day certificate for `*.{{ lab_dns_suffix }}`, with renewal scheduled 15 days before expiry and private-key rotation on reissuance. The same-namespace `default` TLSStore selects its Secret as the fallback certificate. A wildcard covers one hostname label, not the domain apex or deeper subdomains. The dashboard and its route are disabled; the administrative port is not exposed, and cross-namespace references remain disabled.

For applications such as Gitea, create each named Certificate and its Secret **in the same namespace as the Ingress**, then reference that Secret explicitly. Do not enable cross-namespace access or `skipTlsVerify` to hide namespace or trust errors. The shared root is a common trust anchor for both RKE2 and workloads: separate intermediates separate signing keys, not trust domains. Restrict signing-Secret access and Certificate/CertificateRequest creation through Kubernetes RBAC; this ClusterIssuer does not enforce a domain allowlist or provide multi-tenant issuance policy.

`playbooks/90-validate-workload-tls.yml` refuses an existing `ubuntu-lab-workload-tls-test` namespace. It requests a distinct named certificate and creates a disposable HTTP backend and Ingress there. It verifies both named and fallback certificates through the selected workload intermediate/root, hostname and server-auth purpose, then compares the actual TLS peer fingerprints with the requested public certificates from every node and the control machine. Thus a working fallback wildcard cannot mask a broken named Secret reference. It also checks the exact HTTPS response, in-pool address and HTTP redirect. Explicit SNI and `curl --resolve` avoid depending on future lab DNS, without disabling TLS verification or retrieving private leaf keys. Owned test resources are removed on success or validation failure; inspect ownership before manually cleaning an interrupted run.

Live validation passed from all three development nodes and the control machine, including the permanent `301` redirect. Cleanup also passed after failed checks during development; the final unchanged validation passed end-to-end. The cert-manager installer, CA importer and Traefik configuration each make zero changes on rerun. Initial issuance is verified; a timed renewal or CA-rotation/reissuance exercise has not been performed.

These settings do **not** create application DNS records or install external client trust. Configure DNS separately and distribute only the verified public root through each client's trust-management procedure. Monitor Certificate readiness, renewal timestamps and CA expiry in ongoing operations; the CA playbook's expiry check is a one-time gate, not continuous monitoring. cert-manager's CA issuer does not automatically rotate its CA or bound new leaf lifetimes to CA expiry. Replacing the signing Secret does not automatically reissue existing leaves: plan trust overlap, explicit leaf reissuance and validation during rotation. CRL/OCSP generation, publication and effective revocation are not automated here. Protect CA/Vault recovery material and off-cluster backups using the earlier custody procedure; the development-only backup waiver does not remove those final-deployment requirements.

References: [cert-manager CA issuer and operational caveats](https://cert-manager.io/docs/configuration/ca/), [Certificate renewal and private-key rotation](https://cert-manager.io/docs/usage/certificate/), [RKE2 packaged chart customization](https://docs.rke2.io/add-ons/helm), and [Traefik default TLS certificates](https://doc.traefik.io/traefik/https/tls/).

## Domain-In-A-Box Controllers

The lab runs Domain-In-A-Box v0.5.1 as two domain controllers using its [multi-controller Kubernetes setup](https://github.com/GMouzourou/Domain-In-A-Box/blob/v0.5.1/docs/multi-controller.md): a primary at `dib_primary_ip` on `dib_primary_node`, and a secondary at `dib_secondary_ip` on `dib_secondary_node`. Both serve DNS, Kerberos and LDAP and replicate the directory. The primary is the only SYSVOL writer and runs the Stork monitoring server at `dib_stork_ip`. Kea DHCP runs on both in hot-standby. Shared choices (realm, forwarders, storage size, release names) are in [vars/domain-in-a-box.yml](vars/domain-in-a-box.yml); the realm is `lab_dns_suffix` in upper case.

After cert-manager, the workload issuer and PostgreSQL are ready, and with router DHCP disabled, run:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/40-prepare-domain-in-a-box.yml --ask-become-pass --ask-vault-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/40-install-domain-in-a-box.yml --ask-become-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/90-validate-domain-in-a-box.yml --ask-become-pass
```

`playbooks/40-prepare-domain-in-a-box.yml`:

- requires RKE2 Secret encryption on every server and the same LAN interface name on every node, because the Stork pod can start on any node;
- creates the lab-owned `dib` namespace, and refuses to adopt one it did not create;
- reuses the original `dib-credentials`, or on a safe initial install combines the supplied domain administrator password, a generated LDAP password and PostgreSQL's original Stork database password. It never replaces existing credentials, and refuses to create new ones when directory volumes already exist;
- generates the SYSVOL synchronization key pairs in a temporary directory and stores them only in the `dib-sysvol-writer` and `dib-sysvol-reader` Secrets. Every run verifies that the two Secrets match each other and the writer address;
- requests controller certificates (with the client-auth usage required for Kea HA peer TLS) and the Stork server certificate from `domain-ca-issuer`;
- defines the `dib-stork-macvlan` attachment with the fixed Stork address;
- creates the `stork` PostgreSQL role and database if they are missing, without changing an existing password.

`playbooks/40-install-domain-in-a-box.yml` downloads the checksum-pinned v0.5.1 release chart, installs the primary, waits for its rollout, then installs the secondary, which joins it. It refuses to start a controller over a retained `data-<release>-0` volume that has no Helm release: reusing that volume could roll back the directory or repeat a failed join. v0.5.1 uses the `Recreate` strategy for the Stork Deployment, so a replacement pod never holds the Stork address at the same time as the old one.

`playbooks/90-validate-domain-in-a-box.yml` checks:

- both rollouts, and each controller running on its pinned node;
- `samba-tool drs showrepl` and `ntacl sysvolcheck` on both controllers;
- a writable SYSVOL on the primary and a read-only one on the secondary;
- DHCP HA state, and the Stork `Recreate` strategy and LAN attachment;
- DNS, Kerberos, LDAP, LDAPS and SMB on both controller addresses from every node through its host shim;
- trusted HTTPS to Stork's LAN address from the nodes that are not running it.

Day-to-day operation, SYSVOL editing rules, DHCP takeover and controller recovery follow Domain-In-A-Box's [operator procedures](https://github.com/GMouzourou/Domain-In-A-Box/blob/v0.5.1/docs/operator-procedures.md). In summary:

- Edit Group Policy only while the primary is running. The secondary's SYSVOL is read-only.
- If the primary is down, the secondary keeps serving DNS, Kerberos and LDAP. Existing DHCP leases keep working until they expire, but renewals and new clients get no answer. If that lasts longer than clients can tolerate, confirm the primary's host is **powered off**, then run `dib-network-core-ctl dhcp-ha takeover --confirm-primary-off` on the secondary.
- Before powering the primary back on, run `dhcp-ha resume --confirm-primary-dhcp-stopped` on the secondary. This causes a short, deliberate DHCP outage, but means the two controllers never hand out addresses at the same time.
- DHCP clients receive only the serving controller as their DNS server ([Domain-In-A-Box #45](https://github.com/GMouzourou/Domain-In-A-Box/issues/45)). Statically configured clients should list both controller addresses.
- Published v0.5.1 blocks a second takeover on Kea's cumulative counter ([Domain-In-A-Box #51](https://github.com/GMouzourou/Domain-In-A-Box/issues/51)). The active v0.6.0 development build removes that misleading gate; do not restart the standby merely to clear it or use the deprecated acceptance flag. Actual primary fencing and secondary scope withdrawal before primary recovery remain mandatory.
- Published v0.5.1 does not register DHCP client names ([Domain-In-A-Box #50](https://github.com/GMouzourou/Domain-In-A-Box/issues/50)). The active development build uses an asynchronous NCR receiver with authenticated updates and TXT ownership; real-LAN A/PTR registration now passes. Manual records are not adopted.

To destroy the domain and start again, run the following. Replace the realm with your own; the playbook refuses to run without it.

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/99-teardown-domain-in-a-box.yml --ask-become-pass \
  -e dib_teardown_confirm=DOMAIN.HOME.ARPA
```

Teardown uninstalls both releases, deletes the namespace with its volumes, keys, credentials and certificates, and empties the Stork database. Clients joined to the old domain must be rejoined. Explicit Vault credentials are kept; machine-only values that existed only in deleted Secrets are not retained. This is destructive domain replacement, not recovery.

## Monitoring, Application DNS and Valkey

Supply the five human-login passwords through the [credential and Vault guide](docs/credentials.md). Machine-only database, Valkey, LDAP and metrics credentials are generated only when safely absent and persisted in their original Secrets. Keep explicit existing Vault values unchanged. Follow the [deployment order](docs/deployment.md): PostgreSQL and Valkey precede Gitea, and Gitea must precede monitoring so its original scrape token is available.

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/30-install-postgresql.yml --ask-become-pass --ask-vault-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/30-install-valkey.yml --ask-become-pass --ask-vault-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/50-install-gitea.yml --ask-become-pass --ask-vault-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/50-install-monitoring.yml --ask-become-pass --ask-vault-pass
```

The installers verify the official chart checksums, require Kubernetes Secret encryption, and refuse unrelated namespaces, changed credentials, or retained claims without their Helm release. Recover or rotate credentials through a separately reviewed procedure; rerunning an installer is not credential rotation.

The monitoring release uses kube-prometheus-stack chart `93.2.2`. Prometheus is configured for 14-day/7 GB retention on a 10 GiB Longhorn claim; WAL and other overhead also consume space. Grafana uses a retained 2 GiB claim, a same-namespace CA-issued certificate, and the Vault-backed `admin` login. Anonymous access and self-registration are disabled. It scrapes node, workload, Longhorn, cert-manager, PostgreSQL, Valkey, Gitea and both controllers' BIND/Kea exporter metrics. Certificate rules alert when a certificate is not Ready for five minutes or has less than 14 days left for 15 minutes. These metrics do not prove that leaf certificates have reloaded or that every supervised DIB service is healthy.

PostgreSQL metrics use a dedicated `ubuntu_lab_metrics` login with `pg_monitor`, not an application or database administrator account; the exporter verifies database TLS and its ingress/egress is restricted. Valkey has a separate metrics ACL for inspection commands, without application writes, and its exporter verifies the localhost TLS endpoint. Gitea metrics require a bearer token held in separate Kubernetes Secrets for Gitea and Prometheus. The in-cluster scrape endpoints use HTTP: Gitea's token authenticates the scrape but does not encrypt that internal hop. PostgreSQL/Valkey exporter ports are restricted to the selected Prometheus pods; application/backend TLS and external Grafana HTTPS remain verified. Treat metrics, query/client information and scrape credentials as sensitive; these are not public endpoints.

### Grafana Overview and Service Dashboards

Sign in to Grafana and open the [Ubuntu-Lab overview](https://grafana.domain.home.arpa/d/ubuntu-lab-overview/ubuntu-lab-overview) in the development lab, or use your configured Grafana hostname. Its dashboard selector links to Longhorn, PostgreSQL, Valkey, Gitea, BIND and Kea. The dashboards are authored and versioned in this repository against the actual exporter metrics, rather than blindly importing the original third-party dashboard revisions. Owned ConfigMaps in `monitoring` are loaded by Grafana's namespace-scoped sidecar.

The overview distinguishes Kubernetes readiness, database connectivity, successful scrapes and storage robustness. Missing data stays **No data**, not zero or healthy. Both domain controllers remain separately visible in DNS/DHCP panels, but these metrics are not AD replication, SYSVOL integrity or DHCP ownership checks. In development, all seven dashboards survived a Grafana pod replacement and all 45 panel queries returned data without execution errors; unauthenticated dashboard access was rejected.

RKE2 etcd, controller-manager and scheduler metrics listen on loopback and their scrape jobs and related rules are disabled. Alertmanager has no external receiver, so alerts do not notify an operator outside the cluster. Prometheus access to Longhorn TCP 9500 is restricted to the monitoring pods, but that port also exposes the Longhorn management API. Configure appropriate external alert delivery and address these monitoring gaps before relying on unattended recovery.

In the development lab, the manually maintained `grafana.domain.home.arpa` A record points to Traefik's current `192.168.2.50` address on both controllers. The MetalLB allocation is not pinned: recheck the Traefik Service and update this record if it changes. External clients need the public lab root CA and suitable DNS configuration. The development ExternalDNS bridge is deployed separately in `application-dns`, using verified LDAPS listing, GSS-TSIG updates and TXT ownership without unsigned zone transfers. `git`, `grafana` and `rancher` remain protected manual records; their Ingresses are skipped with warnings rather than aborting unrelated reconciliation.

### ExternalDNS Preparation and Installation

Review [vars/external-dns.yml](vars/external-dns.yml) before enabling the bridge.
It watches Traefik Ingresses, restricts targets exactly to the inventory's MetalLB
range, and uses a dedicated ordinary account and stable ownership ID. Do not reuse
its password or assume that Ingress namespace boundaries provide DNS tenant isolation.
The credential has broader ordinary AD permissions than the bridge's name/type policy;
review the [DIB authority limitations](https://github.com/GMouzourou/Domain-In-A-Box/blob/main/docs/external-dns.md#authority-and-prerequisites).

The dedicated password is generated on safe initial preparation and then reused
from its original Secret. A consolidated `external_dns` Vault section or the
legacy Vault can supply an explicit matching override; neither is required just
to generate this machine-only password. Never put it in inventory, Helm values,
command arguments or chat:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/40-prepare-external-dns.yml --ask-vault-pass
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/40-install-external-dns.yml \
  -e @/private/path/verified-external-dns-values.yml
```

The non-secret values override must supply a verified `external_dns_chart_url`,
`external_dns_chart_sha256`, and matching `external_dns_image_tag`. For the active
development deployment use its retained local artifact and image, not a nonexistent
published v0.6.0 asset. Preparation verifies encryption on every server, refuses
unrelated namespace/Secret adoption or password rotation, provisions the identity
inside the primary, and always removes staged credentials. Provisioning may report
a change when reconciling ACLs; the successful installation rerun is zero-change.
Failed Helm releases with changed values require explicit operator reconciliation,
not weakening the shared installer guards.

Use `external-dns.kubernetes.io/` annotations with ExternalDNS v0.24.0; legacy
annotation support is disabled. New eligible flat names receive paired A/AAAA and
ownership TXT records. Do not migrate protected/manual records implicitly. Arrange
explicit password rotation before AD password expiry and a rollout after trust rotation.

Valkey uses official chart `0.12.1` and a digest-pinned `9.1.3` image. It is an internal, single-instance service with TLS, a retained 2 GiB Longhorn claim and AOF persistence (`appendfsync everysec`). Network policy permits appropriately labeled Gitea pods on the application port and selected Prometheus pods on the metrics port. The separate Gitea ACL excludes dangerous commands but can access all keys and channels; Gitea authentication and Git operations have passed with it. Health checks have their own restricted credential. The combined `valkey-users` Secret adds the metrics identity while retaining the original health/Gitea passwords, which the installer verifies against `valkey-auth` and the Vault. A crash may lose recent writes, and replicated storage is neither Valkey HA nor an off-cluster backup.

### Backend Certificate Renewal

Certificate issuance is not certificate reload. PostgreSQL and Valkey now reload renewed leaf certificates automatically under the existing workload issuer:

- **PostgreSQL:** chart `2.2.0` has no native reload hook. The [scoped post-renderer](templates/postgresql-post-renderer.sh.j2) disables the former init-container copy, projects the Secret with key mode `0640`, and adds a [reload sidecar](templates/postgresql-tls-reload.sh.j2) using the main container's image. Every 60 seconds it checks the atomic Secret generation, certificate trust/hostname/server purpose and matching key, signals PostgreSQL, then verifies the exact trusted serving leaf before acknowledging success. It retries failures without restarting the database. The non-root sidecar shares PostgreSQL's Unix identity and process namespace; treat its image and Helm-owned script ConfigMap as trusted database code, not a separate privilege boundary.
- **Valkey:** the pinned `9.1.3` image uses native `tls-auto-reload-interval 60` with directly mounted TLS files. No extra reloader is installed.

Apply changes through `playbooks/30-install-postgresql.yml` and `playbooks/30-install-valkey.yml` above. The first upgrade from the previous configuration replaces each single backend pod and may briefly interrupt Gitea/Stork; retained claims and existing credentials are preserved. Future PostgreSQL upgrades must retain the scoped post-renderer through the installer and revalidate chart compatibility.

Exact-chart disposable tests confirmed automatic reload, rejection of malformed keys while retaining the last valid serving leaf, recovery after valid material was restored, retained data and zero restarts. In the development cluster, explicitly renewing only `postgres/postgresql-tls` and `valkey/valkey-tls` produced the exact new trusted serving leaves within the 240-second validation window after renewed Secrets were observed, without further pod/container restarts. This is measured acceptance, not a guaranteed latency SLA: Secret projection adds delay to the 60-second polling interval. Persistence probes, application database identities and claims survived the initial rollout; Gitea's database/cache health, backend metrics and domain validation passed. Both installers reran with zero changes.

Inspect reload failures without dumping Secrets:

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  logs -n postgres postgres-0 -c tls-reloader --since=15m
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  logs -n valkey deployment/valkey -c valkey --since=15m
```

PostgreSQL logs explicit validation/reload errors; Valkey reports `Background TLS reload failed`. Retaining the previous leaf protects only the running process: a pod replacement with invalid mounted material can fail to start. Correct invalid material before the serving leaf expires, rather than relying on retention. Never inject malformed keys into live Secrets as a test.

Disposable tests also proved Traefik's native Secret watching, but live ingress-leaf renewal still needs separate acceptance. DIB/Kea/Stork remain startup-loaded and need a reviewed sequential maintenance procedure, not a blanket Secret-triggered restarter. Scheduled renewal, root/intermediate rotation, trust-bundle reload and revocation remain unproven. Gitea's init-built CA bundle still requires a restart when its CA trust changes. See the [recorded results and remaining steps](PROJECT_PLAN.md#8-externaldns-and-certificate-reload-investigation-2026-11-15).

## Gitea

After PostgreSQL, Valkey, DIB and the workload issuer are ready, supply `gitea_admin_password` through the encrypted application Vault. Database, LDAP and metrics credentials are generated only on safe initial installation; the installer reuses the original Valkey and domain administrator Secrets. Explicit Vault values must match existing credentials. Never replace working credentials implicitly. Then run:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/50-install-gitea.yml --ask-become-pass --ask-vault-pass
```

Rerun `playbooks/50-install-monitoring.yml` after all applications are installed to reconcile their exporters, ServiceMonitors and dashboards; verify Gitea's authenticated metrics target is up before relying on its panels. Repository/label issue metrics are not enabled by this setup, avoiding their additional disclosure and cardinality.

The installer pins chart `12.7.0` and rootless Gitea `1.27.0`, requests a same-namespace ingress certificate, creates a restricted PostgreSQL database and dedicated directory search identity, and connects to PostgreSQL, Valkey and LDAP with CA verification. It omits the chart's `skipTlsVerify` key entirely: even `false` would emit the insecure flag. It refuses to adopt unrelated resources, overwrite credentials, replace retained claims, or overwrite conflicting DNS records.

All domain users may sign in; members of Domain Admins, including nested members, are Gitea administrators. Gitea uses only the primary controller for LDAP, with a pod-local host alias: domain login is unavailable when that controller cannot be reached. The local `gitea-recovery` administrator remains available. Its Vault password is the **initial** password; a later manual password change is not synchronized back to Vault, and rerunning the installer does not reset it. In testing, ordinary domain, Domain Admin and local recovery logins worked; the local account also worked with only Gitea's LDAP path blocked. This was not a controller outage.

HTTPS is at `git.<domain>` and SSH Git at `git-ssh.<domain>` on port 22. The installer creates A and ownership TXT records with TTL 60 on both controllers using the current Traefik and Gitea SSH addresses. It refuses partial, unowned or changed records rather than silently updating them: if MetalLB reallocates an address, reconcile the exact owned records deliberately. Configure clients to use the domain DNS servers, trust the verified public lab root, and verify Gitea's SSH host-key fingerprint through a trusted channel before cloning. HTTPS and host-key-verified SSH clone/push and repository persistence across a pod replacement passed.

The retained 10 GiB Gitea volume contains `app.ini`, credentials and generated keys; its configuration directory and file are restricted to `0700` and `0600`. Back up that volume and its PostgreSQL database together, alongside the encrypted Vault and relevant CA material, and test restoration in isolation. The current two Longhorn replicas are not an off-cluster backup. A changed CA bundle needs a pod restart.

## Rancher

After both domain controllers and the workload issuer are ready, supply `rancher_admin_password` in the encrypted application Vault. The LDAP password is generated only on safe initial installation, or supplied as an explicit override; the domain administrator credential is read from its original Secret. Rancher passwords must contain at least 20 ASCII letters, digits, underscores or hyphens and be distinct. Existing credentials are reused unchanged. Then run:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml playbooks/50-install-rancher.yml --ask-become-pass --ask-vault-pass
```

The installer pins Rancher chart and image `2.15.3`, runs three replicas on separate nodes, requests the ingress certificate in `cattle-system`, and uses the private CA with strict agent TLS. Bootstrap and directory credentials are Kubernetes Secret references, not Helm values. A dedicated unprivileged directory account uses verified LDAPS to both controllers. Initial AD configuration uses temporary local and directory identities, then removes them without linking AD to the local recovery administrator.

All domain users may sign in with the `user-base` default role; members of Domain Admins receive Rancher's **global administrator** role. Nested-group lookup is enabled but nested membership has not been tested. Global administrator access grants broad control over Rancher and the local cluster, so protect Domain Admins membership. The separate local `admin` account is the recovery administrator. Its bootstrap password is kept in the Vault and the initial Kubernetes Secret; the installer also uses the Vault password to verify its login. Password rotation, chart upgrades and failed-release recovery require a reviewed procedure ([issue #8](https://github.com/GMouzourou/Ubuntu-Lab/issues/8)): the installer refuses to overwrite existing credentials, change chart values or recover a failed release implicitly.

The owned `rancher.<domain>` A/TXT records point to the current Traefik address on both controllers. As with Gitea, changed or conflicting records are rejected rather than silently replaced. Configure client DNS and trust the public lab root CA before accessing the UI.

In the development lab, ordinary AD, Domain Admin and local recovery logins worked; a wrong password was rejected, and an authorization review denied an ordinary user permission to create global role bindings. A fresh AD user logged in through the secondary while a temporary policy blocked **only Rancher pods** from the primary. Local recovery also worked while both Rancher LDAP paths were blocked. These are connection-isolation tests, not real controller outages; failover after a successful connection followed by a bind failure was not established. All three Rancher pods and local/AD logins recovered after one pod was replaced, and the installer reran with zero changes. Rancher state resides in the Kubernetes datastore: protect and test the etcd snapshot, matching token and related CA/Vault recovery material off-cluster.

## Etcd Backups and Recovery Prerequisites

Before any destructive cluster maintenance, and again after a successful initial deployment, create a snapshot on an etcd server:

```bash
sudo /usr/local/bin/rke2 etcd-snapshot save --name before-maintenance
sudo /usr/local/bin/rke2 etcd-snapshot ls
```

Record the exact generated snapshot name/path, RKE2 version, timestamp, and checksum (`sudo sha256sum /var/lib/rancher/rke2/server/db/snapshots/ACTUAL_SNAPSHOT_NAME`). The default installation stores snapshots under that directory; use the actual configured location if changed. Confirm RKE2 reports the snapshot ready through its `ETCDSnapshotFile` resource. Neither a readiness flag nor a checksum proves that a restore will succeed.

Copy the snapshot and matching **live server token** off-cluster before teardown. For example, from the project root on the control machine, replace the paths/node name below and first confirm the destination's backing encrypted filesystem is mounted and unlocked:

```bash
backup_dir=/absolute/path/on/mounted-encrypted-storage/rke2-backup
install -d -m 0700 "$backup_dir"
.venv/bin/ansible -i inventory/lab.yml node1 --become --ask-become-pass \
  -m ansible.builtin.fetch \
  -a "src=/var/lib/rancher/rke2/server/db/snapshots/ACTUAL_SNAPSHOT_NAME dest=$backup_dir/ACTUAL_SNAPSHOT_NAME flat=true validate_checksum=true"
.venv/bin/ansible -i inventory/lab.yml node1 --become --ask-become-pass \
  -m ansible.builtin.fetch \
  -a "src=/var/lib/rancher/rke2/server/token dest=$backup_dir/server-token flat=true validate_checksum=true"
chmod 0600 "$backup_dir/ACTUAL_SNAPSHOT_NAME" "$backup_dir/server-token"
sha256sum "$backup_dir/ACTUAL_SNAPSHOT_NAME"
```

Use a private destination without spaces for these Ansible argument examples. Compare the copied snapshot checksum with the server's recorded value. Treat both files as secrets: snapshots contain cluster state and encrypted bootstrap material; possession of the snapshot plus its token exposes CA keys and encrypted resources. Keep them on protected encrypted storage with independent retention/access controls, not in Git or an ordinary download folder. Back up the configuration/inventory, encrypted Vault files, pinned versions, and separate CA custody records as well; protect Vault passwords independently. Do not print the token. Never assume a snapshot contains persistent-volume data: back up application data separately.

Validate restoration on isolated disposable hosts, using the matching RKE2 version and token, following the [official RKE2 restore procedure](https://docs.rke2.io/datastore/backup_restore). Do not run `--cluster-reset` against the live cluster as a backup test. A snapshot of the old cluster restores its old CA identity; it is rollback material, not a way to initialize a new custom-CA cluster. Define scheduled off-cluster retention and repeat restore tests before relying on backups ([issue #7](https://github.com/GMouzourou/Ubuntu-Lab/issues/7)). Node-local snapshots alone do not survive node loss or a normal RKE2 uninstall.

## Status

The development cluster is running and validated. Detailed results and remaining work are in [PROJECT_PLAN.md](PROJECT_PLAN.md).

- **Cluster:** three RKE2 `v1.36.6+rke2r1` control-plane/etcd nodes with the development custom CA, Secret encryption, and the HAProxy/Keepalived API VIP at `.7`. Bootstrap, CA and trust playbooks rerun with zero changes.
- **Platform:** Multus (configuration kept across reboots), MetalLB, Longhorn V2 with two replicas on the dedicated NVMes, cert-manager with the workload issuer, Traefik with trusted TLS, and PostgreSQL (with the containerd AppArmor workaround) are deployed and validated.
- **Domain-In-A-Box v0.5.1:** primary at `.8` on node1, secondary at `.9` on node2, and Stork at `.10`, with Kea DHCP HA in hot-standby. After the workstation released `.9`, the secondary was migrated back on 2026-11-15 without rebuilding the domain or deleting its claims. Both volumes were backed up offline; persisted network settings, TLS certificates, host routes and AD DNS records were updated. Validation checks the actual controller addresses and their DNS records as well as replication, SYSVOL and DHCP HA. See [PROJECT_PLAN.md](PROJECT_PLAN.md#3-multi-controller-domain-in-a-box) for migration details. Prepare/install rerun with zero changes. Earlier DHCP leases, manual takeover and resume, controller pod restarts and node reboots were tested with the secondary at `.11`; each recovered within about five minutes.
- **Applications:** monitoring, internal Valkey, Gitea and Rancher are deployed and validated. Their existing manual DNS records remain protected; the development ExternalDNS bridge now reconciles eligible new Ingresses.
- **Client evidence:** the disposable real-LAN Ubuntu client learns both DNS servers, registers A/PTR, joins over verified LDAPS, passes machine trust, SSSD/NSS/PAM, Kerberos renewal and SYSVOL checks. Secure OpenLDAP GSSAPI over LDAPS requires `LDAPSASL_CBINDING=tls-endpoint`, `LDAPSASL_NOCANON=on`, trusted CA verification and `minssf=0,maxssf=0`. Samba strong authentication is unchanged. Windows/GPO and physical failure acceptance remain separate gates.
- **Release boundary:** these DDNS, DNS-list and takeover-gate fixes are in the unreleased v0.6.0 development deployment, not published v0.5.1. Keep the development overrides until a verified release migration is approved.
- **Outstanding:** Windows and remaining client acceptance, alert delivery, application credential rotation and upgrade procedures, power-loss and storage-failure tests, protected off-cluster backups with an isolated restore test, and external client trust.

The operator waived protected off-cluster backups and allowed online CA custody for this disposable development cluster only; the final deployment procedure above still requires both. Preserve the credentials in ignored, encrypted `inventory/application-vault.yml`.
