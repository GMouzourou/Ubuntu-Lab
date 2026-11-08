# Ubuntu-Lab project plan

The deployment plan has been separated into reusable guidance and historical
evidence:

- [Roadmap](ROADMAP.md): remaining work, acceptance gates and issue links.
- [Operator manual](docs/README.md): prerequisites through day-to-day operation.
- [Deployment order](docs/deployment.md): canonical stages and safety boundaries.
- [Development history](docs/history.md): the archived plan, original-notes
  reconciliation, dated version review and measured lab acceptance.

The default DIB and optional bridge profiles are pinned to published v0.6.1
with verified chart checksums. The recorded development lab used v0.6.0
overrides; changing defaults is not an approved live migration. See
[release profiles](docs/operations.md#release-profiles).

Local checks do not authorize a live rollout, disk enrollment, credential
rotation, publication or destructive recovery. Keep original credentials,
protected backups and explicit maintenance approval.
