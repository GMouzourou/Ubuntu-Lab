# Monitoring and dashboards

[50-install-monitoring.yml](../../playbooks/50-install-monitoring.yml) deploys
kube-prometheus-stack after Gitea so its original scrape token exists.
Supply only the initial human Grafana password through
[encrypted custody](../credentials.md); preserve existing machine credentials.

## Coverage

Prometheus scrapes node/workload, Longhorn, cert-manager, PostgreSQL, Valkey,
Gitea and both controllers' BIND/Kea metrics.

Grafana has the authenticated **Ubuntu-Lab overview** plus six authored/versioned
dashboards: Longhorn, PostgreSQL, Valkey, Gitea, BIND and Kea. Open the overview at
`https://grafana.<lab_dns_suffix>/d/ubuntu-lab-overview/ubuntu-lab-overview`,
replacing the suffix. Owned ConfigMaps are loaded by a namespace-scoped sidecar.
Anonymous access, embedding as a public dashboard and self-registration are not
part of the setup.

Panels distinguish readiness, successful scrapes, connectivity and storage
robustness. Missing series remain **No data**, not a healthy zero. Controller
metrics do not prove AD replication, SYSVOL integrity, DHCP ownership or every
supervised service's health.

## Storage and credentials

- Prometheus: 14-day / 7 GB retention on a 10 GiB Longhorn claim.
  WAL/overhead consume additional space; monitor actual usage.
- Grafana: retained 2 GiB claim, same-namespace CA-issued certificate and `admin`
  login from the original credential source.
- PostgreSQL metrics: dedicated `pg_monitor` identity, not an application/admin
  login; exporter validates database TLS.
- Valkey metrics: separate inspection-only ACL without application writes;
  exporter validates localhost TLS.
- Gitea metrics: bearer token held in separate Gitea and Prometheus Secrets.

Exporter ports are limited to the selected Prometheus pods. Internal scrape
hops use HTTP: bearer authentication does not encrypt Gitea's token on that hop.
Treat metrics, query/client information and scrape credentials as sensitive.

## Alerting and acceptance limits

Certificate alerts detect Not Ready for five minutes or less than 14 days of
validity for 15 minutes. They do not prove a process has loaded its renewed leaf.
See [certificate operations](../operations.md#backend-certificate-renewal).

RKE2 etcd/controller-manager/scheduler endpoints are loopback-only; their scrape
jobs and associated rules are disabled. **Alertmanager has no external receiver**:
alerts do not notify an off-cluster operator. Configure and test delivery before
depending on unattended operation.

Prometheus access to Longhorn TCP 9500 also reaches its management API.
Network restrictions are not application-layer authorization.

Historical dashboard persistence/query and authentication tests are in
[history](../history.md). After approved changes, verify targets and panel queries,
not just dashboard presence. Preserve missing-data semantics and test external
notification and protected restoration separately.
