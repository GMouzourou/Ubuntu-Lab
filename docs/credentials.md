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
The Vault unlock password and independently prepared intermediate CA signing keys
are separate inputs, not generated application login passwords.

Create the ignored [consolidated Vault](../inventory/) locally:

```bash
umask 077
.venv/bin/ansible-vault create inventory/vault.yml
```

Use a trusted editor without plaintext swap, backup files or recording. This is
the document structure **inside the encrypted file**, not a plaintext inventory:

```yaml
applications:
  domain_admin_password: <your-domain-admin-password>
  postgres_admin_password: <your-postgres-admin-password>
  grafana_admin_password: <your-grafana-admin-password>
  gitea_admin_password: <your-gitea-admin-password>
  rancher_admin_password: <your-rancher-admin-password>
pki:
  rke2_intermediate_ca_key: |
    <existing-PEM-private-key>
  workload_intermediate_ca_key: |
    <existing-PEM-private-key>
```

Omit `pki` when retaining the legacy PKI Vault. Do not replace existing signing
keys. Use `ansible-vault edit`, not `create`, for an existing whole-file Vault.
Use `--ask-vault-pass` on deployments, or `--vault-id lab@prompt` for a named
identity. Existing files with other identities need their corresponding unlock
credentials. An ignored, mode-0600 local password file is an alternative; select
it with `--vault-password-file` rather than committing its path into project
configuration. Add `--ask-become-pass` only when sudo requires it.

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
Existing consolidated or legacy tokens are reused without modifying their file.

Automatic insertion requires a whole-file encrypted document with ordinary YAML
leaf values, not nested `!vault` tags. For an inline-encrypted document, either
provide the original token as an encrypted leaf or, on a genuinely new cluster,
prepare the whole-file encrypted form privately before bootstrap.

Keep an independently protected encrypted backup of this Vault and its unlock
credentials before relying on recovery. The matching token is needed with etcd
snapshots; snapshots do not include persistent-volume backups.

## Legacy compatibility and migration

For each section, [load-vault.yml](../tasks/load-vault.yml) prefers the consolidated
section when present; otherwise it reads its legacy file:

| Consolidated section | Legacy file |
| --- | --- |
| `applications` | `inventory/application-vault.yml` |
| `pki` | `inventory/pki-vault.yml` |
| `rke2` | `inventory/rke2-vault.yml` |
| `external_dns` | `inventory/external-dns-vault.yml` |

Both whole-file Vault encryption and mappings containing only inline-encrypted
leaf values are supported for loading. Plaintext and mixed plaintext/encrypted
values are rejected. A present but invalid section fails rather than silently
falling back. Use `lab_vault_file` to select another consolidated path; the
existing RKE2/ExternalDNS legacy-path overrides remain supported.

Migration is optional and **never automatic**:

1. Protect copies of the existing encrypted files and recovery access first.
2. In a private editor, copy exact existing values into their consolidated
   sections. Do not generate substitutes, rekey, or change live Kubernetes Secrets.
3. Keep unmigrated sections absent; an empty section is authoritative and does not
   fall back. Retain all legacy files until their corresponding migration has
   been verified.
4. Run offline tests/syntax checks. A live zero-change rerun requires a separately
   approved operation; it is not implied by documentation or local tests.

Generated in-cluster credentials live in Kubernetes Secrets, not automatically
in Vault. Encryption at rest is not an independent backup. Include the original
credential Secrets, corresponding application data, CA custody and recovery token
in a protected off-cluster backup/restore procedure. Do not rely on regeneration
after losing them.
