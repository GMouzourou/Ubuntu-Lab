# Application services

Follow [deployment order](../deployment.md): PostgreSQL and Valkey precede Gitea,
DIB precedes directory integration, and Gitea precedes monitoring.
Pins/checksums are centralized in
[versions.yml](../../inventory/group_vars/all/versions.yml).

Installers require encrypted Secrets and refuse unrelated namespaces, conflicting
credentials/DNS records and retained claims without their expected release.
See [credentials](../credentials.md); a changed Vault is not password rotation.

## PostgreSQL and Valkey

| Component | Configuration | Limits |
| --- | --- | --- |
| PostgreSQL | HelmForge standalone chart, official PostgreSQL image, internal Service, verified TLS, retained 20 GiB claim | Single database primary, not automatic database HA |
| Valkey | Official chart, digest-pinned image, internal TLS, retained 2 GiB claim, AOF `appendfsync everysec` | Single instance; a crash can lose recent writes |

[30-install-postgresql.yml](../../playbooks/30-install-postgresql.yml) creates
restricted per-application database identities; Stork/Gitea use their own roles,
not the human database administrator. Metrics use `ubuntu_lab_metrics` with
`pg_monitor` and verified backend TLS.

[30-install-valkey.yml](../../playbooks/30-install-valkey.yml) separates health,
Gitea and metrics ACLs. The Gitea ACL excludes dangerous commands but can access
all keys/channels. Original health/Gitea values in `valkey-auth` are preserved in
the combined `valkey-users` configuration, not independently regenerated.

PostgreSQL accepts TCP 5432 only from selected Gitea pods, DIB Stork-server pods
and its original metrics exporter. Its database pod has no egress allowances.
Valkey retains its Gitea/Prometheus ingress policy and adds a separate owned
egress-only deny-all policy; the chart does not emit Egress for an empty rule
list. Local exporter and database/cache loopback connections remain available.

Gitea allows ingress on 3000 from `kube-system` and selected Prometheus pods,
and SSH on the container's 2222 from `lab_subnet` (the Service exposes 22).
Egress permits selected PostgreSQL/Valkey dependencies, cluster DNS, the
primary controller's LDAPS endpoint and any destination on TCP 22/80/443.
Unusual webhook/migration ports and other direct in-cluster application ports
are intentionally blocked. Review the installer policy variables before using
such integrations; changing only a port in Gitea does not update the policy.

Policies require an enforcing CNI and are additive with other policies.
Shared policy application refuses unowned resources or mismatched selectors;
reruns preserve owned policies without reporting changes when unchanged.
These are application-scoped boundaries, not a blanket baseline for Rancher,
monitoring or control-plane components, nor protection for Multus LAN traffic.

PostgreSQL uses the scoped post-renderer and reload sidecar; Valkey uses native
60-second TLS reload. See [renewal operations](../operations.md#backend-certificate-renewal).
Preserve post-renderer behavior and source-checksum rollout considerations on
upgrades. Replicated claims are not database replication or independent backups.

## Gitea

[50-install-gitea.yml](../../playbooks/50-install-gitea.yml) uses rootless Gitea,
external PostgreSQL/Valkey, a dedicated directory search identity, and verified
LDAP/database/cache TLS. Its Certificate is in the Ingress namespace.
The chart's `skipTlsVerify` key is **omitted**: even `false` emits the insecure flag.

Gitea and its native init containers use UID/GID 1000, non-root,
RuntimeDefault seccomp, no privilege escalation, all capabilities dropped
and a read-only root filesystem. Its chart-mounted data/temp paths remain
writable. Valkey uses its native restricted context; its exporter also uses
RuntimeDefault seccomp. PostgreSQL keeps the chart's non-root UID/GID 999
and existing restricted capabilities/seccomp, but its root filesystem remains
writable for runtime compatibility.

Isolated startup and enforced-policy tests support these settings, not a full
Gitea/PostgreSQL/Valkey/LDAP upgrade or outage guarantee. Applying the new contexts
can roll application pods; review maintenance, credentials and retained volumes
before a separately approved live deployment.

All domain users may sign in; Domain Admins, including nested members, become
Gitea administrators. LDAP uses only the primary controller through a pod-local
host alias, so domain login can fail during primary loss. The independent local
`gitea-recovery` account remains available. Its vaulted password is the initial
password; later manual changes are not synchronized or reset by the installer.

HTTPS uses `git.<lab_dns_suffix>` and SSH Git uses `git-ssh.<lab_dns_suffix>` on 22.
Replace the suffix, configure client DNS/public CA trust, and verify SSH host-key
fingerprints over a trusted channel before cloning.

Owned A/TXT records use the current Traefik and SSH service addresses with TTL 60
and refuse partial/unowned/changed records. If MetalLB reallocates an address,
reconcile exact owned records deliberately.

The retained 10 GiB volume contains repositories, sensitive `app.ini` and keys;
its configuration directory/file use 0700/0600. Back up it and the PostgreSQL
database consistently. Gitea's init-built CA bundle requires a pod restart after
trust changes. Metrics require a dedicated bearer token; repository/label issue
metrics are not enabled.

## Rancher

[50-install-rancher.yml](../../playbooks/50-install-rancher.yml) runs three
replicas on separate nodes, with private CA/strict agent TLS and a same-namespace
ingress certificate. Bootstrap/directory credentials are Secret references,
not Helm values. A dedicated directory identity uses verified LDAPS to both controllers.

All domain users receive `user-base`; Domain Admins receive **global administrator**
permissions over Rancher and broad local-cluster control. Protect that group.
Nested-group lookup is enabled, but nested-membership acceptance remains untested.
The separate local `admin` account is for recovery; temporary setup identities
are removed without linking it to AD.

Use `rancher.<lab_dns_suffix>` after configuring DNS and public CA trust.
Owned DNS records reject changed/conflicting values.

The installer uses the vaulted recovery password to verify local login and
refuses silent changes to existing credentials, chart values or failed releases.
Rotation/upgrades require a reviewed lifecycle procedure:
[Ubuntu-Lab #8](https://github.com/GMouzourou/Ubuntu-Lab/issues/8).

Application-only connection-isolation tests showed secondary LDAP and local
recovery access, not real Rancher controller-outage or bind-failure failover.
Rancher state is in etcd: keep the matching snapshot/token and CA/Vault material
off-cluster. See [backup and recovery](../backup-and-recovery.md).
