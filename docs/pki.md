# Private PKI and trust

Prepare the hierarchy once, **before the first RKE2 startup**. Reuse protected
material on reruns. A new hierarchy for an existing cluster is a separately
reviewed migration, not an installer retry.

## Hierarchy and custody

| Certificate | Constraints | Key custody |
| --- | --- | --- |
| Root | Critical `CA:TRUE,pathlen:2`, `keyCertSign,cRLSign` | Encrypted, offline, independently backed up |
| RKE2 intermediate | Critical `CA:TRUE,pathlen:1`, `keyCertSign,cRLSign` | Encrypted Vault; used to generate RKE2 component CAs |
| Workload intermediate | Critical `CA:TRUE,pathlen:0`, `keyCertSign,cRLSign` | Encrypted Vault, then the protected cert-manager signing Secret |

Separate intermediates separate signing keys, **not trust domains**: both share
the root trust anchor. Accept the implications in [RKE2's custom-CA guidance](https://docs.rke2.io/security/certificates),
including its lack of certificate revocation lists.

## Generate offline

Follow [the walkthrough](deployment.md#4-generate-verify-and-back-up-the-offline-ca)
for the commands. The helper cannot detect whether a destination is encrypted.
It creates
RSA-4096/AES-256-CBC encrypted keys, a 20-year root, 15-year RKE2 intermediate and
10-year workload intermediate, verifies chains and removes temporary requests.
Enter unique key passphrases only at OpenSSL prompts, not on argv, in environment
variables or chat. A failed run can leave partial output: investigate it, never
overwrite a working hierarchy or use incomplete material.

| Output | Handling |
| --- | --- |
| `root-ca.key` | Offline only; never on a node, control machine or in Vault |
| `root-ca.pem` | Verified public trust anchor |
| `rke2-intermediate-ca.key`, `workload-intermediate-ca.key` | Encrypted signing keys; transfer only these keys into protected intermediate custody |
| `rke2-intermediate-ca.pem`, `workload-intermediate-ca.pem` | Public intermediate certificates |
| `root-ca.srl` | Retain serial-number state with offline CA records |

## Verify and back up

Both intermediates must report `OK` and the intended constraints, key usage and
lifetimes. Record SHA-256 fingerprints/expiry and schedule renewal well ahead of
expiry. The pinned RKE2 helper issues component CAs for 3700 days; its intermediate
needs a longer remaining lifetime.

Make an independent encrypted offline backup of the complete directory. Verify
certificates/fingerprints and unlock each encrypted key with, for example,
`openssl pkey -in root-ca.key -check -noout`, repeating for both intermediates.
These checks prompt and do not print keys. Store recovery passphrases separately
from the media. Loss or compromise requires recovery/rotation, not regeneration.

## Transfer intermediate material into Vault

Transfer verified public certificates and **encrypted intermediate keys only**
to protected control-machine storage. Never transfer the root key.
Create `inventory/pki/` with mode 0700 and copy all three public certificates there;
compare their fingerprints with the offline records. No private key belongs there.

Use [the local import helper](deployment.md#6-import-the-intermediate-keys) to
add the two keys to the existing whole-file encrypted Vault. It verifies the
staged certificates and their matching keys, does not take a root key, and
refuses to replace a different signing key. The deployed consumers read ordinary
PEM values from the encrypted Vault; there is no manual PEM editing step.

Keep encrypted original keys and independent backups. Git-ignore is neither
encryption nor backup. Do not use `cat`, Ansible `debug` or `ansible-vault view`
to display signing keys while troubleshooting.

## Stage and distribute public trust

Follow [deployment order](deployment.md) and the
[RKE2 token workflow](credentials.md#rke2-recovery-token). CA preparation uses the
official [pinned helper](../inventory/group_vars/all/versions.yml), generates
component CAs in private control-machine temporary storage, verifies chains and
copies only required artifacts to the initial server. New staging refuses existing
RKE2 binaries/state; temporary keys are cleaned. A live cluster rebuild requires
backups, an exact teardown/recovery scope and separate approval.

[10-configure-ca-trust.yml](../playbooks/10-configure-ca-trust.yml) installs only
the verified public root in the **Ubuntu cluster nodes'** trust stores and
updates the CA bundle. It does not configure off-cluster Windows or Ubuntu
clients. Those clients need the same verified `root-ca.pem` installed through
their OS trust management, never a private key. For the client-side steps, see
[Domain-In-A-Box: trust on Windows and Ubuntu clients](https://github.com/GMouzourou/Domain-In-A-Box/blob/main/docs/certificates.md#trust-on-windows-and-ubuntu-clients).
Cluster API clients retain their configured cluster CA verification; do not
distribute the root-only admin kubeconfig.

After verifying Secret encryption on every server,
[30-configure-workload-ca.yml](../playbooks/30-configure-workload-ca.yml) checks
the public chain, critical constraints, 90-day validity headroom and key match.
It imports only the workload intermediate into
`cert-manager/workload-ca-key-pair` and creates `domain-ca-issuer`.
Signing material uses protected stdin and suppressed logs, not a plaintext
Secret manifest. Different existing signing material/issuer settings are rejected.

The online signing Secret contains an unencrypted PEM key protected by Kubernetes
encryption at rest and RBAC. cert-manager and privileged node/cluster administrators
can access it. This is online intermediate custody, not offline key protection.

## Renewal and rotation boundaries

The CA validity gate is one-time, not continuous expiry monitoring. The CA issuer
does not automatically rotate its CA, limit leaf lifetimes to CA expiry or enforce
a domain allowlist. Restrict signing-Secret access and issuance through RBAC.

Replacing the signing Secret does not automatically reissue existing leaves.
Rotation needs reviewed trust overlap, explicit reissuance, consumer trust reload
and recovery verification. CRL/OCSP publication and effective revocation are not
automated. The workload intermediate's `pathlen:0` is not suitable for issuing
another subordinate CA for Linkerd; a future mesh pilot needs a separate design.

See [certificate operations](operations.md#backend-certificate-renewal),
[recovery](backup-and-recovery.md) and [remaining acceptance](../ROADMAP.md).
