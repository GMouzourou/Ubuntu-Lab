# Backup and recovery

**Two Longhorn replicas and node-local etcd snapshots are not off-cluster backups.**
Choose encrypted independent storage, retention, access controls and an isolated
restore test before relying on recovery. The recorded development-only backup
waiver and online-root custody exception are not final-deployment prerequisites.

## Recovery set

| Material | Why it must survive cluster loss |
| --- | --- |
| Etcd snapshot plus matching live server token | Cluster datastore and protected bootstrap/CA material; Rancher state |
| Exact RKE2/configuration/inventory/version records | Reproduce the original cluster and network identities |
| Protected Secret-encryption configuration and keys | Verify the restored cluster can read its original encrypted resources |
| Encrypted Vaults plus separately protected unlock access | Existing tokens, passwords and signing keys; never regenerate substitutes |
| Original application credential Secrets | Generated in-cluster values are not automatically mirrored into Vault |
| Consistent application data | Etcd snapshots do not contain persistent-volume data |
| CA keys, public fingerprints, expiry and custody records | Retain trust/issuance and verify restored identity |
| Disk enrollment records | Safe hardware reconciliation; not a substitute for data backup |

Gitea's volume/configuration/keys and PostgreSQL database need a consistent backup
together. Valkey persistence and configuration/ACL identities need their own
coverage. Controller directory/SYSVOL/lease state requires DIB's matching recovery
procedure; a stale volume snapshot must not roll back a live directory or leases.
Grafana dashboards are versioned, but its retained state and Prometheus data have
separate retention/recovery needs.

## Snapshot and protected export

On an etcd server before destructive maintenance, and after a successful baseline:

```bash
sudo /usr/local/bin/rke2 etcd-snapshot save --name before-maintenance
sudo /usr/local/bin/rke2 etcd-snapshot ls
```

Record the actual generated name/path, version, timestamp and checksum:
`sudo sha256sum /var/lib/rancher/rke2/server/db/snapshots/ACTUAL_SNAPSHOT_NAME`.
Use the configured snapshot location if changed, and confirm the snapshot is
reported ready through `ETCDSnapshotFile`. Readiness/checksum alone do not prove restore.

On the control machine, first verify that the destination's backing encrypted
filesystem is actually mounted/unlocked. Replace node, snapshot and destination
below; use a private path without spaces for these Ansible argument examples:

```bash
backup_dir=/absolute/path/on/mounted-encrypted-storage/rke2-backup
install -d -m 0700 "$backup_dir"
.venv/bin/ansible -i inventory/lab.yml REPLACE_WITH_ETCD_NODE --become --ask-become-pass \
  -m ansible.builtin.fetch \
  -a "src=/var/lib/rancher/rke2/server/db/snapshots/ACTUAL_SNAPSHOT_NAME dest=$backup_dir/ACTUAL_SNAPSHOT_NAME flat=true validate_checksum=true"
.venv/bin/ansible -i inventory/lab.yml REPLACE_WITH_ETCD_NODE --become --ask-become-pass \
  -m ansible.builtin.fetch \
  -a "src=/var/lib/rancher/rke2/server/token dest=$backup_dir/server-token flat=true validate_checksum=true"
chmod 0600 "$backup_dir/ACTUAL_SNAPSHOT_NAME" "$backup_dir/server-token"
sha256sum "$backup_dir/ACTUAL_SNAPSHOT_NAME"
```

Omit `--ask-become-pass` only if the node account has passwordless sudo. Fetch copies sensitive files onto the
control machine: use protected encrypted storage, not the repository or downloads.
Compare the copied snapshot checksum with the server's value; never print the token.
The token export verifies actual live recovery material, rather than assuming a
configured short token alone is the complete recovery set.

Possession of a snapshot plus its token exposes protected CA/bootstrap material
and cluster resources. Treat both as secrets with independent retention/access
controls. Node-local snapshots do not survive node loss or ordinary RKE2 uninstall.
Protect inventory/configuration, Vaults and CA records alongside them, with Vault
unlock credentials independently recoverable.

## Restore acceptance and limits

Follow [RKE2's exact-version backup/restore procedure](https://docs.rke2.io/datastore/backup_restore)
on isolated disposable hosts with the matching version/token.
**Never run `--cluster-reset` on the live cluster as a backup test.**
An old snapshot restores its old CA identity; it is not custom-CA fresh bootstrap.

Isolation must prevent restored DIB/Kea instances claiming production LAN addresses,
handing out leases or authenticating against live clients. Validate restoration
without duplicate controllers or DHCP servers.

Acceptance must verify more than file extraction: quorum/readiness, matching
CA/Secret-encryption identity, original credentials, restored application data,
directory/SYSVOL consistency and authenticated client paths. Record the recovery
scope and observations before approving use on real infrastructure.

The off-cluster destination/retention and full isolated restore remain unresolved
in [Ubuntu-Lab #7](https://github.com/GMouzourou/Ubuntu-Lab/issues/7).
No automated full-site or controller restore guarantee is claimed.
