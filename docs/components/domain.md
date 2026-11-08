# Domain-In-A-Box integration

Ubuntu-Lab owns hardware placement, namespaces, credentials, certificates and
the external PostgreSQL dependency. DIB owns controller behavior and recovery:
use its version-matched operator documentation rather than treating this manual
as a separate implementation of DHCP or directory procedures.

## Topology and preparation

The [lab values](../../vars/domain-in-a-box.yml) define a realm from the uppercase
DNS suffix, primary/secondary releases on different nodes and a separate fixed
Stork LAN address. Both controllers provide DNS, Kerberos and LDAP and replicate
directory data. SYSVOL has one primary writer and a read-only secondary.
Kea is hot-standby, not automatic failover.

Follow [deployment order](../deployment.md): workload issuer and PostgreSQL must
be ready, and any other DHCP server stopped before enabling Kea.

[40-prepare-domain-in-a-box.yml](../../playbooks/40-prepare-domain-in-a-box.yml):

- Requires Secret encryption on every server and matching LAN NIC names on all
  nodes because Stork can be scheduled anywhere.
- Checks namespace ownership and preserves original `dib-credentials`.
  Safe first installation uses the human domain-admin password, a generated
  LDAP password and PostgreSQL's original Stork database password.
- Refuses credential generation for retained directory volumes.
- Generates/validates paired SYSVOL SSH keys in protected Secrets, including
  matching writer identity/address.
- Requests controller certificates with Kea peer client-auth usage and a Stork
  certificate, and creates the fixed Stork network attachment.
- Creates the Stork database/role only if missing, without password replacement.

[40-install-domain-in-a-box.yml](../../playbooks/40-install-domain-in-a-box.yml)
installs the primary first, waits, then installs/joins the secondary. Retained
controller volumes without their Helm release are refused: they are not safe
fresh-provisioning inputs. Stork uses `Recreate` so replacement pods do not overlap
ownership of its LAN address.

## Release-specific documentation

The **default** is published v0.6.1, with its release-chart SHA-256 verified:

- [Multi-controller setup](https://github.com/GMouzourou/Domain-In-A-Box/blob/v0.6.1/docs/multi-controller.md).
- [Operator procedures: takeover, resume, SYSVOL and permanent loss](https://github.com/GMouzourou/Domain-In-A-Box/blob/v0.6.1/docs/operator-procedures.md).
- [Certificate rotation](https://github.com/GMouzourou/Domain-In-A-Box/blob/v0.6.1/docs/operations.md#certificate-rotation).

The DHCP DNS list, DDNS and cumulative-takeover-counter fixes previously tested
with v0.6.0 development artifacts are included in v0.6.1. Earlier lab acceptance
does not establish that the published release is deployed. Preserve development
overrides until an approved upgrade and use documentation matching the actual
installed artifact.
See [release profiles](../operations.md#release-profiles) and [history](../history.md).

The v0.6.1 chart supports DIB's `peer.*` API and still accepts Ubuntu-Lab's explicit
join, SYSVOL, DHCP peer and Stork fields. These values are retained to avoid
unnecessary configuration changes; simplification requires review of installed
Helm values.

## Operational boundaries

- Edit policy only while the SYSVOL writer is available; no automatic writer/FSMO transfer.
- Directory availability depends on clients reaching a surviving controller.
  Gitea still has primary-only LDAP even though the domain has two controllers.
- **Fence the primary before manual DHCP takeover.** Withdraw the secondary's
  serving scope before the primary resumes. Follow the matching DIB runbook;
  a confirmation flag is not evidence of actual fencing.
- Controller IP changes require coordinated offline persisted-state, certificate,
  DNS and shim-route migration. Inventory/Helm changes alone are unsafe; see
  [DIB #52](https://github.com/GMouzourou/Domain-In-A-Box/issues/52).
- A controller storage snapshot is not an automatic AD restore strategy.
- Teardown is destructive domain replacement, not recovery; see
  [operations](../operations.md#destructive-teardown).

## Validation

[90-validate-domain-in-a-box.yml](../../playbooks/90-validate-domain-in-a-box.yml)
checks placement/rollouts, actual addresses and DNS records, directory replication,
SYSVOL integrity/modes, DHCP state/DNS options, Stork strategy/attachment, and
trusted service paths from the nodes. It does not prove Windows/GPO or
off-cluster disaster restoration.

Keep [protected recovery](../backup-and-recovery.md) and the
[remaining acceptance gates](../../ROADMAP.md) separate from installer success.
