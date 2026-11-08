# Networking and workload TLS

## Host-to-pod macvlan

Linux macvlan separates the host's parent interface from its macvlan children.
DIB controllers and Stork use secondary LAN interfaces; the host needs a separate
macvlan shim to reach them. This is not a replacement for Canal or a new default
route for ordinary node traffic.

```mermaid
flowchart LR
    Host["Node services"]
    Physical["Physical NIC: primary node IP"]
    Shim["macvlan-host: explicit shim IP"]
    Peer["Other nodes / ordinary LAN"]
    DIB["DIB primary / secondary / Stork: fixed LAN IPs"]
    Host -->|Ordinary routes| Physical --> Peer
    Host -->|Exact controller / Stork host routes| Shim --> DIB
```

Host preparation creates the shim with `noprefixroute`, exact `/32` routes in
the main and policy tables and an on-link gateway in the source-policy table.
It removes only a matching legacy kernel-connected shim subnet route and stale
owned host routes. The node primary/shim/controller/Stork addresses must differ.

Check peer routes use the physical NIC and primary source IP. Shim-selected
etcd traffic can fail peer TLS. Address/interface/rule conflicts must be resolved
deliberately, not by flushing routing tables.

## MetalLB

[30-install-metallb.yml](../../playbooks/30-install-metallb.yml) uses a verified
chart in Layer-2 mode, without FRR/BGP, and advertises the inclusive `lan` pool only
on each node's selected physical NIC, not through the shim.

[90-validate-metallb.yml](../../playbooks/90-validate-metallb.yml) creates an owned
test namespace and LoadBalancer service, checks its address is in-pool, and verifies
the expected HTTP response from all nodes **and the LAN-connected control machine**.
Resources are removed on success or failure; existing test namespaces are refused.

An allocated address is not a permanent pin. Query services after replacements:

```bash
sudo /var/lib/rancher/rke2/bin/kubectl --kubeconfig=/etc/rancher/rke2/rke2.yaml \
  get service rke2-traefik -n kube-system
```

## Bundled Traefik and certificates

[30-configure-workload-tls.yml](../../playbooks/30-configure-workload-tls.yml)
customizes only RKE2's bundled Traefik through guarded HelmChartConfig. It makes
the service a MetalLB LoadBalancer on 80/443, with permanent HTTP-to-HTTPS redirects.
Dashboard/admin exposure and cross-namespace references remain disabled.

The pinned bundled chart uses `service.spec.type`,
`ports.web.http.redirections.entryPoint` and `ports.websecure.http.tls.enabled`.
Recheck these paths against the bundled chart on RKE2 upgrades.

The same-namespace default TLSStore uses `kube-system/traefik-workload-tls`, an
RSA-2048 90-day wildcard certificate, renewed 15 days before expiry with key
rotation. A wildcard covers one label, not the apex or deeper subdomains.

Each application also requests a **named Certificate and Secret in its own
Ingress namespace**, referenced explicitly. Do not enable cross-namespace access
or TLS-verification bypasses to conceal trust/reference errors.

The [workload CA](../pki.md) imports only the workload intermediate after
all-server Secret-encryption checks. Two replicas each are configured for
cert-manager controller, webhook and cainjector, with CRDs retained.
Issuer readiness does not prove the application is serving a renewed leaf.

[90-validate-workload-tls.yml](../../playbooks/90-validate-workload-tls.yml)
creates a distinct named Certificate, disposable backend and Ingress. It verifies
chain, hostname, server purpose and exact peer fingerprints for both named and
fallback leaves from every node/control machine, plus response and redirect.
Explicit SNI and `curl --resolve` avoid reliance on lab DNS without disabling
verification. Cleanup is checked; interrupted namespaces require ownership review.

## DNS and trust are separate

Ingress TLS does not install external client trust or create application DNS.
Clients need the public lab root and controller DNS addresses.
Use `git.<lab_dns_suffix>`, `grafana.<lab_dns_suffix>` and
`rancher.<lab_dns_suffix>`, replacing the suffix with your own.

Existing application A/TXT records are explicitly owned and refuse conflicting,
partial or changed values. MetalLB reallocation requires deliberate exact-owned
record reconciliation, not record adoption. The [optional bridge](external-dns.md)
does not take over protected manual names.

NetworkPolicy coverage is currently uneven and applies to supported primary-network
paths, not a blanket firewall for Multus/macvlan LAN services. Further per-workload
hardening and traffic/runtime validation remain on the [roadmap](../../ROADMAP.md).
