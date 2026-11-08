# Prerequisites

Complete this checklist before provisioning. The public example is a layout,
not an address reservation or hardware discovery result.

## Hardware and host checklist

- Three fresh minimal Ubuntu Server 26.04 LTS installations.
- Unique short hostnames of at most 15 characters, matching inventory host names.
- Intel x86_64 CPUs with SSE4.2. Host preparation uses `intel_iommu`; this is
  not an AMD or ARM deployment procedure.
- Firmware IOMMU enabled and a dedicated NVMe controller isolated from the OS
  and other devices in its IOMMU group.
- One disposable whole NVMe per host, separate from the OS disk. Back up any
  contents before enrollment; a partition or unused OS-disk region is unsuitable.
- Enough RAM for 2048 2 MiB hugepages (4 GiB) per host **plus** normal host and
  workload memory. Longhorn V2 also needs CPU for SPDK polling; the current
  defaults use two polling cores and a 12% instance-manager reservation.
- Working persistent static IPv4, default gateway, internet access and SSH keys.
- A sudo-capable account. Passwordless sudo is optional, not a prerequisite.

Read-only [inventory and host checks](inventory.md#validation) report CPU, memory,
kernel, NIC and disk/controller relationships. They fail closed on ambiguity.
Do not clean a disk or detach another device to make discovery pass.

## Network checklist

Reserve non-overlapping addresses on one LAN subnet:

| Allocation | Needed |
| --- | --- |
| Physical node addresses | One per node |
| Host macvlan shims | One additional address per node |
| API VIP | One shared address |
| Domain controllers | Two fixed addresses on different nodes |
| Stork | One fixed address, separate from the controllers |
| MetalLB | An inclusive range for LoadBalancer services |
| Kea | An inclusive DHCP range outside all static allocations and MetalLB |

Check router reservations, DHCP leases, static devices and address records.
A failed ping does not prove availability. The control machine needs direct LAN
access to the MetalLB pool for validation; Wi-Fi/switch/macvlan restrictions can
prevent secondary-MAC connectivity and need investigation.

Choose the DNS suffix/realm deliberately. Keep bootstrap DNS and host time working
independently of DIB, including after a complete cluster shutdown. Ansible uses
static node addresses and does not require bootstrap hostname records.

**Kea must be the only active DHCP server on the target LAN.** Keep the existing
service available while preparing the cluster, stop it before enabling Kea, and
stop Kea before restoring another DHCP server on rollback. Never overlap servers.

Controller address changes are not ordinary inventory edits: persisted Samba,
BIND, Chrony and Kea state needs a coordinated backed-up migration. See
[domain boundaries](components/domain.md).

## Control machine and custody checklist

- Python 3.13 or newer, a virtual environment and [pinned Ansible](../requirements.txt).
  The developer/CI gate uses Python 3.14; see [development](development.md).
- SSH access to each node and a local method for sudo/Vault prompts.
- Bash, OpenSSL and GNU coreutils for the offline [CA helper](pki.md).
- An offline trusted system and verified mounted encrypted storage for the root key.
- Protected encrypted custody for intermediate keys, human credentials and the RKE2 token.
- An independent encrypted off-cluster destination, retention/access plan and an
  isolated restore exercise before destructive maintenance or relying on recovery.

Git-ignore is not encryption or backup. [Backup and recovery](backup-and-recovery.md)
describes what must survive loss of the cluster.
