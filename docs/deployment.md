# Fresh deployment walkthrough

Follow the numbered steps in order. Topic links are for background, not required
detours. Run control-machine commands from the repository root. Replace the
uppercase placeholders with your own paths or addresses.

**Already have verified CA certificates in `inventory/pki/` and an encrypted
Vault with the five application passwords?** Keep them. If inventory preflight
also passed, resume at [step 6](#6-import-the-intermediate-keys).

## 1. Check prerequisites and set up the control machine

- Three fresh minimal Ubuntu Server 26.04 LTS hosts with unique short hostnames
  (at most 15 characters), Intel x86_64 with SSE4.2, firmware IOMMU enabled,
  and one isolated disposable whole NVMe per node, separate from the OS.
  Allow 4 GiB per node for 2 MiB hugepages in addition to normal workload
  memory, and CPU for Longhorn V2 polling.
- Persistent static IPv4 and SSH key access to each node with a sudo-capable
  account. Keep bootstrap DNS and time independent of the cluster. The control
  machine needs LAN access to the hosts and MetalLB pool.
- Reserve, on one LAN, three node IPs, three shim IPs, an API VIP, two domain
  controller IPs, a Stork IP, a MetalLB range and a Kea DHCP range. No overlap.
  Check existing leases, reservations and static assignments; a failed ping
  does not prove availability. Leave existing DHCP in place for now.
- Linux control machine with Git and Python 3.13+ and a trusted offline Linux
  system with Bash, OpenSSL, GNU coreutils and mounted encrypted storage. Plan
  independent encrypted backups and custody for keys and unlock credentials.

On the **control machine**:

```bash
git clone https://github.com/GMouzourou/Ubuntu-Lab.git
cd Ubuntu-Lab
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

In an existing checkout, reuse it rather than cloning over it. Use the
published artifact pins; do not copy development overrides. Keep passwords out
of command arguments and chat.

Commands that use sudo on the nodes include `--ask-become-pass`, which prompts
once per run for the node account's sudo password. If that account has
passwordless sudo, you can omit the flag.

Set up SSH key login to each node. Ansible logs in as your current
control-machine user unless the inventory sets `ansible_user`; that account
must exist on each node and be able to use sudo. `--ask-become-pass` supplies
only the sudo password, not the SSH login. If you have no key, create one with
`ssh-keygen -t ed25519`, then install it once on each node:

```bash
ssh-copy-id NODE_USER@NODE_IP
ssh -o BatchMode=yes NODE_USER@NODE_IP true
```

`ssh-copy-id` prompts for that account's node password. The second command must
succeed without a password prompt. If `NODE_USER` differs from your
control-machine user, set `ansible_user: NODE_USER` under `all.vars` in step 2.

## 2. Collect host facts and fill in inventory

On **each node**, inspect the physical LAN NIC and the dedicated disk:

```bash
hostnamectl --static
ip -4 addr show
ip -4 route show default
ls -l /dev/disk/by-id
lsblk --bytes --paths --output NAME,TYPE,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINTS
findmnt /
swapon --show
```

Match the stable disk ID to the model, serial, capacity and resolved target.
The target must be `TYPE disk`, not a partition, with no mounts, swap, signatures
or OS dependencies. Stop on ambiguity; don't wipe anything to pass discovery.
Use the physical NIC carrying the static IP; DIB currently requires its name
to be the same on all three nodes.

On the **control machine**, create the ignored inventory if it does not exist:

```bash
if [ ! -e inventory/lab.yml ]; then cp inventory/example.yml inventory/lab.yml; fi
```

Edit it using these facts:

| Location | Fill in |
| --- | --- |
| `all.vars` | `lab_subnet` (LAN CIDR), `lab_gateway`, `lab_dns_suffix` |
| `all.vars` | `rke2_api_vip`, `dib_primary_ip`, `dib_secondary_ip`, `dib_stork_ip` |
| `all.vars` | `metallb_start`, `metallb_end`, `dhcp_start`, `dhcp_end` (inclusive ranges) |
| Each `rke2_servers` host | Actual short hostname, `ansible_host` (static IPv4), `lan_interface`, `macvlan_shim_ip`, `longhorn_nvme_id` (whole-device `/dev/disk/by-id/` path) |

Put the initial RKE2 server first; by default DIB uses the first and second
hosts for its controllers. Set `ansible_user` only if you need to override
SSH's selected account. See [inventory reference](inventory.md) for other overrides.

## 3. Run offline preflight

On the **control machine**:

```bash
.venv/bin/ansible-playbook site.yml --tags preflight
.venv/bin/ansible-playbook site.yml --list-tags
```

Continue only if preflight has zero failures and the tag list is shown.
These checks do not contact nodes or prove LAN addresses and disks are safe.

## 4. Generate, verify and back up the offline CA

On the **offline CA machine**, place [create_lab_ca.sh](../scripts/create_lab_ca.sh) under `scripts/` as
shipped. Confirm the clock, disconnect networking and verify that the encrypted
destination is mounted. Run from the directory above `scripts/`:

```bash
scripts/create_lab_ca.sh /MOUNTED_ENCRYPTED_STORAGE/home-lab-ca
```

The parent must exist and `home-lab-ca` must not. Use unique key passphrases
at the prompts. If generation fails, stop; don't reuse partial output.
In the output directory:

```bash
openssl verify -CAfile root-ca.pem rke2-intermediate-ca.pem workload-intermediate-ca.pem
for cert in root-ca.pem rke2-intermediate-ca.pem workload-intermediate-ca.pem; do
  openssl x509 -in "$cert" -noout -dates -fingerprint -sha256 -ext basicConstraints,keyUsage
done
for key in root-ca.key rke2-intermediate-ca.key workload-intermediate-ca.key; do
  openssl pkey -in "$key" -check -noout || break
done
```

Both chains must report `OK`, all three key checks must pass, and the root,
RKE2 and workload certificates must have critical CA/key-signing constraints
with path lengths 2, 1 and 0 respectively. Record their fingerprints and
expiry. Back up the entire CA directory independently on encrypted offline
storage and keep passphrases separately. **Never transfer the root private key.**

Transfer only the three public certificates and the two **still-encrypted**
intermediate keys. On the **control machine**, stage the certificates and
compare their SHA-256 fingerprints to the offline records:

```bash
install -d -m 0700 inventory/pki
cp /PROTECTED_TRANSFER/{root-ca,rke2-intermediate-ca,workload-intermediate-ca}.pem inventory/pki/
for cert in inventory/pki/{root-ca,rke2-intermediate-ca,workload-intermediate-ca}.pem; do
  openssl x509 -in "$cert" -noout -fingerprint -sha256
done
```

Keep the encrypted key files outside the checkout. No private key file belongs
in `inventory/pki/`. See [PKI reference](pki.md) for trust and lifecycle details.

## 5. Create the application Vault

On the **control machine**, skip creation if you already have this Vault:

```bash
umask 077
.venv/bin/ansible-vault create inventory/vault.yml
```

Use a private editor without plaintext swap, backups or recording and store
the Vault unlock password separately. Enter only the mapping below, replacing
every placeholder with a distinct password of at least 20 characters. Use YAML
single quotes (double any literal single quote inside a value); Gitea and
Rancher passwords may contain only ASCII letters, digits, `_` and `-`.

```yaml
applications:
  domain_admin_password: 'REPLACE_DOMAIN_ADMIN'
  postgres_admin_password: 'REPLACE_POSTGRES_ADMIN'
  grafana_admin_password: 'REPLACE_GRAFANA_ADMIN'
  gitea_admin_password: 'REPLACE_GITEA_ADMIN'
  rancher_admin_password: 'REPLACE_RANCHER_ADMIN'
```

Save and close the editor. Continue only after Vault creation succeeds.
Do not add `pki` placeholders or generate a token yourself.

## 6. Import the intermediate keys

On the **control machine**, give the helper paths to the encrypted key files.
It reads the three staged public certificates and updates the existing Vault:

```bash
.venv/bin/python -m scripts.import_lab_pki \
  --rke2-key /PROTECTED_TRANSFER/rke2-intermediate-ca.key \
  --workload-key /PROTECTED_TRANSFER/workload-intermediate-ca.key
```

Enter the Vault password and then the two key passphrases at the hidden
prompts. Continue only when it reports that both keys are in the encrypted
Vault or already match. If it refuses, check the selected files, certificate
fingerprints and passphrases; do not regenerate or replace keys as a workaround.
Back up the encrypted Vault independently; refresh that backup after RKE2
adds its recovery token in step 10.

## Stage-by-stage installation

From here, run Ansible commands on the **control machine**. Run one step at a
time. Stop on failures or unexpected changes. **Do not run untagged `site.yml`
or use `--tags never`**: tagged runs do not bring in prerequisites, and reboots
and disk enrollment are separate. The first reboot, disk enrollment and DHCP
cutover each require a deliberate operator decision.

### 7. Inspect hosts (read-only SSH)

```bash
.venv/bin/ansible-playbook site.yml --tags host-inspection
```

Review the NIC, stable disk ID, byte capacity, controller and isolation result
for each node. A pass does not check for competing DHCP. Run this only before
Longhorn takes ownership; later, its NVMe device path can legitimately disappear.

### 8. Prepare hosts

```bash
.venv/bin/ansible-playbook site.yml --tags host --ask-become-pass
```

This installs public trust and prepares host sysctls, IOMMU, hugepages and
macvlan routes. Confirm all three hosts completed before rebooting.

### 9. Reboot and recheck

Ensure a maintenance window and working console access before running:

```bash
.venv/bin/ansible-playbook playbooks/10-reboot-hosts.yml --ask-become-pass
```

On **each node**, confirm SSH recovery, hugepages, IOMMU groups and routing:

```bash
grep -E 'HugePages_Total|Hugepagesize' /proc/meminfo
ls /sys/kernel/iommu_groups
ip -4 route get PEER_NODE_IP
```

Expect 2048 hugepages of 2048 kB each (4 GiB) by default, populated IOMMU groups
and physical NIC/primary-IP routes to each peer, not the shim. Repeat step 7 before
approving the disks in step 11 if any identity or isolation result needs rechecking.

### 10. Bootstrap the cluster

```bash
.venv/bin/ansible-playbook site.yml --tags cluster --ask-vault-pass --ask-become-pass
```

This stages the RKE2 CA, persists the recovery token, bootstraps the servers and
configures API failover, AppArmor and Helm. On a **server** check:

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml get nodes
```

Expect all three nodes `Ready`. Refresh the protected Vault backup now that it
includes the token; the token must be kept with matching etcd recovery material.

### 11. Enroll the Longhorn disks

**Stop and approve each inspected disk identity before running this command.**
Enrollment can destroy disk contents. Never approve a disk with an uncertain
identity, existing data or OS dependencies.

```bash
.venv/bin/ansible-playbook playbooks/30-install-longhorn.yml -e longhorn_provision_approved=true --ask-become-pass
```

On a **server**, confirm all three expected Longhorn nodes are ready:

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  get nodes.longhorn.io -n longhorn-system
```

If enrollment is interrupted, use the [retained identity checks](components/storage.md#retained-identity-and-safe-reruns)
instead of reinitializing or rebinding devices.

### 12. Install platform services and dependencies

```bash
.venv/bin/ansible-playbook site.yml --tags platform --ask-vault-pass --ask-become-pass
```

This installs MetalLB, cert-manager, the workload CA and Traefik TLS. Continue
only after the stage succeeds. Then install PostgreSQL and Valkey:

```bash
.venv/bin/ansible-playbook site.yml --tags dependencies --ask-vault-pass --ask-become-pass
```

Require zero failed or unreachable hosts. On a **server**, check that workload
certificates are `Ready` and PostgreSQL and Valkey pods are ready:

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml get certificate -A
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml get pods -A
```

### 13. Cut over DHCP and deploy the domain

**Stop the existing DHCP service on this LAN before running the domain stage.**
Arrange the cutover so the control machine retains access. Never run another
DHCP server alongside Kea; if reverting, stop Kea before restoring the old service.

```bash
.venv/bin/ansible-playbook site.yml --tags domain --ask-vault-pass --ask-become-pass
```

Check that both controllers deploy and appear ready in the pod list. Do not
reconfigure everyday clients until the final validation passes.

### 14. Install applications and validate the deployment

```bash
.venv/bin/ansible-playbook site.yml --tags apps --ask-vault-pass --ask-become-pass
```

Require a successful result for Gitea, Rancher and monitoring before running:

```bash
.venv/bin/ansible-playbook site.yml --tags validate --ask-become-pass
```

This validates Multus, Longhorn, MetalLB, workload TLS and the domain. It
**creates temporary test resources**. If interrupted, inspect ownership before
cleanup. Require all validators to pass, then check verified HTTPS and both
ordinary and local recovery logins with a client that trusts the public root.
Set up [protected backups](backup-and-recovery.md) before relying on recovery.

## Optional: ExternalDNS

Skip this unless you want automated LAN DNS for eligible Traefik Ingresses.
Require healthy DIB, MetalLB and workload trust. The published bridge uses a
dedicated AD identity generated on safe initial preparation; it does not
require an extra password in the Vault.

```bash
.venv/bin/ansible-playbook site.yml --tags external-dns --ask-vault-pass --ask-become-pass
```

Require a successful stage and verify DNS/TXT ownership using an eligible
disposable record. Consult the [bridge reference](components/external-dns.md)
for annotation syntax, authority limits and maintenance.

Already running a deployment? Use [operations](operations.md) for guarded
maintenance, upgrades and teardown rather than replaying this walkthrough.
