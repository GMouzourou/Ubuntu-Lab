# Troubleshooting

Start with the failing command's explicit error, current release profile and
resource ownership. Do not bypass a guard, weaken TLS or recreate storage/secrets
to make a rerun pass. Logs can contain sensitive application information: keep
them private and never dump Vault contents, Kubernetes Secrets, tokens or keys.

## Common failures

| Symptom | Check | Safe next step |
| --- | --- | --- |
| Offline inventory fails | Real NIC/disk placeholders, required fields, address/range overlaps, defaults access | Correct verified inventory facts; preflight does not prove LAN availability |
| Unexpected root-level playbook path | Stage-prefixed `playbooks/` and repository-root execution | Use [deployment paths](deployment.md); local inventory/Vault locations are unchanged |
| Another device owns an address | Router reservations, leases/static devices, ARP and switch evidence | Resolve ownership first; no duplicate static/VIP/controller addresses |
| Etcd join rejects valid-looking TLS | `ip -4 route get PEER_NODE_IP`, source address, SAN/CA | Restore intended physical NIC/primary source routing; do not disable verification |
| Disk/by-id missing after V2 enrollment | Protected disk record, Longhorn UUID/configuration and IOMMU ownership | Use [Longhorn checks](components/storage.md#retained-identity-and-safe-reruns); do not rebind/wipe/reinitialize |
| Disk signatures/shared IOMMU rejected | Exact selected disk, OS/mount/swap/holder relationships | Stop and investigate; any cleanup needs separate targeted approval |
| Missing Secret with retained data/release | Original source, ownership and backups | Restore original matching credentials through a reviewed recovery procedure |
| Vault override differs from Secret | Exact credential source and consolidated-section precedence | Preserve originals; a Vault edit is not rotation |
| Vault section missing or invalid | `inventory/vault.yml` encryption, Vault password and required section names | Correct the single encrypted Vault using [credentials](credentials.md); do not expose decrypted values |
| Fresh token generation refused | RKE2 binary/config/datastore/token on **any** server | Recover the original token; do not clear existing state to trigger generation |
| Helm version/values/failed-release refusal | Exact deployed profile, original values and retained claims | Review explicit recovery/upgrade; never delete claims or force adoption |
| Helm apply waits until its timeout | Pods in the release namespace that are not Ready, and `logs --previous` for the failing pod | Fix the cause first; `exec format error` on only one node means that node's cached image is corrupt: see [interrupted or stalled Helm installs](#interrupted-or-stalled-helm-installs) |
| Release stuck in `pending-install` | No Helm process still running on the node and a single revision in `helm history` | Re-record the release with its original archive and values, as in [interrupted or stalled Helm installs](#interrupted-or-stalled-helm-installs) |
| Bridge checksum missing or mismatched | Default v0.6.1 pin versus any inventory/development override | Use the verified checksum for the exact archive; do not disable verification or mix development and release artifacts |
| Manual application DNS conflicts | A/TXT ownership, current MetalLB address on both controllers | Deliberately reconcile exact owned records; no implicit adoption |
| HTTPS wrong leaf/unknown root | SNI/hostname, client root, same-namespace Certificate/Secret/Ingress | Fix trust/reference; do not use `skipTlsVerify`, `curl -k` or cross-namespace bypass |
| Renewal Ready but old served leaf | Atomic projection and consumer reload logs/peer fingerprint | Follow [reload operations](operations.md#backend-certificate-renewal); do not assume Ready means reloaded |
| PostgreSQL startup/authentication stalls | AppArmor kernel signal denials and pinned runtime | Review [narrow compatibility fix](components/cluster.md#containerd-apparmor-compatibility), not unconfined execution |
| Stork loses LAN attachment after reboot | Bundled Multus config and `cleanupConfigOnExit: false` | Review [Multus configuration](components/cluster.md#bundled-multus); do not run overlapping Stork pods |
| Gitea AD login fails during primary outage | Primary-only LDAP dependency | Use independent local recovery; directory HA is not Gitea LDAP failover |
| Rancher auth fails | DNS, CA/hostname, LDAP reachability and local recovery credential | Keep raw authentication stderr private; follow [lifecycle boundaries](components/applications.md#rancher) |
| No off-cluster alert | Alertmanager has no receiver by default | Configure and test delivery; a firing in-cluster alert is not notification |

## Interrupted or stalled Helm installs

Run these on the first server, replacing `NAMESPACE`, `POD`, `RELEASE` and
`CHART-VERSION`:

```bash
k() { sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig /etc/rancher/rke2/rke2.yaml "$@"; }
h() { sudo /usr/local/bin/helm --kubeconfig /etc/rancher/rke2/rke2.yaml "$@"; }
c() { sudo /var/lib/rancher/rke2/bin/crictl --runtime-endpoint unix:///run/k3s/containerd/containerd.sock "$@"; }
```

**A pod fails only on one node with `exec format error`.** The image runs on the
other nodes, so that node's cached copy is corrupt. First check that node's
kernel log for disk errors (`sudo journalctl -k | grep -iE 'i/o error|ext4-fs error'`);
stop and investigate if there are any. Otherwise, on **the affected node**,
remove the image and recreate the pod so it is pulled again:

```bash
img=$(k -n NAMESPACE get pod POD -o jsonpath='{.spec.containers[0].image}')
c rmi "$img"
k -n NAMESPACE delete pod POD
```

**A release is left `pending-install`.** This happens when a first install is
interrupted, for example by a dropped SSH session, and every playbook guard then
refuses it. Use this only when `pgrep -af 'helm upgrade'` shows nothing,
`h -n NAMESPACE history RELEASE` shows a single revision 1, and the workload is
healthy. Delete only Helm's record of that revision, then rerun the playbook's
own command with the archive and values file it already wrote:

```bash
k -n NAMESPACE delete secret sh.helm.release.v1.RELEASE.v1
h upgrade --install RELEASE /var/lib/ubuntu-lab/charts/CHART-VERSION.tgz \
  --namespace NAMESPACE --values /var/lib/ubuntu-lab/charts/RELEASE-values.yaml \
  --wait --timeout=15m
```

If the chart's playbook sets `chart_post_renderer` (PostgreSQL does), add
`--post-renderer` with that path so the rendered resources match.

Confirm `h -n NAMESPACE list -a` shows `deployed`, then rerun the stage so its
post-install tasks complete. Helm only re-adopts resources that already carry
this release's ownership annotations. This is not a way to adopt resources from
another release, and it does not apply to a release with more than one revision
or a `failed` status.

## Validation cleanup

Multus, MetalLB, Longhorn and workload-TLS validators create their own named test
namespaces and refuse existing ones. An interrupted run can leave resources.
Inspect namespace/resource labels, claims and actual ownership before approving
targeted cleanup. Never delete an application namespace or unrelated claim
because its name resembles a test.

## Client and domain problems

Use [DIB documentation matching the installed artifact](components/domain.md#release-specific-documentation)
for authentication, DHCP takeover and permanent controller loss.
The default v0.6.1 includes the DDNS/DNS-list/counter fixes; verify the installed
chart and image versions before assuming an older deployment contains them.
Prove fencing and single DHCP ownership; neither an unsent-update counter nor
a healthy metrics exporter is sufficient.

Check external clients actually use reachable controller DNS servers and trust
the verified public CA. Disposable non-systemd DHCP/SSSD settings in
[history](history.md) are not commands to replay on Ubuntu hosts.

Before reporting a bug, capture versions, the exact sanitized error, affected
non-secret resource identities and relevant offline test result. Use
[development checks](development.md) to reproduce locally where possible.
