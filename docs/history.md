# Development history

This is the archived deployment plan and acceptance evidence through 2026-11-15,
not an installation guide or a fresh inspection of the cluster. Older sections
retain their original statuses and limitations; the v0.6.0 acceptance section
below supersedes the earlier v0.5.1 observations. Historical address changes,
development-only custody exceptions and backup waivers are **not instructions
to repeat**.

Use the [manual](README.md) for deployment, the [roadmap](../ROADMAP.md) for
remaining work and the [version pins](../inventory/group_vars/all/versions.yml)
for default artifacts. Subsequent offline review work is recorded at the end.

## Archived home lab deployment plan

The three-node Ubuntu/RKE2 lab uses two controllers: primary on node1 at `.8`, secondary on node2 at `.9`, Stork at `.10`, and Kea hot-standby. Published defaults remain pinned to v0.5.1; the live deployment now tests unreleased v0.6.0 with explicit local artifact overrides. Directory services are replicated; SYSVOL edits wait for the primary; DHCP takeover and permanent primary loss remain manual. Do not put credentials, private keys, or cluster tokens in this repository.

## Current v0.6.0 Development Acceptance

This section supersedes the historical v0.5.1 limitations and "not deployed" statuses below.
The operator approved the live upgrade and removal of the cumulative DHCP takeover gate.
Publication, commits, issue comments, tags and release changes are not approved.

- Both controllers and Stork run `0.6.0-development-80360d05`; bridge runs
  `0.6.0-development-80360d05.2`, sideloaded on all three nodes.
- Core chart SHA-256: `e9d52b529c6912b5c5a7b45e69e584c9d9ec3bfb5f0008fd93f8ee9a3774a998`.
  Bridge chart SHA-256: `7d33bd165efbd94d131e1f057b1ad6cba617d4ee6d957343aa8237032a760693`.
  These identify local development artifacts, not published release assets.
- Offline controller-volume archives were verified before the ordered upgrade.
  Both original Longhorn PVs remain unchanged. These archives are not off-cluster
  disaster backups and must not overwrite subsequently changed AD databases or leases.
- Domain validation passes on all three nodes. The DNS-server list is normalized
  and version-aware; the cumulative unsent counter is diagnostic, not a takeover gate.
- Two-machine Stork acceptance passes for same-node and cross-node callbacks,
  AD-backed HTTPS login, live BIND/Kea state and wrong-root/hostname rejection.
- Real-LAN Ubuntu DHCP learns `.8,.9`, obtains `.101` from the primary, and creates
  owned A/PTR records. Verified LDAPS/GSSAPI and encrypted LDAP pass without
  weakening Samba authentication. Verified `adcli --use-ldaps` join/testjoin,
  machine-keytab Kerberos, ticket renewal, SYSVOL, SSSD/NSS and online PAM
  authentication/account checks pass; wrong passwords are rejected.
- The non-systemd container needed its systemd-resolved DHCP hooks disabled.
  SSSD uses the actual machine SAM identity for LDAP SASL and a 60-second
  authentication timeout to allow DNS/controller failover. Its Kerberos child
  also needs `DAC_READ_SEARCH` to validate tickets against the root-only keytab;
  the disposable client was recreated with the required capabilities rather than
  making the keytab world-readable or disabling ticket validation. These are
  disposable client settings, not changes to host resolvers or Samba policy.
- ExternalDNS preparation and installation are implemented. Dedicated encrypted
  credentials, trusted CA, exact MetalLB target CIDRs and stable ownership are used.
  The failed initial Helm install was explicitly reconciled after fixing protected
  Ingress filtering; subsequent install reports zero changes. Existing `git`,
  `grafana` and `rancher` records are not adopted.
- Two repeated real primary-controller outages now pass: standby offers no lease
  before explicit takeover; `.9` serves the same client address after takeover;
  DHCP-learned DNS remains usable; verified LDAPS machine trust, online PAM,
  Kerberos authentication/renewal and secondary SYSVOL reads work while the
  primary Pod is genuinely absent. Secondary scope is withdrawn before primary
  restoration, and `.8` resumes serving the same address. Both final active-lease
  ownership snapshots match with no duplicate ownership for the test client.
  The live cumulative counter stayed zero; positive-counter behavior is covered
  by local regression tests, not claimed as exercised in this live run.
- Live official ExternalDNS A/TXT create, update and delete pass, including updates
  and deletion while the primary is fenced. Protected manual records stay unchanged.
  The corrected full isolated acceptance also passes. Its raw Samba fixture now
  uses a five-second periodic replication fallback within its 180-second deadline;
  production timing and DNS assertions are unchanged.
- All disposable AD objects, client Pod/NAD/trust ConfigMap/state Secret and owned
  DHCP/bridge DNS records were removed and verified on both controllers. One
  aborted client's last lease came from the now-withdrawn secondary, so it was
  reacquired and released through the recovered primary before removing the old
  identity; no manual DNS adoption/deletion or unrelated lease removal was used.
- Remaining gates are hosted CI/publication approval, Windows/GPO and separately
  approved physical/disaster recovery. Historical NAT-only evidence remains
  distinct from the now-passing real-LAN controller-outage checks.

The sections below preserve earlier decisions and evidence. Use the
[release-profile boundary](operations.md#release-profiles) before operating the
development deployment; this archive does not authorize a live apply.

## 1. Baseline and Requirements

- [ ] Start with three fresh minimal Ubuntu Server 26.04 LTS installations. Each must have a unique hostname of at most 15 characters, a suitable DNS suffix, a static IP and subnet mask on the same LAN, a gateway, working internet access, and SSH access with sudo from the Ansible control machine.
- [ ] Verify host time synchronization and bootstrap DNS independent of Domain-In-A-Box, including during cold start and recovery. Bootstrap DNS does not need records for the three hostnames; Ansible connects using their static IPs.
- [ ] Confirm the proposed static plan from the notes: LAN `192.168.2.0/24`; physical NIC addresses node1 `.1`, node2 `.3`, node3 `.5`; host macvlan shim addresses node1 `.2`, node2 `.4`, node3 `.6`; API VIP `.7`; Domain-In-A-Box primary `.8`, secondary `.9` and Stork `.10` (the workstation released `.9` on 2026-11-15); MetalLB `.50-.99`; Kea DHCP `.100-.199`; gateway `.254`.
- [ ] Treat Domain-In-A-Box/Kea as the only DHCP server on the target LAN. Disable router DHCP before enabling Kea; for rollback, stop Kea before re-enabling router DHCP. Never run both at once.
- [x] Check every proposed static address against router reservations and physical devices. The operator confirmed that the router's DHCP service is disabled and that no router range or reservation overlaps the lab's static addresses, MetalLB pool or Kea pool.
- [ ] Create per-node hardware inventory: hostname, RKE2 address, primary NIC interface name and MAC, NIC role/link, CPU/RAM, boot disk, and each Longhorn disk's stable device path or PCI ID, type, and capacity.
- [ ] Provide one dedicated NVMe drive per server for Longhorn V2 block storage, separate from the OS drive. Assume all data on each selected drive will be destroyed; back up anything needed before provisioning.
- [ ] Record each host's macvlan shim address separately from its physical NIC address and the controller and Stork addresses; do not calculate the shim address from the NIC address during provisioning.
- [ ] Record firmware/IOMMU support, disk/controller mode, and which host/NIC/switch path each device uses; do not assume interface or disk names are identical across PCs.
- [ ] Pin and compatibility-check Ubuntu 26.04, RKE2, Helm, MetalLB, Longhorn, cert-manager, Traefik, and application chart/image versions before installation.
- [ ] Decide which host provides bootstrap DNS/NTP when Domain-In-A-Box is unavailable, including a full-cluster cold start.
- [ ] Define recovery/restore expectations for the controllers and cluster, plus a manual DHCP/DNS cutover and mutually exclusive router-DHCP rollback procedure.

**Inventory contract:** Users supply the per-node NIC, disk, and static-IP facts above up front. The playbooks must not infer the primary interface by its name, derive IPs by arithmetic, or assume a disk identifier is shared between hosts. Keep the remaining cluster choices opinionated and version-pinned, with user overrides in one documented variables file.

**Host-to-pod macvlan path:** The host shim exists so host-level services can reach the Domain-In-A-Box controllers at `.8`/`.9` and Stork at `.10`. The shim script also removes stale shim `/32` routes for addresses no longer in the inventory. For each node, create `macvlan-host` on the configured primary NIC, assign that node's explicit shim IP with `noprefixroute`, add direct host routes to each of those `/32` addresses through the shim in both the main and policy tables, and configure the source rule plus table-100 default route via the LAN gateway (`onlink` permits gateway resolution without a connected shim subnet route). Remove only a matching legacy kernel-connected shim subnet route from the main table. Node-to-node LAN traffic must use the physical interface and primary IP, not the shim address: etcd peer TLS checks the source identity. Keep the shim address distinct from both the node's primary address and the controller and Stork addresses.

**Exit criteria:** Inventory and address plan are verified against the actual hardware and LAN; the sole-DHCP-server cutover, versions, dependencies, and the per-service outage behaviour of the two-controller topology are written down.

## 2. Domain-In-A-Box Releases

- [x] Work from the Domain-In-A-Box repository and inspect the v0.4.1 release, chart, and image tags.
- [x] Align chart application metadata with the actual application release.
- [x] Replace mutable `latest` image defaults with verified, compatible version tags.
- [x] Superseded by v0.5.1: the lab values for both controllers (LAN interface, addresses, realm, DHCP pool and HA peers, forwarders, storage, credentials, SYSVOL keys and the Stork attachment) are in `vars/domain-in-a-box.yml`.
- [x] Run Helm lint and render checks with default and CI values.
- [x] Domain-In-A-Box CI runs Docker and kind/Multus Kubernetes integration suites on every release; kind does not test physical RKE2 failover or LAN DHCP behaviour, so this lab remains the hardware acceptance environment.
- [x] Record the exact chart/image references and lab-specific values in this repository without copying secrets: release v0.5.1, chart asset SHA-256 pinned in `vars/domain-in-a-box.yml`, images defaulting to the matching `0.5.1` tags.
- [x] Publish chart correction v0.4.1 without implying multi-controller support.

Release v0.4.1 contains chart version `0.2.1` with `appVersion: 0.4.0` and core/Stork image tags `0.4.0`. Helm lint and default/CI-value renders passed. The kind/Multus integration run was stopped during image builds; it did not validate a deployed application.

**Historical application-stage pause (2026-11-13, resolved):** The operator will address [custom-CA chart support, issue #33](https://github.com/GMouzourou/Domain-In-A-Box/issues/33) and [internal Stork server-to-agent networking, issue #34](https://github.com/GMouzourou/Domain-In-A-Box/issues/34) in a separate chat before resuming deployment. The images support custom TLS assets, but chart `0.2.1` does not expose the necessary mounts, trust and HTTPS settings; its default Stork configuration skips LDAP certificate verification. The current agent binds/registers its LAN-derived address. Investigate internal Kubernetes connectivity rather than assuming a second Stork LAN IP is inherently required. The approved `.9` inventory value is provisional pending that decision (it was later moved to `.11`; see §3). No Domain-In-A-Box controller or Kea server had been started at that point. Both issues were fixed and released in v0.5.0, which also delivered multi-controller support from [issue #32](https://github.com/GMouzourou/Domain-In-A-Box/issues/32).

**v0.5.0 and v0.5.1 (2026-11-14):** v0.5.0 added custom-CA TLS, internal Stork server-to-agent networking, multi-controller replication with a single SYSVOL writer, and Kea DHCP HA with manual takeover. Its chart, app and image versions now all equal the project `VERSION`. Reviewing it for this lab found that a Stork server with a fixed LAN attachment used the default `RollingUpdate` strategy, so a rollout could briefly run two pods claiming `.10`. v0.5.1 ([PR #49](https://github.com/GMouzourou/Domain-In-A-Box/pull/49)) switches that Deployment to `Recreate` and is the version deployed here. The chart is published as a release asset and pinned by SHA-256.

The operator approved generating unique development credentials into ignored `inventory/application-vault.yml`; the encrypted file is mode `0600`, and no credential values were displayed. Preserve this Vault. PostgreSQL preparation uses HelmForge chart `2.2.0`, official image `18.7-trixie`, an internal Service, workload-CA TLS with `verify-full`, and a retained 20 GiB Longhorn claim. The first Helm install timed out after 15 minutes because Ubuntu's stacked containerd AppArmor profile denied PostgreSQL same-container `SIGURG`/`SIGTERM` signals; the database clients consequently stalled during authentication. This matched [containerd issue #14485](https://github.com/containerd/containerd/issues/14485). `playbooks/20-configure-containerd-apparmor.yml` installs a local profile with only the exact stacked same-container signal/ptrace peers, keeps AppArmor enforcing and `kernel.apparmor_restrict_unprivileged_unconfined=1`, and reloads without restarting RKE2. The workaround was applied to all three servers and validated by PostgreSQL crash recovery, authenticated `verify-full` TLS SQL, a Ready Service endpoint, and a zero-change rerun. The failed Helm release was recovered at the same chart version with unchanged values; the existing Vault, Secret, and Bound claim were preserved. PostgreSQL is now deployed at revision 2. This is a lab workaround pending an upstream supported runtime fix; recheck containerd issue #14485 / PR #14487 before future runtime upgrades. Do not skip TLS verification, regenerate credentials, or discard the claim.

**Exit criteria:** A fresh chart render is reproducible and deploys the multi-controller topology documented by the project.

## 3. Multi-Controller Domain-In-A-Box

**Topology:** primary `dib-primary` pinned to node1 at `.8`; secondary `dib-secondary` pinned to node2 at `.9`; Stork server at `.10` on any node through the `dib-stork-macvlan` attachment; node3 carries storage replicas and the control plane but no controller. Both controllers serve DNS, Kerberos and LDAP. Only the primary writes SYSVOL; the secondary pulls it over SSH with the lab-generated key pair and its share is read-only. Kea runs on both controllers in hot-standby, with the primary serving and the secondary taking over only by an operator command. The RKE2 nodes are disposable, so the domain can be destroyed and rebuilt from the playbooks and Vault.

**Historical address change (2026-11-14):** the first deployment put the secondary at `.9`, but the operator's development PC already held static `.9` and `.19`. The secondary's join was unreliable and its ports were unreachable. The secondary moved to `.11`. Kea HA peer addresses are written only when a controller is first provisioned, so the primary crash-looped after the change ([Domain-In-A-Box #52](https://github.com/GMouzourou/Domain-In-A-Box/issues/52)); the domain was torn down and redeployed fresh.

**Return to `.9` (2026-11-15):** the operator removed the workstation's `.9`; three LAN ARP probes found no claims. This time the existing domain was preserved. Both controllers were scaled to zero, and their existing PVCs were mounted by temporary jobs on their pinned nodes. Each job saved an offline tar archive (with ACLs and xattrs) under the volume's protected `.ubuntu-lab-ip-migration-20261115/controller-data.tar.gz` before making any changes. Both persisted Kea HA standby URLs were changed to `.9`; the secondary's BIND listener, Chrony bind address, saved Samba DNS forwarder and DHCP DNS option were changed too. Directory-file hashes were identical before and after the offline edits. The secondary's certificate was reissued for `.9`, node shim routes were replaced, and both Helm releases were upgraded without replacing claims or credentials. AD DNS A records (controller, domain, DomainDnsZones, ForestDnsZones and global catalog) were reconciled to `.9`; its PTR was added and the old `.11` PTR removed. All five directory partitions were explicitly replicated in both directions after correcting DNS. The secondary was restarted to load its corrected DHCP DNS option; scheduled replication recovered cleanly afterward. Validation passes on all three nodes and checks the actual LAN addresses, exact controller A records and advertised DHCP DNS addresses; trusted LDAPS verifies the `.9` IP SAN from every node. Prepare/install reruns report zero changes; all 49 unit tests pass, and a negative validation run rejects the obsolete `.11` inventory address. The backups remain on the controller volumes, not as off-cluster disaster-recovery backups. For a network rollback, restore only configuration files with both controllers stopped and coordinate inventory, certificates and DNS; never overwrite live AD databases or leases with these old copies. This was a one-off lab migration, not an automatic address-change feature in DIB v0.5.1.

**Consequences accepted for this lab (from the release's service table):**

| Event | Directory, DNS, Kerberos | SYSVOL / Group Policy | DHCP | Operator action |
|---|---|---|---|---|
| Secondary or node2 down | Primary serves everything | Unaffected | Unaffected | None; the secondary resyncs when it returns |
| Primary or node1 down | Secondary serves logons and DNS | Edits blocked until the primary returns; clients keep the last copy | Existing leases run to expiry; no renewals or new leases | Optional `dhcp-ha takeover --confirm-primary-off` after confirming node1 is **powered off**; `resume` before it returns |
| Stork pod moves | Unaffected | Unaffected | Unaffected | None; `Recreate` releases `.10` first |
| node1 lost permanently | Secondary continues | Read-only until rebuilt | As above | Follow the release's permanent-loss procedure, or tear down and rebuild the domain |

- [x] Add inventory fields `dib_primary_ip`, `dib_secondary_ip`, `dib_stork_ip`, `dib_primary_node`, `dib_secondary_node`; preflight rejects duplicates, range overlaps and an unknown or shared controller node.
- [x] Extend each host shim with `/32` routes to `.8`, `.9` and `.10` in the main and policy tables.
- [x] Add `playbooks/40-prepare-domain-in-a-box.yml`, `playbooks/40-install-domain-in-a-box.yml`, `playbooks/90-validate-domain-in-a-box.yml` and `playbooks/99-teardown-domain-in-a-box.yml`, with shared values in `vars/domain-in-a-box.yml`.
- [x] Fix the Stork rollout overlap upstream and release v0.5.1.
- [x] Deploy from a clean namespace, rerun prepare/install with zero changes, and pass validation. Fresh deploy (2026-11-14): both controllers and Stork Ready first time; prepare and install reruns report `changed=0`; validation passes on all nodes, including DHCP HA `hot-standby` (primary scopes `[dib-primary]`, secondary `[]`, no unsent updates) and SYSVOL sync without errors.
- [x] Validate DHCP HA end to end with a disposable LAN client (BusyBox `udhcpc` on a macvlan attachment on node3; these outage tests used the secondary's historical `.11` address). Leases come from `.8` in `.100`–`.199` with router `.254`, DNS `.8`, domain `domain.home.arpa` and 7200 s lifetime, and replicate to the secondary. With the primary scaled to 0, the secondary reached `partner-down` in ~55 s and issued no leases; `takeover` without confirmation was refused; `takeover --confirm-primary-off` served a lease from `.11` (DNS `.11`). `resume --confirm-primary-dhcp-stopped` withdrew it; the restarted primary was back in `hot-standby` within 36 s and renewed the same address; the lease exists on both controllers. Results are on [Domain-In-A-Box #43](https://github.com/GMouzourou/Domain-In-A-Box/issues/43#issuecomment-6886453414).
  - **Second takeover is blocked:** the secondary's Kea `unsent-update-count` is cumulative and stays at 1 after a takeover/resume cycle, so the next `takeover` is refused until its Kea restarts (or `--accept-unsent-updates` is used) — [Domain-In-A-Box #51](https://github.com/GMouzourou/Domain-In-A-Box/issues/51).
  - **DDNS does not work:** no A or PTR records are created. Causes: ticket-cache ownership, Kea log directory permissions, no qualifying suffix for hostname-only clients, and an MIT-krb5 Kea versus Heimdal Samba GSS-TSIG incompatibility — [Domain-In-A-Box #50](https://github.com/GMouzourou/Domain-In-A-Box/issues/50). Clients that need DNS names must be registered manually until it is fixed.
- [x] Validate controller pod restarts and controller-node reboots against the table above, including that `.10` is never claimed twice. Primary pod deletion: DNS, LDAP and Kerberos stayed up on `.11`; DHCP back in 24 s. node1 reboot: `.11` and the API VIP stayed up; DHCP back at 244 s; full validation passed at ~5 min. node2 reboot: primary unaffected; secondary `hot-standby` and Stork reachable at 249 s. Stork restart: one pod throughout and a single MAC for `.10` seen by every node and a LAN host. SYSVOL sync logged one failed run while the primary was down, kept the last tree, then reported current; `drs showrepl` is `[ALL GOOD]` on both.
  - The first node2 reboot exposed a platform fault: RKE2's Multus deleted `00-multus.conf` on shutdown (`cleanupConfigOnExit: true`), and Stork's sandbox was recreated with only Canal, so `.10` disappeared until the pod was deleted. `playbooks/20-bootstrap-rke2.yml` now installs an `rke2-multus` HelmChartConfig that keeps the config, and `playbooks/90-validate-multus.yml` checks it. A repeat reboot recovered without intervention.
- [ ] Complete Windows and Ubuntu client acceptance (join, logon, Group Policy, SYSVOL read during a real primary outage). A disposable Ubuntu 26.04 QEMU/KVM guest joined with encrypted LDAP/SASL, passed machine trust, SSSD/NSS, PAM, Kerberos and read-only SYSVOL checks, and repeated them with only its route to the primary blocked. It used NAT and explicitly configured both DNS servers, so this is not a LAN DHCP or controller-outage test. The test OU, accounts, machine and VM were removed; see [Domain-In-A-Box #37](https://github.com/GMouzourou/Domain-In-A-Box/issues/37#issuecomment-6887530916). GSSAPI binds over verified LDAPS failed against both controllers, while verified simple LDAPS binds succeeded ([#53](https://github.com/GMouzourou/Domain-In-A-Box/issues/53)). Windows evaluation media requires operator registration/sign-in; Windows, GPO edits, ticket renewal and real outage behavior remain untested.

**Not claimed:** DHCP-driven DNS registration (DDNS, [#50](https://github.com/GMouzourou/Domain-In-A-Box/issues/50)), automatic DHCP failover, automatic FSMO or SYSVOL-writer transfer, or recovery of a controller from a Longhorn snapshot. The release documents these as manual or unsupported.

**Exit criteria:** Both controllers pass validation and the outage tests above, with observed results recorded here.

## 4. Version Compatibility Review (2026-11-12)

This is a current stable-version snapshot, not a claim that the full stack has been integration-tested. The selected Kubernetes line is RKE2 v1.36.6+rke2r1 (Kubernetes v1.36.6): although RKE2 v1.37.2 is newer, Rancher 2.15.3's chart excludes Kubernetes 1.37 and cert-manager 1.21's tested range currently ends at 1.36. Keep all charts and images pinned to the pairs below, render them with the selected Helm client, and run the project's deployment checks before installation.

| Component | Stable candidate | Compatibility decision and caveat |
|---|---|---|
| Ubuntu Server | 26.04 LTS | Released April 23, 2026; this is the OS in the inventory and the RKE2 v1.36 support matrix. |
| RKE2 / Kubernetes | `v1.36.6+rke2r1` / `v1.36.6` | Latest compatible line for the planned Rancher and cert-manager versions. Do not select RKE2 1.37 while Rancher 2.15.3 and cert-manager 1.21 are in scope. |
| Helm CLI | `v3.22.1` | Pin Helm 3 for chart operations: Longhorn's installation guide explicitly requires Helm 3. Helm 4.3.1 exists but is not the selected client for this stack. |
| Multus | RKE2-bundled chart `v4.3.118`, image `rancher/hardened-multus-cni:v4.3.1-build20261022` | Tied to RKE2 `v1.36.6+rke2r1`; enabled with `cni: [multus, canal]`. Do not install a second upstream chart. Per-node address-free macvlan link tests passed; LAN IP reachability remains an application-stage gate. |
| HAProxy | Ubuntu package `3.2.25-0ubuntu0.26.04.2` | Candidate reported by `apt-cache policy` on all three nodes; pinned in the load-balancer playbook. |
| Keepalived | Ubuntu package `1:2.3.4-1` | Candidate reported by `apt-cache policy` on all three nodes; pinned in the load-balancer playbook. |
| MetalLB | Chart/app `0.16.2` | Stable chart and controller release; its Kubernetes floor is well below 1.36. |
| Longhorn | Chart/app `1.13.0` | Installed with the V2 engine and approved native NVMe controllers on all three nodes. CPU/kernel/modules, hugepages, IOMMU isolation and OS-disk separation verified. Two replicas per volume (restored to the original design on 2026-11-14). A healthy replicated PVC preserved data across a normal node1-to-node2 detach/remount. Failure recovery and off-cluster restore remain untested. |
| cert-manager | Chart/app `v1.21.3` | Installed from the checksum-pinned official chart, with CRDs retained and two replicas each for controller/webhook/cainjector. Workload CA issuance and trusted ingress passed on Kubernetes 1.36. |
| Traefik | RKE2-bundled chart `40.1.022`, image `v3.7.16-build20261028` | Customize through HelmChartConfig, not a second upstream chart. Verified chart paths are `service.spec.type`, `ports.web.http.redirections.entryPoint`, and `ports.websecure.http.tls.enabled`. |
| Rancher | Chart/app `2.15.3` | Chart requires Kubernetes `<1.37.0-0`, so it fits RKE2 1.36 but not 1.37. |
| ExternalDNS | Chart `1.23.0`, app `0.23.0` | Not deployed. A separate disposable app `0.24.0` GSS-TSIG create-only experiment succeeded, but safe ownership-based update/deletion remains unresolved ([Ubuntu-Lab #6](https://github.com/GMouzourou/Ubuntu-Lab/issues/6)). |
| kube-prometheus-stack | Chart `93.2.2` | Deployed from a checksum-pinned archive; Kubernetes requirement `>=1.25` includes 1.36. Chart-default image tags are not all digest-pinned. |
| Gitea | Chart `12.7.0`, app `1.27.0` | Current stable chart/app pair. Disable chart-bundled database/cache dependencies when using the separately managed PostgreSQL and Valkey services. |
| PostgreSQL | HelmForge chart `2.2.0`; official image `postgres:18.7-trixie` | Use the chart's standalone mode to preserve the existing single-primary design. Chart metadata/defaults still use PostgreSQL 18.6, so override both `image.tag` and `backup.images.postgresql.tag` to the official 18.7 Trixie image, then render/test before installation. This chart is newer and less widely used than Bitnami, and its replication mode does not provide automatic failover; keep that limitation explicit. |
| Valkey | Official Valkey chart `0.12.1`, app/image `9.1.3` | Deployed as one TLS-enabled instance with a digest-pinned image, retained Longhorn claim and AOF; it is not Valkey HA. |
| Domain-In-A-Box | Release `v0.5.1`; chart, app and core/Stork images `0.5.1` | Chart, app and image versions all equal the project `VERSION`. Installed from the release's chart asset, pinned by SHA-256; image tags are left at the chart defaults. Deployed as two controllers with DHCP HA. |

Compatibility sources: [Ubuntu 26.04 release](https://ubuntu.com/blog/canonical-releases-ubuntu-26-04-lts-resolute-raccoon), [RKE2 v1.36 release notes](https://docs.rke2.io/release-notes/v1.36.X), [RKE2 v1.36 support matrix](https://www.suse.com/suse-rke2/support-matrix/all-supported-versions/rke2-v1-36/), [RKE2 HA and fixed registration address](https://docs.rke2.io/install/ha), [Helm releases](https://github.com/helm/helm/releases), [Longhorn 1.13 installation requirements](https://longhorn.io/docs/1.13.0/deploy/install/), [Longhorn V2 hugepage configuration](https://longhorn.io/docs/1.13.0/advanced-resources/v2-data-engine/hugepage-configuration/), [Longhorn Helm installation guide](https://longhorn.io/docs/1.13.0/deploy/install/install-with-helm/), [HAProxy Runtime API `show stat`](https://www.haproxy.com/documentation/haproxy-runtime-api/reference/show-stat/), [MetalLB chart](https://artifacthub.io/packages/helm/metallb/metallb), [cert-manager supported releases](https://cert-manager.io/docs/releases/) and [1.21 release notes](https://cert-manager.io/docs/releases/release-notes/release-notes-1.21/), [Rancher stable chart index](https://releases.rancher.com/server-charts/stable/index.yaml), [ExternalDNS chart changelog](https://kubernetes-sigs.github.io/external-dns/v0.24.0/charts/external-dns/CHANGELOG/), [kube-prometheus-stack chart](https://artifacthub.io/packages/helm/prometheus-community/kube-prometheus-stack/93.2.2), [Gitea chart release](https://gitea.com/gitea/helm-gitea/releases/tag/v12.7.0), [PostgreSQL 18.7 release](https://www.postgresql.org/about/news/postgresql-187-1712-1616-1520-1425-and-19-rc-2-released-3442/), [official PostgreSQL image](https://hub.docker.com/_/postgres), [HelmForge PostgreSQL chart index](https://repo.helmforge.dev/index.yaml) and [operations notes](https://helmforge.dev/docs/charts/postgresql/), [Valkey 9.1.3 release](https://valkey.io/download/releases/v9-1-3/), [official Valkey chart and version index](https://valkey.io/valkey-helm/index.yaml), and [Domain-In-A-Box v0.5.1 release](https://github.com/GMouzourou/Domain-In-A-Box/releases/tag/v0.5.1).

Linkerd appears only in historical notes and is not included in this approved deployment scope. Recheck these version pins immediately before installation because stable releases and chart packaging change independently.

## 5. Lab Infrastructure Automation

- [x] Add an example inventory and a control-machine preflight for required fields and address conflicts; this does not verify live hosts or disk safety.
- [x] On the home-network control machine, install the pinned Ansible dependency using Python 3.13 or newer, populate the Git-ignored `inventory/lab.yml`, run the offline preflight, and pass the read-only host/NVMe checks on all three nodes before any host or disk changes.
- [x] Create Ansible inventory with explicit node names, primary NIC interface/MAC, node IP, host macvlan shim IP and route/policy settings, gateway, disk stable IDs/capacities, VIP, controller/Stork addresses, proxy ports, unique Keepalived priorities, MetalLB pool, and Kea scope; do not derive hardware identity or IPs.
- [x] Implement the host-preparation playbook for prerequisite packages, kernel modules/sysctls, swap policy, Intel IOMMU, Longhorn hugepages, and macvlan shim routes.
- Read-only verification on all three nodes confirmed Ubuntu 26.04.1, `open-iscsi` 2.1.11-3ubuntu3.1 with the `iscsid.service` unit, and Ubuntu's `update-grub`/`grub-mkconfig` sourcing `/etc/default/grub.d/*.cfg`. The playbook's service name and GRUB drop-in path match; sudo requires authentication. These checks did not alter host configuration.
- Host preparation and serial reboot completed on all nodes after correcting missing-table handling and normalizing the output of `ip rule show`. Post-reboot checks confirm the requested kernel flags, 2048 free 2 MiB hugepages per node, isolated NVMe IOMMU groups, active services, loaded modules, sysctls, swap-off state, persistent macvlan routes/source rules, and ordinary outbound routing through the physical NIC. No disks have been configured or modified.
- [x] Implement and apply the pinned three-server RKE2 bootstrap with the API VIP in every server's `tls-san` and a git-ignored Ansible Vault token. All three nodes report `Ready`, with `control-plane,etcd` roles and version `v1.36.6+rke2r1`; authenticated local API readiness passed on every server, and all API certificates match the VIP.
- [ ] Establish one home root CA for both RKE2 and workload TLS, with separate RKE2 and workload intermediate CAs. Keep the root private key offline with encrypted, independent backups; use the RKE2 intermediate only to generate RKE2 component CAs and the workload intermediate for cert-manager. Distribute only the public root certificate to hosts and clients. Document issuance, trust, expiry, rotation, revocation, and recovery. Separate intermediates isolate signing keys, but the shared root remains a common trust anchor; document RKE2's warning about custom private CA trust and lack of certificate revocation lists.
- [x] Add `scripts/create_lab_ca.sh` for offline generation of a 20-year root and separate 15-year RKE2 / 10-year workload intermediates, with encrypted private keys, constrained CA path lengths, and chain verification. Validate with disposable keys; no production CA material has been generated.
- [x] Review and pin the official RKE2 custom-CA example at commit `9980504196ce0cb53c8e04756598d6f8982a5756`, with SHA-256 `0dcbcb95891ee05fdbd81dc3487753bbcf7f3cd290a01667185a809994954887`. Applied `playbooks/20-prepare-rke2-ca.yml` successfully: it generates and verifies component CAs in private control-machine temporary storage, stages only required artifacts on the initial server, and cleans temporary keys. Removed a play-wide local connection override that incorrectly affected remote delegation. A second run validates the staged files with zero changes.
- [x] Complete the one-time development RKE2 rebuild with the custom CA staged before startup, after explicit operator approval and a development-only off-cluster-backup waiver. Removed the old RKE2 binaries/state, preserved host preparation, HAProxy/Keepalived, CA custody, and dedicated NVMEs, then bootstrapped all three servers at the pinned version. All nodes are Ready, all three etcd endpoints are healthy, all five component-CA chains validate on every node, and API/etcd peer certificates validate through the selected root. API VIP SANs, authenticated API proxy readiness, and registration proxy TLS plus `/ping` pass from every node. Fresh deployments stage the CA first and do not require this migration teardown. Workload issuance is verified below; external client trust installation remains outstanding.
- Development pre-migration snapshot (2026-11-13): `pre-custom-ca-node1-1794599007` (17,612,832 bytes), SHA-256 `75ee0e1373d40ebccd2fafb95aac4597084ba1c97a1f3c8a1c26cf659e4ac19b`, was preserved outside uninstall scope at `/root/ubuntu-lab-development-ca/pre-migration-backup/` on node1. The matching configured token and secure server token were preserved in a separate encrypted development Vault in session storage; the user's existing `inventory/rke2-vault.yml` was not replaced. This is not a protected off-cluster backup or a verified restore; the operator waived that prerequisite for the disposable development cluster only. The final guide retains snapshot/token backup, encrypted off-cluster storage, and isolated restore-test requirements.
- Development-only CA exception (2026-11-13): at the operator's explicit request, generated an online development root and separate RKE2/workload intermediates in `/root/ubuntu-lab-development-ca` on node1. Keys are RSA-4096/AES-256-CBC, with independently generated passphrases stored alongside them in root-owned mode-0600 files beneath a mode-0700 directory. This is not offline custody: compromise or loss of node1 compromises or loses both keys and passphrases. Certificate names explicitly include `Development`; do not reuse this hierarchy for the final fresh deployment. Public certificates are in ignored `inventory/pki/`; intermediate PEM values were imported into ignored `inventory/pki-vault.yml` as inline Vault-encrypted values. Development Vault credentials are in protected session storage, separate from the user's existing token Vault password. The root key never left node1's development custody directory and was not staged in RKE2 TLS directories. The final offline-CA procedure is unchanged.
- [x] Add and apply `playbooks/10-configure-ca-trust.yml` to distribute only the public root to Ubuntu host trust stores. All nodes validate API certificates through system trust; a second playbook run makes zero changes. Client trust installation outside the cluster remains outstanding.
- [x] Fix and apply macvlan shim routing so ordinary peer traffic uses the physical NIC/primary IP. All six directed peer routes pass. The original node2 join timed out because traffic used the shim IP and etcd rejected it; after correcting persistent routing and removing only the failed node2 join state, both remaining servers joined successfully. Focused regression assertions cover `noprefixroute`, legacy connected-route removal, and an on-link policy-table gateway.
- [x] Verify RKE2 Kubernetes Secret encryption after rebuild: `rke2 secrets-encrypt status` reports Enabled, AES-CBC, and matching hashes on all three servers.
- [ ] Protect the Secret encryption configuration/key and verify recovery from a snapshot.
- After development is complete, the operator intends to fully format the nodes and exercise the project from fresh installations. Development-only elevated access is not a deployment prerequisite; retain the documented sudo-capable-account workflow. Formatting remains a separate destructive operation requiring explicit approval.
- [x] Keep the Multus CNI configuration across reboots with an `rke2-multus` HelmChartConfig (`cleanupConfigOnExit: false`) written by `playbooks/20-bootstrap-rke2.yml`; otherwise pods recreated after a reboot can start without their macvlan attachment (see §3).
- [x] Enable the pinned RKE2-bundled Multus chart alongside Canal through the shared server config, with serial restarts and a per-node Ready gate. Both DaemonSets report 3/3 Ready. `playbooks/90-validate-multus.yml` passed on all three nodes using per-host explicit NICs and digest-pinned official BusyBox 1.37.0 pods. Empty IPAM allocates no LAN addresses and uses no DHCP. Primary IPv4, secondary link/network-status, node placement, no secondary IP allocation, and default routing through `eth0` passed. Test namespace cleanup passed on success and after an intentional validation failure. Link-only tests do not establish controller `.8`, host-to-pod, Stork, or LAN-client connectivity.
- Post-Multus verification: all three nodes Ready; all three etcd endpoints healthy; component/API/peer certificate chains, system trust, Secret encryption/hash consistency, host services, API VIP readiness, and registration proxy TLS/ping checks pass. The Multus-enabled bootstrap rerun makes zero changes.
- [x] Capture and checksum a post-rebuild baseline before installing add-ons: `baseline-custom-ca-node1-1794600872`, 17,653,792 bytes, under node1's RKE2 snapshot directory; `readyToUse: true`; SHA-256 `dcba6c6782a33a1069b67cf0b27860322d06e35b1eda0a4752f5b7dc656e436e`.
- [ ] Define recurring protected off-cluster snapshot retention and perform an isolated restore test. A snapshot readiness flag and checksum do not establish recoverability; the development waiver does not remove this final-project requirement.
- [x] Install Helm `v3.22.1` on the initial server with `playbooks/20-install-helm.yml`, verifying the official Linux-amd64 archive's pinned SHA-256, installed version, and access to cluster releases through the root-only local kubeconfig. A second run makes zero changes.
- [x] Add shared checksum-pinned Helm chart deployment tasks, initially used by `playbooks/30-install-metallb.yml` and `playbooks/30-install-longhorn.yml`. Both charts pass Helm lint with their values; unexpected release versions/failed releases are rejected, and unchanged releases skip upgrades. Both installers passed zero-change reruns.
- [x] Install MetalLB chart/app `0.16.2` in Layer-2 mode without FRR/BGP. The inventory's `.50-.99` pool is advertised only through the per-node physical NICs. A disposable LoadBalancer service received an in-pool address and returned the expected HTTP content from every node and the control machine; its namespace/resources were removed. Corrected the diagnostic service's mismatched loadBalancerClass and reran the final validation successfully without intervention. This test preceded Traefik's separate workload-TLS exposure below.
- [x] Identify each dedicated NVMe by its user-supplied stable identifier and discover its PCI BDF independently; verify exact capacity, IOMMU isolation, kernel/modules, CPU/SSE4.2, free hugepages and Kubernetes allocatable resources. Each approved disk was 4,096,805,658,624 bytes at BDF `0000:81:00.0`; node1/node2 exposed it initially as `/dev/nvme1n1`, node3 as `/dev/nvme0n1`. These are observations, not shared hardware defaults.
- [x] After the operator's explicit provisioning approval (2026-11-13), enroll only those verified whole-NVMe controllers into Longhorn V2. Rechecked OS/mounted/swap/holder relationships and controller/IOMMU sharing, and refused partitions or signatures rather than wiping automatically. All three raw disks passed unchanged; no physical-disk formatting or wipe command was necessary. Longhorn then initialized/claimed each approved NVMe; all three report native `nvme`, Ready and Schedulable, with the host controllers bound to `vfio-pci`. Root-owned identity/UUID records guard reruns against reinitialization or accidental disk substitution. Provisioning without the explicit approval flag was tested to fail before any changes.
- [x] Use Longhorn `1.13.0` with V2 enabled, V1 disabled, automatic default-disk creation gated off by labels (none permitted), two replicas (StorageClass and `default-replica-count`) with hard node anti-affinity, 100% overprovisioning and a V2 default StorageClass. Manager/CSI/engine-image DaemonSets are 3/3 Ready, all CSI deployments are 3/3 Ready, and management UI remains internal-only. No OS filesystem is enrolled for volume replicas.
- [x] Pass `playbooks/90-validate-longhorn.yml`: a disposable 1 GiB PVC became a healthy V2 volume with two running replicas on distinct approved nodes (originally validated with three; revalidated with two on 2026-11-14). Wrote/synced data on node1, detached normally, mounted the same claim on node2 and read back the exact content. Removed the test namespace/PVC and verified Longhorn volume reclamation. This is not a crash, drain, disk-loss, or backup-restore test.
- [x] Fix the preflight's post-Keepalived false failure: allow the explicitly configured API VIP in addition to the required primary address, while rejecting unrelated addresses or loss of the primary IP. Focused regression tests pass. Initial disk preflight is intentionally pre-enrollment: native NVMe ownership can remove the Linux disk/by-id path; existing Longhorn disks are checked using their recorded identity and disk UUID instead.
- Post-storage checks pass: all three Kubernetes nodes Ready, etcd endpoints healthy, CA/API/peer trust and VIP SANs valid, Secret encryption/hash consistency preserved, and API/registration VIP proxy checks successful. Sixteen focused host/network/storage tests, all six changed playbook syntax checks, and whitespace checks passed.
- [x] Deploy cert-manager `v1.21.3` using the shared checksum-pinned chart installer, retaining CRDs and configuring two replicas each for controller/webhook/cainjector. All CRDs and rollouts pass; the installer rerun makes zero changes.
- [x] Configure `domain-ca-issuer` using only the verified workload intermediate, after checking Secret encryption on every server, public chain/critical CA constraints, 90-day CA-validity headroom and the vaulted key/certificate match. Private material uses stdin, pipelining and suppressed logging; no plaintext key/Secret manifest is written. Fixed a literal newline-escape serialization error without changing the CA key. The issuer is Ready, unrelated signing material/issuer settings are rejected, and reruns make zero changes. This is online intermediate custody, not offline root protection or continuous expiry monitoring.
- [x] Configure the RKE2-bundled Traefik through a persistent guarded HelmChartConfig. Its MetalLB Service currently receives `.50` from the existing pool, not a new static reservation. An RSA-2048, 90-day wildcard leaf in `kube-system`, with renewal scheduled 15 days before expiry, supplies the same-namespace default TLSStore. Dashboard/admin exposure and cross-namespace references remain disabled. Reruns make zero changes; actual runtime flags and the three-node rollout pass.
- [x] Pass `playbooks/90-validate-workload-tls.yml` unchanged: a distinct same-namespace Certificate/Secret/Ingress, disposable backend and wildcard fallback validate through the selected root/workload intermediate with hostname/server-auth checks. Both actual peer fingerprints match their requested certificates from every node and the control machine; HTTPS content and permanent `301` redirects pass without DNS dependence or disabled TLS verification. The namespace/resources are removed. Cleanup also passed after earlier failed checks. Five focused regression tests, all four related syntax checks and whitespace checks pass; CA, Secret encryption, proxy and three-endpoint etcd health remain intact.
- [ ] Exercise leaf renewal/reload and reviewed CA rotation/reissuance; document effective revocation/recovery arrangements. Isolated forced leaf renewal now proves Traefik reload and PostgreSQL/Valkey native reload mechanisms (section 8), not acceptance of the current live backend configurations. Alert delivery, timed renewal, live controller reload, CA rotation and recovery remain unverified.
- [ ] Deploy the remaining pinned infrastructure/application charts in dependency order after the Domain-In-A-Box stage; application DNS and external client trust are not established by the ingress smoke test.
- [x] Automate and apply HAProxy/Keepalived configuration and backend health checks. A request through the VIP succeeded after node1's HAProxy was stopped. After the custom-CA rebuild, authenticated API readiness and registration proxy TLS plus `/ping` pass from all nodes; directly capturing the VIP owner during failover remains outstanding.
- [x] Keep the RKE2 cluster token in a git-ignored Ansible Vault file, outside plaintext inventory and manifests.
- [ ] Define encrypted storage and backup handling for CA material, Kubernetes credentials, kubeconfigs, and application secrets. Keep the workload intermediate private key in the protected cert-manager issuer secret only after RKE2 Secret encryption is verified. Never store the root CA private key in this repository or an unencrypted working directory.
- [ ] Manage cluster services declaratively with pinned Helm values and versioned manifests, starting with cluster networking/load balancing/storage before dependent applications.
- [ ] Add validation for Ansible syntax/dry-run, rendered Helm charts, node readiness, PVC binding, and service health.

**Exit criteria:** A rebuilt node can be prepared from inventory and the documented procedure without manual address derivation or embedded credentials.

## 6. Staged Deployment and Acceptance

- [x] Resolve the Gitea TLS defects: its Certificate is in the Ingress namespace, and `skipTlsVerify` is omitted because even `false` produces the insecure flag. Trusted ingress and CA-verified LDAP, PostgreSQL and Valkey connections passed.
- [x] Reboot prepared hosts one at a time with `playbooks/10-reboot-hosts.yml`; verify NIC/address/routing/kernel settings, hugepages, IOMMU isolation, and expected disks on all three nodes.
- [x] Confirm ordinary outbound host routing still uses the physical NIC after reboot.
- [x] After the controllers are deployed, test access to `.8`, `.9` and `.10` through the macvlan shim from each host (part of `playbooks/90-validate-domain-in-a-box.yml`).
- [ ] Validate RKE2 etcd quorum and API VIP failover by taking down a node; verify clients can still reach the API via `.7`.
- [x] Test HAProxy failover by stopping HAProxy on node1: an immediate VIP snapshot still showed `.7` on node1, but a subsequent authenticated Kubernetes API request through `.7:7443` succeeded while node1's HAProxy was stopped. HAProxy was restarted afterward. API availability during proxy failure is confirmed; directly observing the new VIP owner during the outage remains desirable.
- [x] Install and validate Multus, MetalLB, Longhorn, cert-manager, and bundled Traefik in dependency order; approved-CA workload issuance, address-free secondary links, LAN LoadBalancer access, replicated persistent data and trusted ingress smoke tests pass.
- [ ] Test node drain, storage failure recovery and protected off-cluster backup restore; baseline networking/storage/TLS smoke tests do not establish these recovery guarantees.
- [x] Install v0.5.1 as primary `.8` and secondary `.9` with Stork at `.10`; confirm replication, SYSVOL modes, DHCP HA state, PVCs, probes and Stork reachability (see §3).
- [ ] Test client DHCP lease/gateway/DNS, DNS and DDNS updates, LDAP/Kerberos, NTP, TLS trust, and service recovery after each controller restarts (see §3). Lease, gateway, DNS option and controller-restart recovery pass with a container client; DDNS fails ([Domain-In-A-Box #50](https://github.com/GMouzourou/Domain-In-A-Box/issues/50)). A NAT Ubuntu VM passed the partial client checks in §3; Windows and real outage behavior remain ([#37](https://github.com/GMouzourou/Domain-In-A-Box/issues/37)).
- [x] Deploy kube-prometheus-stack chart `93.2.2` with authenticated, CA-verified Grafana, retained Prometheus/Grafana claims, and DIB, Longhorn and cert-manager metrics. Certificate readiness and expiry alert expressions, thresholds and delays passed isolated `promtool` tests; both cert-manager targets were up and seven certificates were visible with correct namespace labels. Installer reruns make zero changes. RKE2 etcd/controller-manager/scheduler metrics and their related alerts are disabled because their endpoints are loopback-only; Alertmanager has no external receiver. Prometheus access to Longhorn TCP 9500 also reaches its management API. Exporter health does not prove all DIB supervised services are healthy.
- [x] Deploy official Valkey chart `0.12.1` / image `9.1.3` as a single TLS-enabled instance with restricted application/health credentials, network policy, retained two-replica Longhorn claim and AOF (`appendfsync everysec`). Invalid/unauthenticated access and dangerous commands were rejected; application reads/writes, pod replacement persistence, allowed/denied network paths and Gitea compatibility passed. An installer rerun makes zero changes. Separate metrics ACL/exporter and forced leaf-reload validation now pass (section 8); recent writes can still be lost on a crash.
- [ ] Complete authenticated ExternalDNS ownership/update/delete validation ([Ubuntu-Lab #6](https://github.com/GMouzourou/Ubuntu-Lab/issues/6)). The create-only provider probe passed, but v0.24.0 still excludes GSS-TSIG from signed AXFR. Isolated follow-up now proves authenticated RPC/verified-LDAPS listing and GSS-TSIG A/TXT update/delete on both controllers; these are not ExternalDNS synchronization tests. The ordinary test identity was denied changes to an administrator-owned record but could create a disposable name outside its intended zone, confirming the permissions gap (section 8). No zone-transfer policy was opened. Grafana's manually added A record still requires deliberate reconciliation if Traefik's `.50` allocation changes.
- [x] Deploy Gitea chart `12.7.0` / rootless image `1.27.0` with verified LDAP, PostgreSQL and Valkey TLS, restricted identities, a same-namespace ingress certificate and a retained two-replica 10 GiB claim. Ordinary domain, Domain Admin and local recovery authentication, rejected credentials, HTTPS/host-key-verified SSH clone and push, and repository persistence across a pod replacement passed. The local recovery login also worked while only Gitea's path to the primary LDAP server was blocked. The application uses one LDAP host, the primary, so domain login has no automatic secondary failover. Its sensitive `app.ini` is mode `0600` in a `0700` directory. Back up the volume and database together; its Vault recovery password is initial-only. Owned DNS records use the current Traefik and SSH addresses and fail closed on conflict or address change. The installer reruns with zero changes.
- [x] Deploy Rancher chart/image `2.15.3` with three replicas, strict agent TLS, same-namespace ingress certificate, dedicated verified-LDAPS identity and a separate local recovery admin. Domain users get `user-base`; Domain Admins receive global administrator permissions. Ordinary domain, Domain Admin and local recovery logins passed; a wrong password was rejected, and an authorization review denied an ordinary user permission to create global role bindings. Nested-group lookup is enabled but untested. A fresh user authenticated through the secondary while only Rancher pods were blocked from the primary; local recovery worked while both LDAP paths were blocked. This was application-only connection isolation, not a controller outage or a bind-failure failover test. Three Ready pods and local/AD login recovered after one pod replacement; DNS resolves on both controllers and the installer reruns with zero changes. Password rotation, upgrades, failed-release recovery and protected etcd/CA/Vault restoration require separate reviewed procedures.
- [x] Complete the original monitoring intent with an authenticated Grafana overview plus Longhorn/PostgreSQL/Valkey/Gitea/BIND/Kea dashboards. Dedicated PostgreSQL `pg_monitor` and Valkey metrics identities use verified backend TLS; Gitea metrics require a separate bearer token. Original Valkey health/Gitea passwords were verified unchanged. All seven authored/versioned dashboards persisted across a Grafana pod replacement and all 45 panel queries returned data without execution errors. Missing series are not coerced to healthy zeros. Internal exporter/Gitea scrape hops remain HTTP; Gitea bearer authentication is not encryption. Repository/label issue metrics are not enabled. Certificate reload, external notification and protected restore remain separate gates.
- [ ] Configure external alert delivery, backup coverage and external client DNS/CA trust before relying on the applications.
- [ ] Perform a documented controller/etcd/storage restore exercise. Keep router DHCP/DNS cutover manual until all tests pass, with a maintenance window and tested fallback.

**Exit criteria:** Every test has a recorded expected result and observed result; recovery instructions and limitations are documented before router clients depend on the cluster.

## 7. Original Notes Reconciliation (2026-11-15)

The original manual setup remains historical evidence, not a script to replay. The following audit distinguishes preserved intent from omissions and deliberate replacements:

| Original detail | Current disposition |
|---|---|
| Own root CA | Preserved as an architecture, with separate RKE2/workload intermediates. The live CA is the previously approved development hierarchy, not the original Home-Root-CA identity. Final offline custody, backups and recovery remain requirements. |
| Disable ingress-nginx; `ingress-controller: none` | Replaced by RKE2-bundled Traefik, managed with HelmChartConfig. The bootstrap template now explicitly selects Traefik; this template change is not a claim of a live bootstrap rerun. Do not install a duplicate standalone ingress release. |
| Secret encryption | Preserved in the template and verified enabled with matching hashes on all three servers. |
| kubectl setup | Bundled binary and root-only mode-0600 local kubeconfig work. User PATH/aliases and copied user kubeconfigs were not automated; the README now documents sudo-based access. |
| Public root installed on nodes | Preserved by `playbooks/10-configure-ca-trust.yml` and `update-ca-certificates`; node fingerprints match and system-trust verification passes. Public client trust remains separate. |
| Longhorn two replicas, V1 disabled, V2 enabled and V2 StorageClass | Preserved using the pinned chart's current value shapes. Additional tuning differences are reviewed below, not silently inherited. |
| Traefik | Preserved through bundled deployment and verified TLS; administrative dashboard exposure is deliberately disabled. |
| ExternalDNS | Incomplete: authenticated create-only evidence is not full lifecycle or least-privilege acceptance. Manual scoped records are a workaround, not automatic registration. Issue #6 remains a gate. |
| Rancher | Deployed with private CA, native AD integration, all-domain-user login and Domain Admin administration, independent local recovery, and prior authorization/persistence evidence. This replaces the original single-server OpenLDAP recipe. |
| Linkerd | Optional/deferred by operator decision. It adds mesh mTLS/policy/traffic telemetry, not DNS, DHCP, storage durability or application HA. The old subordinate-CA recipe conflicts with the current workload intermediate's `pathlen:0`; any future pilot needs a reviewed identity hierarchy and narrowly scoped workload selection. |
| Gitea with DIB | Preserved with dedicated verified LDAP/database/Valkey TLS and independent local recovery; corrected certificate namespace and removed TLS bypass. Primary-only LDAP remains a limitation. |
| Grafana and six service dashboards | The audit found missing dashboards and PostgreSQL/Valkey/Gitea targets. Those gaps are now addressed with restricted application metrics, an overview and six authored service dashboards. Live target/query validation and provisioning persistence passed; see section 6 for limits. |

**Monitoring approach:** the authenticated Grafana overview links to six repository-authored dashboards tailored to the actual metrics. This deliberately replaces the original third-party dashboard downloads, avoiding incompatible datasource/exporter assumptions. Namespace-scoped ownership-safe provisioning, meaningful metric/label validation and authentication are retained rather than the original anonymous embedding settings.

**Monitoring acceptance:** both new exporter images are digest-pinned and owned workloads/services are checked before reconciliation. The integrated suite passes 73 tests; application/monitoring syntax checks and zero-change reruns passed. Final selected targets remained up, including both controllers' BIND/Kea and all three Longhorn targets. Certificate reload and HTTP scrape-hop confidentiality remain limitations, not accepted production properties.

**Current health:** the audit initially found Gitea initialization failures, Stork not Ready and a degraded primary volume after recent node restarts. Those conditions recovered without intervention. The control machine also again held the secondary's `.9` address; the operator confirmed its persistent removal. After neighbor caches reconverged, full domain validation passed, including replication, SYSVOL, DHCP hot-standby and all node-to-controller service paths. Secret encryption remains enabled with matching hashes; all seven storage volumes were healthy when rechecked. This does not prove physical-failure recovery or production readiness.

### Historical Longhorn Tuning Review

| Original choice | Current value | Consequence and review recommendation |
|---|---|---|
| Usage telemetry disabled | Disabled after operator approval | `allowCollectingLonghornUsageMetrics: false` is declarative and the live setting is verified false. Disabling it does not disable local Prometheus metrics. |
| Labeled default disks | Enabled, with no labels allowed and explicit approved-NVMe enrollment | Retain ownership guards and dedicated block disks; never recreate disks to satisfy an old setup command. |
| Allow drain with last replica | `block-if-contains-last-replica` (upstream default) | Keep the conservative policy: convenient drain can otherwise endanger the last healthy copy. A blocked drain needs operator attention, not an automatic override. |
| Replenishment wait 900 s | 600 s (upstream default) | This wait applies when a failed replica may be reused. Longer waits can avoid unnecessary rebuilds during short outages but extend time without full redundancy. Neither value establishes five-minute storage recovery; retain the default without contrary evidence. |
| Automatic detach timeout 120 s | Historical `automaticallyVolumeDetachTimeoutInSeconds` key absent from the pinned chart | Do not translate it into force-detach or pod-deletion behavior. Review currently supported recovery settings separately with fencing/data-safety consequences. |
| SPDK CPU mask `0x2` | V2 mask `0x3`, with 12% instance-manager CPU reservation (both V2 defaults) | Upstream recommends at least two cores to separate I/O polling from management work. Each node exposes 24 allocatable CPUs and each V2 instance manager requests 2880m (2.88 CPUs), meeting that requirement. Retain this rather than the original one-core mask. |

The pinned chart exposes current `nodeDrainPolicy`, `replicaReplenishmentWaitInterval` and `dataEngineCPUMask` settings, not all historical keys. The defaults were checked against [Longhorn manager v1.13.0 definitions](https://github.com/longhorn/longhorn-manager/blob/v1.13.0/types/setting.go), not inferred from unset Helm values. Two replicas differ intentionally from the upstream default three; V2-only operation differs from enabling V1. Preserve two replicas, hard replica anti-affinity and V2 throughout the review. Only external usage telemetry is approved for change; drain/replenishment/CPU/detach behavior and disk enrollment remain unchanged.

The full installer stopped at its explicit NVMe-provisioning approval gate without changes. To avoid entering disk enrollment for a telemetry-only adjustment, only the existing usage-metrics Setting was patched after approval. All seven volumes remained healthy with two replicas; the chart values retain the same opt-out for future guarded installer runs. No nodes or storage engines were restarted.

References: [Longhorn 1.13 settings](https://longhorn.io/docs/1.13.0/references/settings/) and [Linkerd capabilities](https://linkerd.io/2-edge/features/).

## 8. ExternalDNS and Certificate Reload Investigation (2026-11-15)

The operator initially selected **isolated validation and a grounded implementation proposal**.
That investigation changed no production certificate, CA, service record,
zone-transfer policy or pod. Tests used a disposable Kubernetes namespace, an AD-integrated test zone,
an ordinary temporary domain identity and exact-owned probe records. Cleanup was
verified on both controllers; test credentials/tickets and certificate keys were
removed.

### Certificate results

Three disposable cert-manager Certificates were manually renewed using
checksum-verified cmctl v2.6.2. Trust and exact served leaf fingerprints were checked,
not merely Certificate Ready status. All test pod UIDs stayed unchanged and container
restart counts remained zero.

| Consumer/path | Observed result | Implementation consequence |
|---|---|---|
| Traefik named ingress | Served the new trusted leaf without a pod restart. | Reuse native Secret watching for Grafana/Gitea/Rancher ingress leaves; validate their live endpoints separately before closing acceptance. |
| PostgreSQL with directly projected TLS files | Served the new trusted leaf after SIGHUP, without a restart. | Review chart-supported direct projection and a narrowly scoped reload mechanism. Preserve private-key ownership/mode and validate successful served-certificate replacement. |
| PostgreSQL with init-copied TLS files | Continued serving the old leaf after the Secret renewed and SIGHUP succeeded. | The former `tls-volume-permissions` init-copy path was a genuine blocker, now replaced below. A reload signal alone cannot fix stale `/tls` files. |
| Valkey 9.1.3 with directly projected TLS and `tls-auto-reload-interval: 5` | Served the new trusted leaf automatically without a restart. | Native interval-based reload is available; the test's five-second interval is not a production tuning decision. Enable and test a reviewed interval through the pinned chart. |
| Live DIB controller/Kea and Stork | Not renewed or restarted. Source documents startup-only loading; live Kea TLS is also init-copied. | Do not install a blanket Secret-triggered controller restarter. Review sequential secondary/primary maintenance with replication, SYSVOL and DHCP gates, and a separate Stork restart. |

Those first tests proved **forced disposable leaf reissuance under the existing issuer**,
not live backend acceptance or malformed-material recovery; both were subsequently
validated below. Scheduled renewal, CA rotation, trust-bundle reload and revocation
remain unproven. Gitea's init-built CA bundle remains a separate CA-change concern.

Sources: [PostgreSQL SSL file/reload behavior](https://www.postgresql.org/docs/18/ssl-tcp.html),
[Valkey TLS reload](https://valkey.io/topics/tls/), and
[DIB certificate rotation](https://github.com/GMouzourou/Domain-In-A-Box/blob/v0.5.1/docs/operations.md#certificate-rotation).

### Implemented backend leaf reload

The operator approved a scoped Helm/Kustomize post-renderer and one initial
replacement each of the single PostgreSQL/Valkey pods, after disposable
failure-handling validation. No controller restart, CA rotation or DNS-policy
change was authorized.

- PostgreSQL chart `2.2.0` has no native reload hook or suitable direct Secret mode
  extension. [Its post-renderer](../templates/postgresql-post-renderer.sh.j2) patches
  only `StatefulSet/postgres`, disables init-copy through chart values, sets direct
  TLS projection to `0640`, and adds a same-image non-root reload sidecar with
  read-only mounts and no service-account token. The sidecar shares PostgreSQL's
  Unix identity/process namespace; it is trusted database code.
- The [reload script](../templates/postgresql-tls-reload.sh.j2) polls atomic Secret
  generations every 60 seconds, validates trust/hostname/server purpose and matching
  key, sends `pg_ctl reload`, and acknowledges only the exact trusted serving leaf.
  Failures are logged and retried without replacing the database.
- Valkey uses native `tls-auto-reload-interval 60`. Existing ACLs, AOF configuration,
  claims and application/health credentials remain unchanged.
- Exact checksum-pinned rendered charts passed isolated automatic reload and
  malformed-key tests. Bad keys were confirmed at both actual mounts before checking
  rejection/logging and retention of the last valid leaf; valid material restoration,
  authenticated data retention, unchanged pod UIDs and zero restarts then passed.
  Disposable resources, keys, passwords and remote helpers were removed.
- Live installers then applied successfully. Controlled PostgreSQL/Valkey persistence
  probes, both application database identities and exact claim/PV bindings survived
  the initial replacements.
- Only `postgres/postgresql-tls` and `valkey/valkey-tls` were explicitly renewed.
  Both peers served the exact renewed trusted leaf within the 240-second validation
  window after renewed Secrets were observed, without further pod/container restarts.
  This is observed acceptance, not a latency SLA or scheduled-renewal proof.
  DIB controller/Stork pod identities stayed unchanged. Exact-owned persistence
  probes and the temporary remote cmctl were removed.
- Both installers reran with **zero changes**. The integrated suite passed **76
  tests**; playbook/shell syntax and whitespace checks passed. Gitea's trusted health
  endpoint passed database/cache checks; PostgreSQL/Valkey backend metrics and all
  three application scrape targets were healthy. DRS, SYSVOL, DHCP ownership, domain
  reachability and trusted Stork validation passed unchanged. All seven Longhorn
  volumes remained healthy with two replicas.

The first upgrade may briefly interrupt dependent applications; later valid leaf
reissuance no longer requires a backend restart. Use the installers for future
PostgreSQL upgrades so the post-renderer is retained and revalidate chart
compatibility. Invalid replacement material retains the previous leaf only in the
running process; restarting with invalid mounted material can fail. Inspect explicit
errors and correct it before expiry rather than assuming renewal is healthy.
See [backend renewal operations](operations.md#backend-certificate-renewal).

### DNS results

- ExternalDNS v0.24.0 remains the latest release checked. Its RFC2136
  `shouldSignAXFR` explicitly excludes GSS-TSIG; a version-only update cannot close
  the listing gap.
- An ordinary domain identity authenticated **RPC enumeration** of its disposable
  zone and **verified-LDAPS enumeration** of `dnsNode`/`dnsRecord` data. This provides
  viable listing mechanisms without unsigned AXFR, but no reviewed ExternalDNS
  adapter has yet been deployed.
- GSS-TSIG created A/TXT records, updated the exact owned A value, and deleted exact
  owned A/TXT values; update and deletion converged on both controllers.
- Changing an administrator-owned disposable record was rejected and its value
  stayed intact.
- The same identity successfully created a fresh exact-owned probe outside the
  intended test/application zone. Being non-administrative and using ExternalDNS
  filters does **not** establish server-side least privilege. That probe was removed
  with exact A/TXT prerequisites.

### Proposed next implementation

1. **Remaining certificate acceptance:** PostgreSQL/Valkey forced live leaf reload
   and isolated malformed-material recovery are complete. Validate the live named
   ingress leaves and a scheduled renewal separately. Keep root/intermediate rotation
   and trust-bundle changes out of this stage.
2. **DIB/Stork:** develop a maintenance-gated leaf procedure rather than uncontrolled
   automatic pod replacement. Controller restarts briefly affect DNS/authentication/
   DHCP; Gitea's primary-only LDAP is an additional consequence. Preserve DHCP
   ownership and require health recovery before advancing.
3. **ExternalDNS:** investigate a thin official-webhook-interface adapter using the
   proven authenticated listing paths and GSS-TSIG updates. This avoids opening
   unsigned transfers, but adds a component to maintain. Alternatively, pursue
   signed GSS-TSIG AXFR support upstream plus reviewed DIB transfer controls.
4. **DNS permission boundary:** prove the selected ACL design on disposable zones
   before production delegation. Keeping existing service names may require
   explicitly authorized DNS objects; a dedicated application zone permits a clearer
   automatic-registration boundary but affects naming/migration. Neither choice is
   approved or proven yet. Existing manually owned records must not be adopted
   implicitly.

Issue #6 and full certificate lifecycle acceptance remain open. DNS adapter/ACL
selection and disruptive DIB/Stork maintenance require the next scope decision.

## Tracking

- [Issue #1: Host inventory and static network inputs](https://github.com/GMouzourou/Ubuntu-Lab/issues/1)
- [Issue #2: Ubuntu host preparation and RKE2 bootstrap](https://github.com/GMouzourou/Ubuntu-Lab/issues/2)
- [Issue #3: Cluster networking, storage, and ingress](https://github.com/GMouzourou/Ubuntu-Lab/issues/3)
- [Issue #4: Domain-In-A-Box v0.5.1 multi-controller deployment](https://github.com/GMouzourou/Ubuntu-Lab/issues/4)
- [Issue #5: Remaining services and lab acceptance](https://github.com/GMouzourou/Ubuntu-Lab/issues/5)
- [Issue #6: Safe authenticated ExternalDNS lifecycle](https://github.com/GMouzourou/Ubuntu-Lab/issues/6)
- [Issue #7: Protected off-cluster backups and isolated recovery](https://github.com/GMouzourou/Ubuntu-Lab/issues/7)
- [Issue #8: Rancher credential rotation and lifecycle recovery](https://github.com/GMouzourou/Ubuntu-Lab/issues/8)
- Domain-In-A-Box follow-ups that affect this lab: [#37 Windows/Ubuntu client acceptance](https://github.com/GMouzourou/Domain-In-A-Box/issues/37), [#43 DHCP HA validation](https://github.com/GMouzourou/Domain-In-A-Box/issues/43), [#45 DHCP DNS option lists only the serving controller](https://github.com/GMouzourou/Domain-In-A-Box/issues/45), [#48 supervised services can remain failed](https://github.com/GMouzourou/Domain-In-A-Box/issues/48), [#50 DDNS does not register clients](https://github.com/GMouzourou/Domain-In-A-Box/issues/50), [#51 second DHCP takeover blocked by the cumulative unsent-update count](https://github.com/GMouzourou/Domain-In-A-Box/issues/51), [#52 HA peer addresses are first-provision only](https://github.com/GMouzourou/Domain-In-A-Box/issues/52) and [#53 GSSAPI over LDAPS fails](https://github.com/GMouzourou/Domain-In-A-Box/issues/53). Product issues belong in Domain-In-A-Box; lab deployment work is tracked here.
- Use pull requests for code and documentation changes; attach test results and update this plan as gates pass.
- Keep product-release work in Domain-In-A-Box and lab-specific inventory/automation in the home-lab repository.
- Do not commit generated credentials, private keys, kubeconfigs, or unencrypted secret values.

## Offline review and documentation work

The later repository review moved 30 playbooks into stage-prefixed
`playbooks/`, added shared defaults and version pins, and introduced tagged
`site.yml` without importing reboot, disk enrollment or teardown. Existing
inventory overrides remain authoritative.

Credential resolution preserves original owned Secrets and generates machine-only
values only on safe initial installation. Five human-login passwords remain
operator inputs. Consolidated encrypted Vault sections retain legacy fallback.
A fresh RKE2 token is atomically persisted in encrypted custody; existing state
without its recovery token refuses generation.

Shared namespace, encryption and Certificate safeguards preserve prerequisite
ordering and ownership refusals. Local token handling is explicitly unprivileged,
and secret-bearing tasks suppress output without hiding sanitized failures.
The local CI-equivalent gate passed 109 tests, all 31 entry-point syntax checks,
Ansible/YAML lint and rendered ShellCheck. These are offline results, not evidence
of live zero-change application of this review.

The homepage/manual rewrite separates reusable instructions from this archive,
states the Intel-only hardware scope, centralizes deployment order, and adds
maintenance, upgrade and troubleshooting guidance. Protected off-cluster recovery,
remaining runtime hardening and release migration are still separate gates.

## Isolated controller and application hardening

The review added explicit controller capabilities instead of privileged mode,
RuntimeDefault seccomp in the DIB chart, token-mount restrictions and narrower
Stork capabilities. Root, writable runtime paths and file-capability escalation
remain necessary; Samba SYSVOL ACL provisioning failed without `SYS_ADMIN`.
The compatibility opt-in is documented rather than claiming a restricted boundary.

The optional DIB NetworkPolicy stays disabled by default. With policy-only
Calico on an isolated kind cluster, real connections verified callback/LDAPS/
database allowances, unrelated-client rejection, explicit metrics/dependency
extensions and UDP/TCP cluster DNS. Real Stork TLS authentication and BIND/Kea
management still passed with the policy enabled. No Multus LAN filtering is claimed.

Compose passed 28 checks. A clean final-chart kind/Multus fixture passed all
31 service checks plus LDAP channel binding, Stork TLS rejection/authentication,
retained registration, restarts and liveness recovery. A repeat deploy against
retained fixture data failed LDAP/DDNS checks after generating a new test CA
and client identity; clean reprovisioning of only disposable fixture data passed.
This is fresh-install and tested restart evidence, not CA-rotation acceptance.

An isolated secondary joined and replicated all five AD naming contexts with
zero reported failures. After explicitly copying fixture SYSVOL content, ACL
reset/check passed with the same capability profile. Automatic SYSVOL sync,
secondary Stork bootstrap and DHCP HA were outside that secondary fixture's scope.

Gitea now uses non-root/read-only/no-escalation/drop-all contexts, including its
native init containers; custom init containers retain the same effective UID and
restricted writable paths. All six rendered container contexts were checked
against the pinned chart. The exact pinned rootless image served healthy with
a read-only root, and the custom init file operations passed under that profile.

PostgreSQL ingress is limited to selected Gitea, Stork and exporter pods.
PostgreSQL and Valkey have no egress allowances; Valkey uses a separate owned
egress policy because its chart omits Egress for an empty list. Gitea's scoped
dependency and client rules passed 11 enforced allowed/denied connection checks.
The shared policy guard rejects unowned resources and any differing selector,
including extra match expressions; unchanged reruns report no changes.

The full offline gate passed 113 tests, all 31 syntax checks, lint and rendered
ShellCheck. DIB chart/schema/security checks and release-pin consistency passed.
No live nodes, private inventory/Vaults, commits, pushes or releases were changed.
Full application integration, HA, upgrade/rotation and live acceptance remained
separate gates at that point, not implied by those fixtures.

## Subsequent approved lifecycle and live application acceptance

The operator approved local lifecycle work, sequential live application hardening
and bounded disruptive acceptance. DIB commits/PR processing remain the operator's
responsibility; no subsequent assistant commit, push, publication or DIB worktree
change was made. Windows acceptance and protected off-cluster recovery stay deferred.

- Exact chart maintenance now binds eight fields, including the target archive
  checksum, and rechecks source revision/values before applying. A real Helm
  fixture passed in 129.442 seconds: authorized upgrade, stale/default refusal,
  unchanged rerun and failed-target atomic manifest rollback retained PVC/PV/data.
  This is not rollback of database migrations, external Secrets or separate policies.
- The pinned PostgreSQL 2.2.0, Valkey 0.12.1 and Gitea 12.7.0 fixture passed
  TLS-authenticated dependencies, ordinary LDAP/local recovery login, repository
  creation, metrics and all six effective restricted Gitea container contexts.
  Twelve positive/negative enforcing policy probes and the actual Valkey exporter's
  `redis_up 1` passed.
- Encrypted old/new custody, deliberate interruption after scoped backend
  credential changes, original-credential recovery and a subsequent complete
  database/cache/LDAP search-credential transition passed. All four original/shared
  Secret UIDs and the fixture PVC/PV/repository/database data were retained.
  This covered one selected interruption point, not Rancher rotation, arbitrary
  failure points, live credential rotation or off-cluster restore.
- Reviewed live hardening advanced PostgreSQL to revision 4, Valkey to revision 6
  and Gitea to revision 3, without changing images, credential sources or claims.
  All 35 original credential/TLS Secret UIDs/data hashes and five application
  claim/PV identities were retained; all three monitoring targets stayed up.
- Live Gitea passed ordinary/domain-admin/local recovery roles, wrong-password
  refusal, verified HTTPS and host-key-verified SSH Git, plus persistence through
  another Gitea Pod replacement. Marked disposable identities/repository/key were
  cleaned. The older application-only LDAP-loss test was explicitly excluded:
  additive existing allow policies cannot be overridden by its deny-only policy.
- An ordinary Valkey rerun exposed a genuine policy idempotency defect: the API
  omits `egress: []`, causing repeated patches despite unchanged deny-all semantics.
  The template now omits empty rule fields but retains explicit policy types.
  Tests emulate API normalization; real kind apply reported unchanged with stable
  generation and all twelve traffic probes still passed. Final ordinary application
  reruns reported zero changes.
- Disposable cert-manager 1.21.3 automatically renewed a one-hour certificate
  with `renewBefore: 58m` at its recorded deadline. The projected renewed leaf was
  served in 161.8 seconds without forced renewal, clock changes, Secret/Pod
  replacement or container restarts. This used a stateless TLS watcher, not an
  application latency SLA.
- Separate disposable old/new issuers proved overlapping verified trust,
  expected rejection by the wrong root, new-issuer serving and rollback to the old
  issuer in 79.2 and 64.0 seconds, retaining Secret/Pod identity and zero restarts.
  Client contexts were explicitly rebuilt; no application trust reload, production
  root rotation or revocation is claimed.
- Serial live leaf renewal served exact PostgreSQL, Valkey and named-Gitea ingress
  fingerprints in 53.7, 59.1 and 1.6 seconds, retaining the workload issuer/signing
  Secret, CA and all tracked Pod/restart identities. Only the three approved TLS
  Secrets changed; original application credentials and claims remained intact.
- Original live Gitea recovery/domain-admin and Rancher local administrator login
  passed over verified HTTPS/SNI after renewal; the temporary Rancher token was
  revoked. Current-version AD replication, SYSVOL ACL/share modes, DHCP `.8,.9`
  advertisements/single ownership and trusted Stork health passed on all three nodes.
  The installed helper and current operator procedure require confirmed primary-host
  power-off for a new takeover rehearsal. Earlier Pod-outage results are not proof
  of physical fencing. The operator explicitly deferred the new host-power-off
  rehearsal, retaining current health and historical Pod-outage evidence; no new
  power-loss/fenced-host result is claimed here.

The offline implementation gate passed 116 tests, 31 syntax checks, lint and
rendered ShellCheck. Published DIB artifact migration, broader application/Rancher
rotation, controller certificate maintenance, Windows/GPO and protected/physical
recovery remain the [explicit roadmap boundaries](../ROADMAP.md).
