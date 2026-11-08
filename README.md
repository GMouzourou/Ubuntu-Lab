# Ubuntu-Lab

**Turn three Ubuntu servers into a reproducible Kubernetes home lab with
directory services, trusted TLS, fast replicated storage and self-hosted tools.**

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[Development checks](.github/workflows/check.yml) | [Operator manual](docs/README.md) | [Roadmap](ROADMAP.md)

Ubuntu-Lab is an opinionated, Ansible-managed blueprint for your own three-node
hardware. It brings infrastructure and applications together without hiding
the difficult parts: address ownership, disk identity, credential custody and
what really happens when a service fails.

## Why Ubuntu-Lab?

- **Learn on real infrastructure.** Explore a three-server RKE2 control plane,
  replicated NVMe storage, secondary LAN interfaces and directory integration.
- **Keep a repeatable configuration.** Stage-prefixed playbooks, central version
  pins and shared safeguards make changes reviewable rather than a collection
  of commands to remember.
- **Bring services together.** Host Git, cluster management and monitoring with
  Active Directory authentication and certificates rooted in your own CA.
- **Make failures understandable.** Separate replicated directory services from
  manual DHCP takeover and single-instance application dependencies.
- **Supply less, preserve more.** Provide five initial human-login passwords;
  safe initial installs generate machine credentials and reruns reuse originals.

This is a learning and self-hosting platform, not a claim of production readiness
or unattended disaster recovery.

## What is included?

| Layer | Features |
| --- | --- |
| Cluster | Three RKE2 control-plane/etcd servers; HAProxy and Keepalived API VIP |
| Host networking | Explicit static addresses, guarded macvlan shims and RKE2-bundled Multus with Canal |
| Storage | Longhorn V2 on dedicated whole NVMe devices; two replicas on distinct nodes; V1 disabled |
| Ingress | MetalLB Layer-2 services and RKE2-bundled Traefik with verified HTTPS |
| Trust | Offline-root CA design, separate RKE2/workload intermediates, cert-manager and Secret encryption |
| Identity and LAN | Two [Domain-In-A-Box](https://github.com/GMouzourou/Domain-In-A-Box) controllers: AD, DNS, Kerberos, LDAP, SYSVOL and Kea hot-standby DHCP |
| Applications | Gitea and Rancher with AD integration and independent local recovery logins |
| Dependencies | Internal PostgreSQL and Valkey with verified TLS and automatic backend leaf reload |
| Observability | Prometheus/Grafana; overview plus Longhorn, PostgreSQL, Valkey, Gitea, BIND and Kea dashboards |
| Optional DNS automation | ExternalDNS bridge developed in DIB, with authenticated updates and TXT ownership; release-gated |

The defaults and tested artifact checksums live in
[versions.yml](inventory/group_vars/all/versions.yml). Bundled networking and
ingress charts are managed through RKE2, not duplicate upstream installations.
Use the [DIB pin updater](docs/development.md#updating-the-domain-in-a-box-release-pins)
to select and verify a different published DIB/bridge release without deploying it.

## Where it fits

- A home lab for learning Kubernetes, storage, private PKI and service operations.
- A self-hosted Git foundation for development and automation experiments.
- A directory/DNS/DHCP test bed for evaluating a home or small-office design.
- A hardware acceptance environment for DIB upgrades and controlled failover.

Windows/GPO acceptance and protected off-cluster restoration remain outstanding.
Evaluate those boundaries before making everyday clients depend on the lab.

## Architecture

```mermaid
flowchart TB
    Clients["LAN clients and operator"]
    VIP["API VIP: HAProxy + Keepalived"]
    Ingress["MetalLB + bundled Traefik"]
    subgraph Cluster["Three Ubuntu / RKE2 servers"]
        N1["Node 1: control plane / etcd"]
        N2["Node 2: control plane / etcd"]
        N3["Node 3: control plane / etcd"]
        Storage["Longhorn V2: two replicas on dedicated NVMes"]
        Primary["DIB primary: directory + DNS + SYSVOL writer + DHCP"]
        Secondary["DIB secondary: directory + DNS + read-only SYSVOL + DHCP standby"]
        Apps["Gitea / Rancher / monitoring / Stork"]
        Backend["PostgreSQL + Valkey"]
    end
    Clients --> VIP
    VIP --> N1
    VIP --> N2
    VIP --> N3
    Clients --> Ingress
    Ingress --> Apps
    Clients --> Primary
    Clients --> Secondary
    N1 --- Primary
    N2 --- Secondary
    Primary <-->|Directory replication / lease synchronization| Secondary
    Apps --> Backend
    Backend --> Storage
    Primary --> Storage
    Secondary --> Storage
```

Controllers are pinned to different nodes and use explicit LAN addresses.
Stork has a separate LAN attachment and a single-pod `Recreate` rollout.
Host macvlan shims let the nodes reach these secondary interfaces without
changing ordinary node-to-node routing. See [networking](docs/components/networking.md).

## Resilience at a glance

| Service | One-node-loss design | Operator involvement / limits |
| --- | --- | --- |
| Kubernetes API / etcd | Three servers can retain two-member quorum; VIP proxies healthy backends | Check quorum and VIP health; full physical-failure acceptance remains open |
| AD, DNS and Kerberos | The surviving controller serves clients configured to reach it | Inspect replication on recovery; permanent primary loss needs a reviewed procedure |
| SYSVOL / Group Policy | Secondary retains a read-only copy | Policy edits wait for the primary; no automatic writer transfer |
| DHCP | Hot standby; no automatic takeover | Fence the primary, explicitly take over, withdraw secondary service before primary recovery |
| Longhorn | Two data replicas on distinct nodes | Replica loss reduces protection; safe reattachment/rebuild can require intervention |
| PostgreSQL / Valkey / Gitea / Grafana | Retained storage can support pod recovery | Single-instance dependencies can interrupt service; Gitea LDAP uses only the primary |
| Rancher | Three replicas on separate nodes | Depends on a healthy cluster, ingress and directory; preserve local recovery access |

Normal volume detach/remount, pod replacements and selected controller outages
have measured lab evidence. That is not a recovery-time guarantee. Node drain,
crash/disk-loss recovery, whole-site power loss and off-cluster restoration need
separate acceptance. **Replication is not a backup.**

## What you need

- Three minimal **Ubuntu Server 26.04 LTS** installations with static LAN addresses.
- **Intel x86_64 with SSE4.2**, working IOMMU and isolated NVMe controllers.
  The current host preparation uses Intel IOMMU settings; AMD/ARM are not supported.
- One dedicated, disposable **whole NVMe device per node**, separate from the OS.
  Enrollment can destroy its contents; explicit disk approval is mandatory.
- Enough RAM/CPU for the workloads and Longhorn V2: host preparation reserves
  **4 GiB of 2 MiB hugepages per node**, in addition to normal workload memory.
- Reserved, non-overlapping host, shim, VIP, controller, Stork, MetalLB and DHCP addresses.
- A LAN-connected control machine with Python 3.13+, SSH keys and sudo-capable
  access; independent bootstrap DNS/time and protected CA/backup custody.

See the [prerequisite checklist](docs/prerequisites.md) before allocating addresses
or selecting disks. Kea must be the **only active DHCP server** on its target LAN.

## Start here

Follow the [fresh deployment walkthrough](docs/deployment.md) from control-machine
setup through validation. It includes a resume point if you've already prepared
your inventory, CA certificates and application Vault.

## Manual and project status

The [manual index](docs/README.md) covers prerequisites, inventory, PKI, deployment,
components, maintenance, recovery and troubleshooting. Developers can start with
the [offline validation guide](docs/development.md).

The DIB and optional ExternalDNS bridge defaults use published **v0.6.1**, with
verified release-chart checksums. Use these defaults for a fresh deployment; do
not substitute development archives for published checksums. The recorded lab
used v0.6.0 development artifacts and requires a separately reviewed upgrade;
that historical exception does not apply to a new deployment.

See the [roadmap](ROADMAP.md) for security hardening, release migration and remaining
acceptance gates, and [history](docs/history.md) for dated observations rather than
deployment promises.

## Contributing and licence

Use pull requests and include the relevant offline check results. Keep product
changes in DIB and hardware/lab automation here. Never submit real inventory,
Vault unlock credentials, private keys, tokens or kubeconfigs.

Ubuntu-Lab is licensed under the [GNU AGPL v3](LICENSE).
