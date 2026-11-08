# Optional ExternalDNS bridge

The bridge is developed and released with
[Domain-In-A-Box](https://github.com/GMouzourou/Domain-In-A-Box), not as a second
Ubuntu-Lab provider implementation. Use the bridge/authority documentation from
the same DIB artifact checkout when testing an unpublished build.

## Release gate and authority

[external-dns.yml](../../vars/external-dns.yml) watches Traefik Ingresses using
ExternalDNS v0.24.0, a dedicated ordinary AD account and stable TXT owner ID.
It constrains targets to the exact inventory MetalLB range and protects
`git`, `grafana` and `rancher` manual names.

The default bridge version is v0.6.1, with a verified release-chart SHA-256 in
[versions.yml](../../inventory/group_vars/all/versions.yml). The image tag follows
that version. Do not disable checksum verification or use a local archive as
though it were a published release.

The recorded development lab used its retained local chart and sideloaded image.
Before migrating it, review any **non-secret** values override with matching
`external_dns_chart_url`, `external_dns_chart_sha256` and `external_dns_image_tag`.
Preserve its existing owner ID/credentials and inspect installed values first.

The bridge uses verified-LDAPS listing and GSS-TSIG updates without unsigned
zone transfers. Its name/type/target policy is not server-side tenant isolation:
the ordinary AD credential has broader directory/DNS authority than the bridge
allows through its API. Namespace filters do not make it a multi-tenant boundary.

## Preparation and install

After DIB, workload trust and MetalLB are ready:

```bash
.venv/bin/ansible-playbook playbooks/40-prepare-external-dns.yml --ask-vault-pass --ask-become-pass
.venv/bin/ansible-playbook playbooks/40-install-external-dns.yml --ask-become-pass
```

Omit `--ask-become-pass` only if the node account has passwordless sudo.
An explicitly approved development profile still needs its matching artifact
override, not passwords in extra values.

Preparation checks all-server encryption, namespace/Secret ownership and the
existing AD identity. A machine password is generated only on safe initial
preparation and then reused from `dns-credentials`; explicit Vault overrides
must match. Missing credentials in an existing namespace require recovery
investigation. See [credential guards](../credentials.md).

Credentials are staged privately for provisioning and removed afterward.
ACL reconciliation can report a preparation change; it is not password rotation.
Failed Helm releases or changed installed values require explicit reconciliation,
not bypassing installer guards.

The `external-dns` tag is opt-in in [site.yml](../../site.yml); its preparation and
installation are excluded from the ordinary run.

## Registration and maintenance

Use `external-dns.kubernetes.io/` annotations; legacy annotation support is disabled.
New eligible flat names receive address records with ownership TXT records.
Protected Ingress names are skipped with warnings so unrelated names can reconcile.
Never implicitly adopt administrator/manual records or change the owner ID to
take them over.

Real development lifecycle/failover evidence is in [history](../history.md);
it does not prove server-side least privilege or every future release's behavior.
Validate create/update/delete and cleanup on exact-owned disposable records.
Keep replication/controller failover and protected-record preservation in acceptance.

Arrange explicit AD password rotation before expiry and a rollout after trust
rotation. The current installer is not an automatic rotation mechanism.
