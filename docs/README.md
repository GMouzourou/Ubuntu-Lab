# Ubuntu-Lab operator manual

This manual is for deploying the blueprint on your own three-node hardware.
Commands assume the repository root and the pinned local virtual environment.
Do not copy the historical lab's addresses, artifacts or custody exceptions.

## First deployment

Use the [fresh deployment walkthrough](deployment.md) in order. The pages below
explain individual topics; they are not additional installation steps.

## Topic references

- [Prerequisites](prerequisites.md): hardware, network and custody checklist.
- [Inventory](inventory.md): required facts, optional inputs and validation scope.
- [PKI](pki.md) and [Credentials](credentials.md): trust, custody and lifecycle.
- [Operations](operations.md): health, renewal, approved upgrades and teardown.
- [Backup and recovery](backup-and-recovery.md): off-cluster backups and isolated restores.
- [Troubleshooting](troubleshooting.md): diagnose failures without weakening guards.

## Component references

- [Cluster](components/cluster.md): RKE2, API VIP, host preparation, Multus and AppArmor.
- [Storage](components/storage.md): Longhorn V2, safe enrollment and retained identities.
- [Networking and TLS](components/networking.md): macvlan, MetalLB, Traefik and cert-manager.
- [Domain](components/domain.md): lab integration and versioned DIB operator references.
- [ExternalDNS](components/external-dns.md): optional bridge, ownership and release gates.
- [Applications](components/applications.md): PostgreSQL, Valkey, Gitea and Rancher.
- [Monitoring](components/monitoring.md): metrics, dashboards and notification limitations.

The [development guide](development.md) covers offline tests and lint.
[History](history.md) holds dated acceptance evidence and exceptions, not current
operator instructions. [ROADMAP](../ROADMAP.md) owns remaining work.

## Shared safety boundaries

Commands that use sudo on the nodes include `--ask-become-pass`, which prompts
once per run for the node account's sudo password. If that account has
passwordless sudo, you can omit the flag. Supply Vault credentials through local
prompts or a protected password file. Never put either in chat, inventory, Helm
values or command arguments.

Offline preflight, syntax checks and template tests do not approve a live apply.
Validators may create temporary Kubernetes resources and therefore are not all
read-only. Initial hardware inspection must precede NVMe enrollment; afterward,
use the protected enrollment record and Longhorn validator.

Existing owned Secrets are reused exactly. Retained data without its original
credentials, failed/unexpected releases and unrelated resources require explicit
recovery, not adoption or regeneration. Keep independent encrypted backups.
