# Credentials and Vault

Run Ansible from the repository root. Never put passwords, tokens or signing keys
in inventory, Helm values, command arguments, logs, source control or chat.

## Inputs for a new deployment

Supply five **human-login passwords** in the `applications` section:

| Field | Account |
| --- | --- |
| `domain_admin_password` | Samba domain Administrator |
| `postgres_admin_password` | PostgreSQL administrator |
| `grafana_admin_password` | Grafana `admin` |
| `gitea_admin_password` | Gitea local recovery administrator |
| `rancher_admin_password` | Rancher local recovery administrator |

Choose distinct passwords of at least 20 characters. Gitea and Rancher require
ASCII letters, digits, underscores or hyphens for their administrator passwords.
The Vault unlock password and intermediate CA signing keys are separate inputs.
For setup commands and the initial YAML example, see
[Create the application Vault](deployment.md#5-create-the-application-vault).

Use ordinary YAML values for the signing keys; the whole-file Vault encryption
protects them. Do not use inline `!vault` values here: the RKE2 token is written
back into this whole-file Vault before bootstrap. Add `external_dns` only if you
configure the optional bridge. The RKE2 recovery token is generated and saved
under `rke2` automatically before RKE2 starts.

Use the [local import helper](deployment.md#6-import-the-intermediate-keys) to add
the PKI values. For later application edits, use `ansible-vault edit`. Supply
the unlock password with `--ask-vault-pass` on deployment commands. Commands
that use sudo on the nodes include `--ask-become-pass`; omit it only if the node
account has passwordless sudo. Neither password belongs in inventory or chat. Use a private editor without plaintext swap or
backup files.

For a new deployment, use this single `inventory/vault.yml` file; per-component
Vault files are not part of the setup procedure. Keep the public CA certificates
under `inventory/pki/`, but never put private key files there.

## Generated credentials and dependency order

Machine-only passwords and scrape tokens use a cryptographic random source.
Installers first read their original, project-owned Kubernetes Secret; an existing
value is reused exactly. Only an absent credential on a safe initial install can
be generated. Secret creation uses protected stdin, not command arguments, and
requires the existing RKE2 Secret-encryption checks.

Follow the [deployment order](deployment.md): PostgreSQL before DIB; PostgreSQL,
Valkey and DIB before Gitea; Gitea before monitoring. Shared credentials are read
from the original source, not generated independently:

- DIB reads the Stork database password from `postgres/postgres-auth`.
- Gitea reads its Valkey password from `valkey/valkey-auth`.
- Monitoring reads the Gitea scrape token from `gitea/gitea-metrics-auth`.

Other generated values include PostgreSQL/Valkey metrics passwords, service
database and LDAP passwords, and the ExternalDNS account password. Rancher's
temporary setup identities already use Ansible's cryptographic random generator;
their existing cleanup remains mandatory.

Optional explicit machine overrides go under `applications`, or under
`external_dns.external_dns_password` for the bridge. They must satisfy each
installer's existing strength/distinctness rules. Empty overrides and overrides
that differ from the original Secret are rejected. Changing Vault is **not**
password rotation.

Missing credentials for retained volumes, existing database/directory identities,
or an existing release's metrics are recovery failures, not permission to generate
replacement values. Malformed or unrelated Secrets and missing dependency Secrets
also fail. Original credentials must be restored through an explicitly reviewed
recovery procedure.

## Coordinated application credential maintenance

Ordinary installers are **not rotators**. The following maintenance ordering was
proved in a disposable TLS-enabled PostgreSQL/Valkey/Gitea stack, including LDAP
search credentials, enforced policies, encrypted old/new custody and recovery
after an interrupted backend change. This is a bounded operator procedure, not
an unattended live rotation feature or protected disaster recovery.

Scope one consumer and its dependencies. For Gitea these are the PostgreSQL
`gitea` login, the Valkey `gitea` ACL login and the directory's `gitea-ldap` search
identity. Do not rotate the domain Administrator, PostgreSQL administrator,
Valkey health/metrics identities, human recovery logins or RKE2 token incidentally.

1. Verify current authenticated directory/local-recovery login, repository access,
   backend TLS, metrics and storage health. Record exact Secret UIDs, key/value
   hashes, server identities and claims/PVs. Refuse missing/unowned originals.
2. Place **both exact originals and generated targets** in independently protected
   encrypted custody, with their Secret/key scope and source identities. Test that
   both generations can be decrypted before changing a server. Generated credentials
   are otherwise held only in-cluster; do not invent originals from a Vault that
   never contained them. Never log, pass in argv or save plaintext exports.
3. Quiesce Gitea and wait for its pod/connections to stop. Account for suspended
   Git, background jobs, actions and webhooks. Keep independent local administrative
   access to the directory/database. Do not call an intentional outage a live,
   zero-interruption rotation.
4. Change only the scoped PostgreSQL login and LDAP search-account password.
   Update `valkey/valkey-users` key `gitea` and any corresponding original
   `valkey/valkey-auth` key `gitea`; preserve health/metrics keys and Secret UIDs.
   Restart only Valkey and verify readiness: its configured ACL credentials are
   startup-loaded, and the health account is not an ACL administrator.
5. Publish the matching `gitea/gitea-app-auth` database password and TLS Valkey URL,
   and `gitea/gitea-ldap-auth` bind password, without changing Secret references.
   Require the observed source UID/resource version/data before each update;
   stop on a concurrent change. Also update the exact authoritative encrypted
   machine overrides, if present, before any ordinary installer rerun.
6. Start Gitea so native initialization and protected configuration read the new
   generation. Verify local recovery and ordinary directory authentication,
   repository access, database/cache usage, metrics, unchanged claims and Secret
   identities. Do not discard encrypted originals until the recovery window and
   backup policy permit it.

If interrupted before consumer publication, keep the consumer quiesced. Use the
encrypted originals to restore each changed backend and Valkey credential Secret,
restart Valkey, restore any partially published consumer/Vault fields, then start
Gitea and verify the complete original authentication/data path. Do not roll back
database files, schema or unrelated Secret keys. After new credentials have been
used, make a reviewed credential recovery decision rather than an automatic binary
or data downgrade.

The isolated test covered a deliberate interruption after all scoped backend
changes, successful restoration of originals, and a subsequent successful complete
transition. It retained Secret UIDs, PVC/PV identity and original repository/database
data. It did **not** prove every possible interruption point, Rancher service-account
rotation, controller credential propagation or off-cluster restoration.
Rancher's separate lifecycle remains [issue #8](https://github.com/GMouzourou/Ubuntu-Lab/issues/8).
Do not rotate live credentials while protected custody/recovery prerequisites are
deferred; hardening reconciliation must continue to preserve the originals.

## Incomplete ExternalDNS preparation

ExternalDNS additionally refuses generation when its namespace already existed
but `dns-credentials` is missing. Even a partially prepared namespace requires
investigation. Restore the original Secret if an identity was provisioned. Only
after proving that an initial attempt left an empty, project-owned namespace and
never provisioned the AD identity may an operator approve removing that specific
unused namespace and retrying. Do not delete working DNS records or identities.

## RKE2 recovery token

On a fresh cluster, bootstrap generates 48 cryptographically random bytes as a
96-character hexadecimal token and persists it under `rke2.rke2_token` in the
consolidated Vault **before starting RKE2**. The local action writes only encrypted
bytes to a mode-0600 temporary file, synchronizes and atomically replaces the
Vault, and preserves other sections. A local `.lock` file prevents overlapping
token writes; it contains no credentials and is ignored by Git.

Every server is checked first for an installed RKE2 binary, datastore, token or
configuration. If any state exists without the vaulted recovery token, bootstrap
refuses generation. Restore the original token; do not substitute a new one.
An existing token is reused without modification.

Automatic token insertion requires the whole-file encrypted document described
above, with ordinary YAML leaf values. Do not convert it to an inline-encrypted
document or add nested `!vault` tags.

Keep an independently protected encrypted backup of this Vault and its unlock
credentials before relying on recovery. The matching token is needed with etcd
snapshots; snapshots do not include persistent-volume backups.

## Vault sections

Keep the inputs in the one encrypted file using these top-level sections:

| Section | Contents |
| --- | --- |
| `applications` | The five human-login passwords and any deliberately configured machine-password overrides |
| `pki` | PEM values for the RKE2 and workload intermediate signing keys, protected by whole-file encryption |
| `rke2` | Automatically populated RKE2 recovery token |
| `external_dns` | Optional bridge credentials, only when that integration is configured |

After completing the PKI transfer procedure, the `pki` section contains:

```yaml
pki:
  rke2_intermediate_ca_key: |
    <decrypted-PEM-private-key>
  workload_intermediate_ca_key: |
    <decrypted-PEM-private-key>
```

Generated in-cluster credentials live in Kubernetes Secrets, not automatically
in Vault. Encryption at rest is not an independent backup. Include the original
credential Secrets, corresponding application data, CA custody and recovery token
in a protected [off-cluster backup/restore procedure](backup-and-recovery.md).
Do not rely on regeneration after losing them.
