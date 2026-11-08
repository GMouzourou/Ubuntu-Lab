# Development checks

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

DNS ownership logic continues to use the shared application DNS script. Small,
service-specific rollout commands remain explicit, including their distinct
timeouts. DIB's new `peer.*` inputs cannot replace the legacy fields while the
published default chart remains v0.5.1; that migration belongs with compatible
release pins and reviewed existing-release values.

The harmless PostgreSQL retry-variable rename for ShellCheck changes its reloader
source checksum. An approved apply can therefore trigger a database pod rollout,
as with the earlier project-path migration. Preserve recovery/maintenance guards;
offline checks do not authorize this change on the live lab. Broader application
NetworkPolicy/security-context hardening still needs separate compatibility and
runtime verification.
