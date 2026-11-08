# Cluster and host foundation

Use [deployment order](../deployment.md) for commands and
[version pins](../../inventory/group_vars/all/versions.yml) for artifacts.

## Host preparation and routing

[10-prepare-hosts.yml](../../playbooks/10-prepare-hosts.yml) installs the pinned
host prerequisites, including `cryptsetup`/`dmsetup`, loads/persists modules and
sysctls, disables swap, configures Intel IOMMU and 4 GiB of 2 MiB hugepages, and
creates guarded macvlan routing. It does not reboot or enroll disks.

Run the separate rolling [reboot playbook](../../playbooks/10-reboot-hosts.yml)
only after reviewing the host changes. It waits for each host and stops if one
fails to return. Verify hugepages, IOMMU and routes before storage enrollment.

The [shim design](networking.md#host-to-pod-macvlan) must leave ordinary peer
traffic on the physical NIC with the node's primary address. Check
`ip -4 route get PEER_NODE_IP` for every peer before bootstrap. A shim source
address can cause etcd peer TLS rejection even with a valid CA chain.

## RKE2 and API failover

[20-bootstrap-rke2.yml](../../playbooks/20-bootstrap-rke2.yml) starts the initial
server first and joins the others serially through its LAN address. Every config
includes the VIP in `tls-san`, Secret encryption, bundled Traefik and
`cni: [multus, canal]`. Prepare the [custom CA](../pki.md) first; preserve the
[recovery token](../credentials.md#rke2-recovery-token).

The old manual `ingress-controller: none`/disabled ingress-nginx setup is replaced
by bundled Traefik. Do not replay it or install a second ingress controller.
Applying bootstrap changes to an existing cluster can restart servers serially
and is a maintenance operation.

[20-configure-load-balancer.yml](../../playbooks/20-configure-load-balancer.yml)
installs pinned HAProxy/Keepalived, validates their configs and updates one server
at a time. API/registration proxies use 7443/7345 by default, distinct from
RKE2's own 6443/9345 listeners. Keepalived's local Unix-socket health check
demotes a node if HAProxy is unavailable or either backend has no healthy server;
it does not read the cluster token. The VIP must already be in every server's SANs.

Three etcd servers tolerate loss of one quorum member by design. Local syntax
and selected proxy-failure evidence do not prove all physical-failure scenarios.
Never remove/reset a second server while quorum or the surviving member is uncertain.

## Operator kubectl and Helm

On a node, use the protected local admin kubeconfig:

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml get nodes
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml get pods -A
```

The control machine can run these through authenticated SSH; no admin kubeconfig
copy is required. Do not make it world-readable or copy it to every user. Optional
local kubectl access needs separately scoped credentials and lifecycle management.
An unauthenticated `/readyz` can return 401 even on a healthy API; readiness checks
use authenticated local kubectl.

[20-install-helm.yml](../../playbooks/20-install-helm.yml) installs checksum-pinned
Helm 3 on the initial server only and refuses an unexpected installed version.
It checks cluster release access using the existing root-only kubeconfig.

## Bundled Multus

Multus must precede Canal in the CNI list. Bootstrap also sets
`cleanupConfigOnExit: false` on the bundled Multus HelmChartConfig: otherwise
pods recreated after reboot can start with Canal alone and lose their LAN attachment.
Do not install a second upstream Multus chart. Recheck bundled chart/image
compatibility whenever changing the RKE2 pin.

[90-validate-multus.yml](../../playbooks/90-validate-multus.yml) creates its own
namespace, one node-pinned pod per server and macvlan attachments using explicit
NICs. Empty IPAM assigns **no LAN addresses and uses no DHCP**. It checks primary
IPv4, secondary links/annotations, placement and primary-only default routing,
then verifies cleanup. Existing test namespaces are refused.

This is link validation, not proof of controller/Stork/client LAN connectivity.
Inspect ownership before removing resources left by an interrupted run.

## Containerd AppArmor compatibility

The pinned Ubuntu/RKE2 combination exposed same-container signal denials under
Ubuntu's stacked AppArmor profile; PostgreSQL startup/authentication stalled.
[20-configure-containerd-apparmor.yml](../../playbooks/20-configure-containerd-apparmor.yml)
adds only the exact stacked same-container signal/ptrace peers, validates/reloads
the profile without restarting RKE2, and installs a pre-start check.

AppArmor remains enforcing and
`kernel.apparmor_restrict_unprivileged_unconfined=1` stays enabled. Do not disable
the restriction or run workloads unconfined. Review
[containerd #14485](https://github.com/containerd/containerd/issues/14485) and
[PR #14487](https://github.com/containerd/containerd/pull/14487) when changing the
runtime; remove the workaround only after a supported fix is validated.
