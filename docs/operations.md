# Operations and maintenance

Use [deployment order](deployment.md) for installation, not an untagged installer
rerun as a maintenance shortcut. Syntax/tests do not authorize live changes.
Keep an exact scope, independent backups, expected interruption and a recovery
decision before applying changes.

When updating an installation from before the stage-prefixed layout, use the
current paths under `playbooks/`; local inventory, PKI and Vault paths are
unchanged. Keep installed overrides until reviewed. The PostgreSQL post-renderer
source checksum can change when adopting the new layout, triggering a rollout
even without a configuration change.

## Routine health

On a node, use the bundled kubectl and protected local kubeconfig:

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml get nodes
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml get pods -A
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml get certificate -A
sudo /usr/local/bin/rke2 secrets-encrypt status
```

Check encryption on **all servers**, including hash consistency, not just one.
Inspect [Longhorn health](components/storage.md) and authenticated
[monitoring targets](components/monitoring.md). Review certificate readiness,
serving leaves, issuer expiry and off-cluster alert delivery separately.

The `validate` stage creates disposable test resources. It is useful after
approved changes but is not wholly read-only; inspect interrupted test namespaces
and ownership before cleanup.

## Release profiles

The default DIB and optional ExternalDNS bridge chart/image profiles use published
**v0.6.1**. Both release archives have verified SHA-256 pins in
[versions.yml](../inventory/group_vars/all/versions.yml). The recorded development
lab used **v0.6.0** with explicit local artifact/image overrides. Preserve those
overrides until a reviewed release migration; changing repository defaults does
not upgrade the installed releases.

Development archive checksums identify local artifacts only; never label them
as published checksums. Do not retain a development image override while switching
only its chart to the published release. No override may contain credentials.

Record the installed release, chart, image and non-secret user values before
maintenance. Consult DIB documentation from the exact deployed version.
The v0.6.1 chart retains the explicit join, SYSVOL, DHCP peer and Stork settings
currently supplied by Ubuntu-Lab. Its `peer.*` and release-derived defaults are
available, but simplifying existing values is a separate reviewed migration.

## Backend certificate renewal

**Issuance is not reload.** Under the current workload issuer:

- Traefik natively watches named/fallback TLS Secrets. Disposable forced-renewal
  and live named-Gitea ingress renewal passed. Timed renewal was separately
  measured using a disposable issuer and stateless TLS watcher.
- PostgreSQL uses the [scoped post-renderer](../templates/postgresql-post-renderer.sh.j2)
  and [reloader](../templates/postgresql-tls-reload.sh.j2), not init-copied TLS files.
  Direct projection uses key mode 0640. The same-image non-root sidecar shares the
  database Unix identity/process namespace, with read-only mounts and no SA token.
  Every 60 seconds it validates a new atomic generation's trust, hostname,
  server purpose and key match, signals reload, then confirms the exact served leaf.
  Failures are explicit and retried without replacing the database.
- Valkey uses directly mounted TLS files and native `tls-auto-reload-interval 60`.
- DIB/Kea/Stork are startup-loaded and need a reviewed sequential maintenance
  procedure, not a blanket Secret-triggered controller restarter.

Use the PostgreSQL/Valkey installers so their reload configuration is retained.
An upgrade from init-copy or a changed post-renderer/reloader source checksum can
replace the single database pod and briefly interrupt dependent services.
The layout/refactoring changes can alter that checksum even with unchanged runtime
behavior. Account for the rollout before an approved apply.

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  logs -n postgres postgres-0 -c tls-reloader --since=15m
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  logs -n valkey deployment/valkey -c valkey --since=15m
```

Valkey reports `Background TLS reload failed`; PostgreSQL logs validation/reload
errors. Last-valid-leaf retention protects only the running process: a replacement
pod with invalid mounted material can fail. Correct errors before expiry; never
inject malformed material into live Secrets as a test or print private keys.

The latest serial live renewal served PostgreSQL, Valkey and the named Gitea
ingress leaves in 53.7, 59.1 and 1.6 seconds respectively, retaining their Secret
identities, CA, workload issuer/signing Secret and tracked Pod/restart identities.
These are observed development timings, not a latency SLA: Secret projection
adds delay to polling. Disposable scheduled renewal and staged trust overlap/
rollback passed, but application trust-bundle reload, production CA rotation
and revocation remain separate acceptance.
Gitea's init-built CA bundle requires a restart after trust changes.
See [PKI boundaries](pki.md#renewal-and-rotation-boundaries) and
[recorded evidence](history.md#implemented-backend-leaf-reload).

## DHCP, controller and node maintenance

Follow the exact-version [DIB operator procedures](components/domain.md#release-specific-documentation)
for takeover/resume, SYSVOL editing and permanent primary loss. Prove primary
fencing before takeover, and withdraw secondary serving scope before restoration.
Do not restart standby to clear a diagnostic counter or bypass confirmation guards.

Reboots use the separate rolling playbook and are not imported by `site.yml`.
Review quorum, controller placement, DHCP ownership and storage health first.
Normal reboot evidence is not proof of safe drain/crash recovery. A blocked
last-replica drain needs investigation, not force deletion/detachment. Never
restart all etcd members or both controllers simultaneously for convenience.

Controller addresses are persisted configuration, not ordinary Helm settings.
See [domain migration boundaries](components/domain.md#operational-boundaries).

## Upgrade workflow

These are review gates, **not a general-purpose automatic upgrader**. Installers
reject unexpected versions and failed releases by default. The shared pinned-chart
helper accepts narrowly scoped, reviewed maintenance authorization; a pin edit
alone is not authorization. Credential imports retain their separate immutable-value
and persistent-data guards.

1. Record the source version/profile, existing non-secret Helm values and resource
   ownership, original credential sources, claims/PVs, CA fingerprints and node/disk
   identities. Keep sensitive output private; do not dump Secrets.
2. Verify independent [snapshot/token and application backups](backup-and-recovery.md)
   and an isolated restore path. Define interruption, target acceptance and recovery;
   do not assume binary downgrade or old database restore is safe after writes/schema changes.
3. Read target release notes/support matrices and verify downloaded assets against
   authoritative checksums. Review image pins/digests. Keep changes in a branch.
4. For RKE2, recheck Kubernetes compatibility with Rancher/cert-manager, bundled
   Multus/Traefik schemas, CA validity/SANs, Helm 3, AppArmor workaround and V2
   requirements. For applications, render exact target charts with reviewed values,
   compare manifests, Secret references, policies, retained storage and PostgreSQL
   post-rendering. Do not inject secrets into rendered review artifacts.
5. Run the relevant [offline checks](development.md). Validate target runtime behavior
   in isolation, then obtain approval for the exact live window and any necessary
   release-value migration. Do not bypass a refusing installer with ad hoc Helm commands.
6. Apply only the approved scope. Keep quorum, serial node health and single DHCP
   ownership; wait for replication/SYSVOL and application health before advancing.
7. Check exact versions, TLS serving fingerprints, authenticated client paths,
   original claims/credentials, metrics and cleanup. Record observations, then
   perform an approved zero-change rerun and update the recovery baseline.

### Exact chart maintenance authorization

For an installer using [install-pinned-chart.yml](../tasks/install-pinned-chart.yml),
supply a protected extra-vars file containing exactly these eight descriptor fields:

```yaml
chart_maintenance:
  namespace: postgres
  release: postgresql
  source_chart: postgresql-REPLACE_WITH_INSTALLED_VERSION
  source_revision: 3
  source_values_sha256: REPLACE_WITH_CANONICAL_SOURCE_VALUES_HASH
  target_chart: postgresql-REPLACE_WITH_REVIEWED_TARGET_VERSION
  target_chart_sha256: REPLACE_WITH_PINNED_TARGET_ARCHIVE_HASH
  target_values_sha256: REPLACE_WITH_CANONICAL_TARGET_VALUES_HASH
```

The example is deliberately invalid until replaced with observed/reviewed values.
Do not reuse the example revision. Read the source using `helm list --all` and
`helm get values --output=json` for the exact namespace/release on the initial
server, using its protected kubeconfig. Hash **user values**, not `--all` computed
chart defaults. The target values must match the installer's exact resolved
`chart_values`, including image pins and reloader annotations. Obtain those from
an isolated, reviewed rendering, not by running an unapproved live installer.
Do not override `chart_values` merely to make an authorization pass.

Both values hashes use SHA-256 of UTF-8 canonical JSON: keys sorted, no separator
whitespace, default ASCII escaping. For example, for an existing protected JSON
or YAML values file:

```bash
.venv/bin/python - reviewed-target-values.yaml <<'PY'
import hashlib
import json
import sys
import yaml

with open(sys.argv[1], encoding="utf-8") as source:
    values = yaml.safe_load(source)
encoded = json.dumps(values, sort_keys=True, separators=(",", ":")).encode("utf-8")
print(hashlib.sha256(encoded).hexdigest())
PY
```

The archive hash must equal the reviewed target pin. Store only the descriptor
in the maintenance file; keep any sensitive review output private. After all
preceding approval/backup gates, apply **one component**, for example:

```bash
.venv/bin/ansible-playbook -i inventory/lab.yml \
  playbooks/30-install-postgresql.yml -e @reviewed-postgresql-maintenance.yml \
  --ask-vault-pass --ask-become-pass
```

The [maintenance guard](../tasks/require-chart-maintenance.yml) requires one deployed
source release, exact namespace/name/chart/revision and source values, and exact
target chart/archive/values. It refuses downgrades and pending/failed sources, then
rechecks source metadata and values immediately before applying. Version-only
changes invoke Helm even when values are unchanged. Do not run concurrent
maintenance: the recheck is not a cluster-wide lock.

Authorized maintenance uses Helm `--atomic`. A failed rollout can restore
**Helm-managed manifests**, not database schema, data, external Secrets,
pre-install task effects or separately managed NetworkPolicies. It does not
prove the target binary is reversible after application migrations. The existing
explicit same-version/same-values failed-release retry remains a distinct workflow.
After successful maintenance, remove the descriptor for an ordinary unchanged
rerun: the old source revision is intentionally stale.

Published v0.6.1 migration, broader application upgrade/rotation recovery and physical
failure/restore acceptance remain [roadmap work](../ROADMAP.md), not completed
features. Rancher's lifecycle is tracked in
[issue #8](https://github.com/GMouzourou/Ubuntu-Lab/issues/8).

## Destructive teardown

[99-teardown-domain-in-a-box.yml](../playbooks/99-teardown-domain-in-a-box.yml)
is a separate, realm-confirmed operation. After backup, cutover and explicit
approval, replace the placeholder with the **actual uppercase realm**:

```bash
.venv/bin/ansible-playbook playbooks/99-teardown-domain-in-a-box.yml \
  -e dib_teardown_confirm=REPLACE_WITH_ACTUAL_REALM --ask-become-pass
```

It removes secondary then primary, the owned namespace and its volumes,
credentials, SYSVOL keys/certificates, cached values and Stork database state.
Joined clients need to be rejoined. Explicit Vault values remain, but machine
credentials held only in deleted Secrets are lost. This is domain replacement,
not recovery. Stop Kea before returning DHCP to another server.

There is no unattended full-cluster teardown/formatting procedure here.
RKE2 reset/uninstall and physical disk cleanup need separate exact scopes,
recoverable backups and approval.
