# Development checks

See the [manual index](README.md) for operator guidance and
[roadmap](../ROADMAP.md) for remaining acceptance.

Run checks from the project root, using the pinned Python dependencies:

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
make check
```

For an existing environment managed by `uv`, use
`uv pip install --python .venv/bin/python -r requirements-dev.txt` instead.
Docker is required for the digest-pinned ShellCheck container; no Docker daemon
is needed on lab nodes.

| Command | Checks |
| --- | --- |
| `make test` | Unit tests and synthetic, local Ansible integration tests |
| `make syntax` | Every playbook entry point, using the public example inventory |
| `make lint` | ansible-lint and yamllint |
| `make shellcheck` | The CA script and rendered shell templates |
| `make check` | All of the above |

These checks do not connect to lab nodes, apply Kubernetes resources, decrypt
operator Vaults, enroll disks or change a live deployment. Integration tests use
temporary synthetic Vaults and fake kubectl commands. Syntax and lint checks are
not evidence of live availability or permission for a rollout.

### Opt-in real Helm lifecycle acceptance

The [infrastructure tests](../tests/test_infrastructure_templates.py) include an
opt-in real Helm/Ansible test. By default it is skipped, keeping `make check`
offline. Explicitly enabling it **does apply resources** to a disposable cluster:

```bash
LAB_LIFECYCLE_KUBECONFIG=/absolute/path/to/disposable.kubeconfig \
LAB_LIFECYCLE_HELM=/absolute/path/to/helm \
LAB_LIFECYCLE_KUBECTL=/absolute/path/to/kubectl \
.venv/bin/python -m unittest \
  tests.test_infrastructure_templates.InfrastructureTemplateTests.test_real_helm_upgrade_retains_data_rejects_stale_plans_and_rolls_back_failed_manifests
```

Create a task-owned kind cluster named `lab-lifecycle-80360d05`; the test refuses
other context names. Use a fresh `lab-lifecycle` namespace with a working default
storage class. Never repoint an existing/operator kubeconfig to satisfy the guard.
The test leaves its PVC and release for inspection; explicitly clean only this
owned fixture before rerunning or remove the owned cluster afterward.

The test executes the shared helper, translating only host filesystem/tool paths
and ownership for local execution. It packages synthetic chart versions and proves
default upgrade refusal, exact-source/target maintenance, version-only apply,
stale-plan refusal, unchanged rerun, failed-target atomic manifest rollback and
retained PVC/PV identity and original marker data. This is not application schema
rollback, credential rotation, policy-enforcement or off-cluster restore evidence.

[check_shell_templates.py](../scripts/check_shell_templates.py) renders templates
using only [synthetic inventory](../tests/inventory-valid.yml), public defaults
and explicit test values. Both Stork reset/non-reset and reserved/non-reserved
directory-account branches are included. Templates are linted, never executed.
The ShellCheck container has no network, a read-only filesystem and no added
capabilities; only the generated test scripts are mounted.

Python lint dependencies are pinned in [requirements-dev.txt](../requirements-dev.txt).
The ShellCheck image is pinned by digest in its renderer. The
[CI workflow](../.github/workflows/check.yml) uses commit-pinned GitHub actions
and read-only repository permissions; Dependabot proposes Python/action updates.
No third-party Ansible collections are required.

Long YAML lines are allowed deliberately for argv expressions, embedded scripts
and pinned URLs. Other YAML formatting and Ansible lint rules remain enforced.
Formatting fixes need the regression tests afterward: Kubernetes Secret
`defaultMode` must remain numeric, whereas Ansible file `mode` is a quoted string.
Do not accept a formatter's conversion between these types.

## Updating the Domain-In-A-Box release pins

Choose an explicit published release; a leading `v` is optional:

```bash
make update-dib-version DIB_VERSION=0.6.1
git diff -- inventory/group_vars/all/versions.yml
```

This downloads `SHA256SUMS` and both controller/ExternalDNS bridge charts from
the selected DIB GitHub release over verified HTTPS. It checks each archive's
SHA-256 and chart name/version/appVersion before atomically updating only the
four version/checksum pins in
[versions.yml](../inventory/group_vars/all/versions.yml). Both charts must be
published and verifiable; missing or invalid assets leave the pins unchanged.
Unrelated pins, comments and formatting are preserved. Repeating the command
for an unchanged release verifies it without rewriting the file.

Review the diff, matching release notes, and any version-specific documentation,
then run the relevant checks before committing. This command does not edit
inventory overrides, install charts, approve maintenance or migrate a live lab.
Existing development overrides still need the separate
[release-profile review](operations.md#release-profiles).

## Shared safeguards

Application installers share the all-server Secret-encryption gate, namespace
ownership checks, namespace creation and Certificate ownership/apply/readiness
flow. Namespace checking and creation remain separate so each installer's
prerequisite/recovery checks run in their original order. Creation verifies that
the prior ownership query covered the exact requested namespace.

Secret imports and resolution retain their immutable-value, ownership and
persistent-data guards. Secret-bearing include calls suppress output while their
sanitized failure messages remain visible. Tests enforce protection of templated
credential payloads/assertions and ensure localhost delegation cannot inherit sudo.
Read-only kubectl operations still need root to access the protected cluster-admin
kubeconfig; do not make it world-readable to remove escalation.

NetworkPolicy templates keep explicit `policyTypes` but omit empty rule lists,
matching API-server normalization. An explicit `Egress` type without rules still
denies outbound traffic; rendering `egress: []` instead causes perpetual
`kubectl apply` patches. The guard tests emulate this normalization and verify
unchanged reruns as well as ownership and whole-selector refusal.

DNS ownership logic continues to use the shared application DNS script. Small,
service-specific rollout commands remain explicit, including their distinct
timeouts. The published v0.6.1 DIB chart accepts both `peer.*` inputs and the
explicit legacy fields currently supplied by Ubuntu-Lab. Keep this release-pin
update separate from any simplification of existing-release values.

The harmless PostgreSQL retry-variable rename for ShellCheck changes its reloader
source checksum. An approved apply can therefore trigger a database pod rollout,
as with the earlier project-path migration. Preserve recovery/maintenance guards;
offline checks do not authorize this change on the live lab. Isolated hardening
evidence is recorded in [history](history.md); complete authenticated application
integration and approved live acceptance remain distinct gates.
