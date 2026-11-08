# Deployment order

Run Ansible from the repository root. [ansible.cfg](../ansible.cfg) selects
`inventory/lab.yml`, the project's filter plugins and SSH pipelining. Use `-i`
to select another inventory in [inventory/](../inventory/). An inventory stored
elsewhere must also have access to the project's `group_vars` directory.

Project defaults are in [defaults.yml](../inventory/group_vars/all/defaults.yml);
artifact versions and checksums are in
[versions.yml](../inventory/group_vars/all/versions.yml). Explicit inventory values
override the all-group defaults. Do not disable the configured group-variable
precedence, silently change pins, or substitute development archives for published
checksums. The Ansible dependency itself remains pinned in
[requirements.txt](../requirements.txt).

## Before starting

- Complete the address and whole-NVMe checks in the [README](../README.md).
- Prepare the offline root CA, public certificate files and existing encrypted
  Vault files before CA preparation. Never regenerate a live cluster's token or
  signing keys.
- Keep host DNS and time synchronization independent of the cluster.
- Have independent backups and a maintenance window before touching an existing
  deployment.
- Use `--ask-vault-pass` when loading Vault files. Add `--ask-become-pass` only if
  the SSH account needs a sudo password; neither belongs in inventory or chat.
- Follow the [credential and Vault guide](credentials.md): supply human-login
  passwords and CA keys, preserve existing credentials, and let safe initial
  installs generate machine-only values.

The initial RKE2 server and primary DIB node default to the first inventory host;
the secondary defaults to the second. Keepalived priorities default to 150, 140
and 130 in inventory order. Explicit overrides remain supported and validated.
Omit `ansible_user` to use SSH configuration or the current account, or set it for
a different sudo-capable SSH account. LAN MAC and exact NVMe capacity are optional
inventory safety pins, not replacements for actual host/disk inspection. Reported
capacity is recorded at enrollment and remains mandatory in the protected disk
identity; all isolation, ownership, retained-state and destruction guards remain.

The active development lab still requires its existing development values
override. An ordinary DIB install uses the published v0.5.1 pin and is **not an
approved downgrade** from the lab's unreleased v0.6.0 deployment.

## Stage-by-stage installation

[site.yml](../site.yml) imports the ordinary stages in dependency order. Tags
select stages; they do not install prerequisites automatically. The equivalent
individual playbooks are in [playbooks/](../playbooks/).

| Order | Invocation | Purpose and boundary |
| --- | --- | --- |
| 1 | `.venv/bin/ansible-playbook site.yml --tags preflight` | Offline inventory and project-resource checks; no node connections. |
| 2 | `.venv/bin/ansible-playbook site.yml --tags host-inspection` | Read-only node/NVMe inspection **before** Longhorn takes ownership of the disks. |
| 3 | `.venv/bin/ansible-playbook site.yml --tags host` | Prepare sysctls, IOMMU, hugepages, macvlan routing and public CA trust. |
| 4 | `.venv/bin/ansible-playbook playbooks/10-reboot-hosts.yml` | Explicit rolling reboot. Verify hugepages, IOMMU and routes afterward. |
| 5 | `.venv/bin/ansible-playbook site.yml --tags cluster --ask-vault-pass` | Stage custom CAs, bootstrap RKE2, configure API failover/AppArmor, then install Helm. |
| 6 | `.venv/bin/ansible-playbook playbooks/30-install-longhorn.yml -e longhorn_provision_approved=true` | Enroll reviewed **disposable whole NVMe disks** and install Longhorn. Do not set approval until all disk-identity checks pass. |
| 7 | `.venv/bin/ansible-playbook site.yml --tags platform --ask-vault-pass` | Install MetalLB, cert-manager, the workload signing CA and Traefik TLS. |
| 8 | `.venv/bin/ansible-playbook site.yml --tags dependencies --ask-vault-pass` | Install PostgreSQL and Valkey with encrypted Secrets and verified TLS. |
| 9 | `.venv/bin/ansible-playbook site.yml --tags domain --ask-vault-pass` | Prepare DIB resources, then install the primary and secondary controllers. |
| 10 | `.venv/bin/ansible-playbook site.yml --tags apps --ask-vault-pass` | Install Gitea, Rancher and monitoring after their dependencies exist. |
| 11 | `.venv/bin/ansible-playbook site.yml --tags external-dns --ask-vault-pass` | Optional bridge, requiring a verified published checksum or the explicitly approved development overrides. |
| 12 | `.venv/bin/ansible-playbook site.yml --tags validate` | Validate Multus, Longhorn, MetalLB, workload TLS and the domain. |

**Reboot, NVMe enrollment and teardown are not imported by `site.yml`.** Host
inspection and ExternalDNS use `never` tags and run only when explicitly selected.
Do not use `--tags never` as a shortcut. Without stage tags, `site.yml` runs the
ordinary stages and validation, assuming that any required reboot and storage
enrollment are already complete. It is not an unattended fresh-host installer.

Never run host/NVMe inspection after Longhorn has claimed a controller merely
because its kernel disk path has disappeared: inspect the protected enrollment
record and use the Longhorn validator instead. Missing storage does not authorize
initializing an existing disk again.

Before the DIB cutover, stop any other DHCP server. When rolling back, stop Kea
before restoring another DHCP server. Keep address ownership, immutable Secret
checks, retained-volume refusals and explicit recovery gates enabled.

## Existing installations and the layout migration

Replace root-level playbook names with the stage-prefixed paths. Local inventory,
PKI and Vault paths are unchanged. Existing inventory overrides are retained;
you can later remove entries that equal the project defaults.

Template, script, Vault and shared-task paths are rooted in the project rather
than the shell's current directory or a nested playbook directory. Running an
individual playbook and importing it through `site.yml` resolve the same files.

The PostgreSQL post-renderer now resolves its reloader template from the project
root. Its rendered behavior is unchanged, but its source checksum annotation
changes with this layout migration. An approved application of PostgreSQL may
therefore cause a workload rollout; do not treat a syntax check as approval to
apply it to the live database.

Check parsing without contacting nodes:

```bash
.venv/bin/ansible-playbook site.yml --syntax-check
.venv/bin/ansible-playbook site.yml --list-tags
.venv/bin/ansible-playbook site.yml --list-tasks
```

Syntax and template tests cannot verify live failover, disk readiness or absence
of address conflicts. A live rerun remains a separately approved operation.
Developer validation commands and shared-guard contracts are documented in the
[development guide](development.md).

## Teardown

[99-teardown-domain-in-a-box.yml](../playbooks/99-teardown-domain-in-a-box.yml)
remains a separate entry point with its existing approval, DHCP outage, backup
and retained-storage checks. Never import it into routine deployment or skip its
guards to make a rerun pass.
