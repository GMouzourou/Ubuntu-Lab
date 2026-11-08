# Ubuntu-Lab roadmap

Ubuntu-Lab provides a three-node blueprint with measured development acceptance,
not a production-readiness or automatic-recovery guarantee.
[The manual](docs/README.md) owns reusable instructions; [history](docs/history.md)
owns dated observations and original-notes reconciliation.

## Completed foundations

- Stage-prefixed playbooks, tagged orchestration, shared defaults and centralized
  artifact pins with preserved inventory override precedence.
- Existing-credential preservation, safe initial machine generation and
  consolidated encrypted Vault loading.
- Shared namespace, Secret-encryption and Certificate guards; secret-output and
  local-privilege regression checks.
- Pinned offline tests/lint/ShellCheck and read-only CI configuration.
- A promotional homepage and separate prerequisite, inventory, PKI, component,
  maintenance, recovery and troubleshooting manual.
- Application-scoped Gitea/PostgreSQL/Valkey traffic policies and pinned-chart
  security contexts, with ownership/selector guards, isolated runtime checks
  and sequential live application acceptance.
- Exact eight-field chart-maintenance authorization, source revalidation,
  version-only upgrades and real Helm failure/manifest-rollback acceptance,
  retaining fixture PVC/PV/data.
- A bounded coordinated Gitea database/cache/LDAP search-credential procedure,
  tested with encrypted custody, an interrupted-operation recovery and subsequent
  complete transition in isolation.
- DIB's explicit non-privileged capability profile, compatibility opt-in and
  optional pod-network policy, released upstream in v0.6.1.
- Verified published v0.6.1 controller and ExternalDNS bridge chart checksums
  and matching image tags in the default release profiles; no live upgrade.

The latest implementation gate passed 116 tests and 31 syntax checks plus lint
and rendered ShellCheck. Isolated Compose and clean kind/Multus acceptance passed
all 31 Kubernetes service checks and the additional TLS/callback/restart/liveness
checks. Enforced allowed/denied policy paths and pinned Gitea read-only startup
were also verified. The full pinned application fixture passed TLS/LDAP/local
recovery, repository/metrics and twelve enforced allow/deny checks. Live hardening
retained all 35 original credential/TLS Secret identities and hashes and five
application claim/PV identities; all three ordinary installers reran with zero
changes. Kubernetes empty-rule normalization is modeled by the policy guard tests,
and the real deny-all policy no longer churns its generation.

Serial live PostgreSQL, Valkey and named-Gitea ingress leaf renewal retained the
CA, signing Secret and tracked workload/restart identities. Disposable automatic
renewal and staged CA trust overlap/rollback also passed. These scoped results do
not prove arbitrary application upgrades, all credential interruption points,
production CA rotation, application trust reload or protected disaster recovery.

## Remaining work and acceptance gates

| Area | Next outcome | Boundary |
| --- | --- | --- |
| Multi-controller hardening acceptance | Apply published DIB v0.6.1 hardening, then recheck HA/SYSVOL/recovery | Earlier development-profile health is not live acceptance of the new published defaults |
| Published release migration | Review installed development overrides and migrate explicitly to the verified v0.6.1 pins; optionally simplify compatible peer/release-derived values | Release assets and checksums are available; existing Helm-values migration and live maintenance remain separate approval gates |
| Upgrade and credential lifecycle | Extend [tested scoped maintenance](docs/operations.md#exact-chart-maintenance-authorization) to reviewed per-component version/schema and credential transitions | Selected Gitea interruption/recovery passed only in isolation; original live Rancher local recovery login passes, but Rancher rotation remains [#8](https://github.com/GMouzourou/Ubuntu-Lab/issues/8) |
| Windows/GPO | Real client join/logon/policy and primary-outage acceptance | Suitable licensed/evaluation media and operator access; [DIB #37](https://github.com/GMouzourou/Domain-In-A-Box/issues/37) |
| Protected recovery | Select encrypted off-cluster destination/retention; back up full recovery set and restore in isolation | Operator custody decision; [#7](https://github.com/GMouzourou/Ubuntu-Lab/issues/7) |
| Physical resilience | Confirmed host-fenced DHCP takeover, quorum/VIP, safe drain, disk/crash and cold-start acceptance | New host-power-off rehearsal explicitly operator-deferred; Pod absence is not fencing; replication is not backup |
| TLS lifecycle | Reviewed controller leaf maintenance, application trust reload and production CA/trust rotation | Live backend/named-ingress renewal and disposable timed renewal/overlap/rollback passed; no production CA rotation or revocation claim |
| Monitoring and clients | External alert delivery and client DNS/public-CA trust; close monitoring gaps | Loopback control-plane jobs disabled; internal scrape hops not all encrypted |
| DNS authority | Preserve exact ownership and verify any tighter server-side delegation | Bridge policy is not AD credential least privilege or namespace tenant isolation |

## Guide improvements carried forward

The manual now has one deployment order, an explicit Intel-only hardware scope,
required/optional/derived inventory references, a network/custody checklist,
macvlan rationale and upgrade review gates. Lab-specific addresses, timestamps
and development image tags belong only in history.

Further implementation opportunities remain deliberately unclaimed:

- Support AMD/ARM only after host/IOMMU/kernel and V2 runtime validation.
- Extend the tested exact chart-maintenance and selected credential-recovery
  workflows to additional components and real version/schema transitions,
  rather than ad hoc Helm overrides.
- Review a general upgrade/lifecycle tracking issue when publishing this work;
  Rancher-specific recovery already has issue #8.
- Consider explicit teardown backup/cutover attestations: today's realm and
  ownership guards do not prove recoverability or that another DHCP server is stopped.
- Add protected backup scheduling and meaningful external alerts, with restore
  and notification tests, not just configuration examples.
- Pilot Linkerd only if requested, with a reviewed identity hierarchy and workload
  scope; the current workload CA cannot issue another subordinate CA.

Product-release/DIB changes stay upstream. No pushes, releases, live maintenance,
Vault migration or destructive operations follow automatically from this roadmap.
