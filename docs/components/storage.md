# Longhorn V2 storage

**Enrollment can destroy the contents of each approved whole NVMe.**
Complete [hardware discovery](../inventory.md#identify-the-whole-nvme) and the
[deployment prerequisites](../deployment.md) first. Never select an OS disk,
partition, guessed PCI BDF or changeable kernel device name.

## Enrollment and defaults

The [installer](../../playbooks/30-install-longhorn.yml) requires explicit
`longhorn_provision_approved=true` before changes. Approval applies to the
reviewed per-node stable device ID and verified identity, not to future devices.
Before first enrollment it rechecks exact capacity, CPU/kernel, hugepages/modules,
OS/mount/swap/holder relationships, controller sharing and IOMMU isolation.
Partitions and disk signatures are refused: it does **not** automatically wipe,
format or silently clean an unexpected disk.

Use the canonical [stage guide](../deployment.md#stage-by-stage-installation).
Any cleanup found necessary needs separate, targeted approval.

The checksum-pinned chart selects:

- V2 enabled, V1 disabled, and the V2 `longhorn` default StorageClass.
- Two replicas on distinct nodes for new volumes, with hard node anti-affinity.
- 100% storage overprovisioning and only explicitly enrolled block disks.
- Labeled default-disk creation, with such labels refused by this installer.
- V2 `0x3` CPU mask (two polling cores), 12% instance-manager CPU reservation.
- Default 2 GiB hugepage allocation; host preparation reserves 4 GiB per node.
- Conservative `block-if-contains-last-replica` drain policy and 600-second
  failed-replica reuse wait.
- External usage telemetry disabled; local Prometheus metrics retained.
- ClusterIP-only management UI, without public ingress.

Confirm sufficient allocatable CPU/hugepages before enrollment. Do not restore
historical one-core, force-detach or last-replica-drain tuning for convenience.
The [historical tuning review](../history.md#historical-longhorn-tuning-review)
explains the intentional differences.

Replica defaults affect new volumes, not an automatic rewrite of existing ones.
Changing existing volume replica counts needs a separately reviewed operation:
confirm healthy surviving replicas and data protection before removing a surplus
replica. Do not delete replicas to clear a degraded-volume warning.

## Retained identity and safe reruns

Each node retains the root-owned mode-0600
`/var/lib/ubuntu-lab/longhorn-approved-disk.json` record: stable ID, positive exact
capacity, PCI controller and the verified Longhorn disk UUID.

Once the native NVMe engine claims its controller, kernel disk/by-id paths can
disappear. This is expected. Do not recreate paths, rebind the controller, wipe
the disk or rerun pre-enrollment inspection to make discovery pass.

Reruns compare the protected record, configuration/UUID and IOMMU isolation rather
than initialize again. Missing/mismatched records, removed enrollment or an
interrupted enrollment without verified UUID require recovery investigation.
Identity records are safety guards, not backups.

## Validation and maintenance limits

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  get nodes.longhorn.io -n longhorn-system
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  get pods -n longhorn-system
```

[90-validate-longhorn.yml](../../playbooks/90-validate-longhorn.yml) creates a
disposable 1 GiB claim, writes/syncs on one node, checks a healthy V2 volume with
two replicas on distinct approved nodes, detaches normally and verifies the same
data on another node. It removes only owned test resources and waits for reclamation.
An existing test namespace is refused.

This proves normal detach/remount, **not** crash recovery, safe node drain,
disk-loss recovery or restore. A blocked drain protects the last replica: inspect
health and placement rather than bypass it. Storage replication does not provide
PostgreSQL/Valkey HA and is not a backup. See [recovery](../backup-and-recovery.md).

References: [Longhorn V2 requirements](https://longhorn.io/docs/1.13.0/deploy/install/),
[NVMe ownership](https://longhorn.io/docs/1.13.0/nodes-and-volumes/nodes/multidisk/)
and [settings](https://longhorn.io/docs/1.13.0/references/settings/).
