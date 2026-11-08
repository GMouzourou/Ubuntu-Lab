import base64
import hashlib
import json
import os
import shlex
import subprocess
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import yaml
from ansible.template import Templar, trust_as_template
from jinja2 import Environment, FileSystemLoader, StrictUndefined


ROOT = Path(__file__).resolve().parents[1]
PINS = yaml.safe_load((ROOT / "inventory/group_vars/all/versions.yml").read_text())
TEMPLATES = Environment(
    loader=FileSystemLoader(ROOT / "templates"),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


def trust_tree(value):
    if isinstance(value, str):
        return trust_as_template(value)
    if isinstance(value, list):
        return [trust_tree(item) for item in value]
    if isinstance(value, dict):
        return {key: trust_tree(item) for key, item in value.items()}
    return value


class InfrastructureTemplateTests(unittest.TestCase):
    def test_chart_maintenance_rejects_stale_scope_values_and_downgrades(self):
        tasks = yaml.safe_load((ROOT / "tasks/require-chart-maintenance.yml").read_text())
        expected = {"image": {"tag": "18.7-trixie"}}
        digest = hashlib.sha256(json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        release = {"name": "postgresql", "namespace": "postgres", "chart": "postgresql-2.1.0",
                   "revision": "4", "status": "deployed"}
        context = {
            "chart_name": "postgresql", "chart_namespace": "postgres", "chart_version": "2.2.0", "chart_sha256": "1" * 64,
            "chart_values": expected, "chart_existing_values": {"stdout": json.dumps(expected), "rc": 0},
            "chart_releases": {"stdout": json.dumps([release])}, "release": release, "source_version": "2.1.0",
            "chart_maintenance": {
                "namespace": "postgres", "release": "postgresql", "source_chart": "postgresql-2.1.0",
                "source_revision": 4, "source_values_sha256": digest,
                "target_chart": "postgresql-2.2.0", "target_chart_sha256": "1" * 64, "target_values_sha256": digest,
            },
        }

        def accepted(candidate):
            return all(
                Templar(variables=candidate).evaluate_expression(trust_as_template(condition))
                for task in tasks for condition in task["ansible.builtin.assert"]["that"]
            )

        self.assertTrue(accepted(context))
        for field, value in (
            ("namespace", "other"), ("release", "other"), ("source_revision", 3),
            ("source_chart", "postgresql-2.0.0"), ("source_values_sha256", "0" * 64),
            ("target_chart", "postgresql-2.3.0"), ("target_values_sha256", "0" * 64),
            ("target_chart_sha256", "0" * 64),
        ):
            with self.subTest(field=field):
                candidate = deepcopy(context)
                candidate["chart_maintenance"][field] = value
                self.assertFalse(accepted(candidate))
        for status in ("failed", "pending-upgrade"):
            candidate = deepcopy(context)
            candidate["release"]["status"] = status
            self.assertFalse(accepted(candidate))
        candidate = deepcopy(context)
        candidate["chart_version"] = "2.0.0"
        candidate["chart_maintenance"]["target_chart"] = "postgresql-2.0.0"
        self.assertFalse(accepted(candidate))
        candidate = deepcopy(context)
        candidate["source_version"] = "v2.1.0"
        candidate["chart_version"] = "v2.2.0"
        candidate["chart_maintenance"]["target_chart"] = "postgresql-v2.2.0"
        self.assertTrue(accepted(candidate))

    def test_version_only_chart_maintenance_applies_and_is_atomic(self):
        tasks = yaml.safe_load((ROOT / "tasks/install-pinned-chart.yml").read_text())
        upgrade = next(task for task in tasks if task["name"].startswith("Apply the pinned release"))
        values = {"auth": {"existingSecret": "postgres-auth"}}
        context = {
            "chart_name": "postgresql", "chart_namespace": "postgres", "chart_version": "2.2.0",
            "chart_maintenance": {"source_revision": 4}, "chart_values": values,
            "chart_existing_values": {"stdout": json.dumps(values)},
            "chart_releases": {"stdout": json.dumps([{"chart": "postgresql-2.1.0", "status": "deployed"}])},
        }
        templar = Templar(variables=context)
        self.assertTrue(templar.evaluate_expression(trust_as_template(upgrade["when"])))
        argv = templar.template(trust_as_template(upgrade["ansible.builtin.command"]["argv"]))
        self.assertIn("--atomic", argv)
        context["chart_releases"]["stdout"] = json.dumps([{"chart": "postgresql-2.2.0", "status": "deployed"}])
        self.assertFalse(Templar(variables=context).evaluate_expression(trust_as_template(upgrade["when"])))

    @unittest.skipUnless(os.environ.get("LAB_LIFECYCLE_KUBECONFIG"), "requires a dedicated lifecycle kind fixture")
    def test_real_helm_upgrade_retains_data_rejects_stale_plans_and_rolls_back_failed_manifests(self):
        kubeconfig = os.environ["LAB_LIFECYCLE_KUBECONFIG"]
        helm = os.environ["LAB_LIFECYCLE_HELM"]
        kubectl = os.environ["LAB_LIFECYCLE_KUBECTL"]
        context_name = subprocess.check_output(
            [kubectl, "--kubeconfig", kubeconfig, "config", "current-context"], text=True
        ).strip()
        self.assertEqual("kind-lab-lifecycle-80360d05", context_name, "Refusing non-fixture cluster")
        namespace = "lab-lifecycle"

        def run_helm(*arguments):
            return subprocess.check_output([helm, "--kubeconfig", kubeconfig, *arguments], text=True)

        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory)
            chart = fixture / "source"
            (chart / "templates").mkdir(parents=True)
            (fixture / "charts").mkdir()
            (chart / "values.yaml").write_text("fail: false\n")
            (chart / "templates/workload.yaml").write_text("""\
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: lifecycle-data
  annotations:
    helm.sh/resource-policy: keep
spec:
  accessModes: [ReadWriteOnce]
  resources:
    requests:
      storage: 16Mi
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: lifecycle
spec:
  replicas: 1
  strategy:
    type: Recreate
  selector:
    matchLabels:
      app: lifecycle
  template:
    metadata:
      labels:
        app: lifecycle
      annotations:
        lifecycle/chart-version: {{ .Chart.Version | quote }}
    spec:
      automountServiceAccountToken: false
      containers:
        - name: workload
          image: busybox:1.37.0
          command: [sh, -ec, "test -f /data/marker || echo original-data >/data/marker; exec sleep 3600"]
          readinessProbe:
            exec:
              command: [sh, -ec, {{ if .Values.fail }}"exit 1"{{ else }}"test -f /data/marker"{{ end }}]
            periodSeconds: 1
          volumeMounts:
            - name: data
              mountPath: /data
      volumes:
        - name: data
          persistentVolumeClaim:
            claimName: lifecycle-data
""")
            artifacts = {}
            for version in ("1.0.0", "1.1.0", "1.2.0"):
                (chart / "Chart.yaml").write_text(yaml.safe_dump({
                    "apiVersion": "v2", "name": "lifecycle", "version": version,
                }))
                run_helm("package", str(chart), "--destination", str(fixture))
                archive = fixture / f"lifecycle-{version}.tgz"
                artifacts[version] = (archive.as_uri(), hashlib.sha256(archive.read_bytes()).hexdigest())

            def translate(value):
                if isinstance(value, str):
                    return value.replace("/var/lib/ubuntu-lab/charts", str(fixture / "charts")).replace(
                        "/usr/local/bin/helm", helm
                    ).replace("--kubeconfig=/etc/rancher/rke2/rke2.yaml", "--kubeconfig=" + kubeconfig).replace(
                        "default('15m')", "default('45s')"
                    )
                if isinstance(value, list):
                    return [translate(item) for item in value]
                if isinstance(value, dict):
                    return {key: translate(item) for key, item in value.items() if key not in ("owner", "group")}
                return value

            helper = translate(yaml.safe_load((ROOT / "tasks/install-pinned-chart.yml").read_text()))
            (fixture / "install.yml").write_text(yaml.safe_dump(helper))
            (fixture / "require-chart-maintenance.yml").write_text(
                (ROOT / "tasks/require-chart-maintenance.yml").read_text()
            )
            variables = {
                "chart_name": "lifecycle", "chart_namespace": namespace,
                "rke2_version": "v1.32.2+rke2r1", "chart_values": {"fail": False},
            }

            def apply(version, maintenance=None):
                url, digest = artifacts[version]
                play = {
                    "hosts": "localhost", "connection": "local", "gather_facts": False,
                    "vars": variables | {"chart_version": version, "chart_url": url, "chart_sha256": digest},
                    "tasks": [{"ansible.builtin.include_tasks": str(fixture / "install.yml")}],
                }
                if maintenance is not None:
                    play["vars"]["chart_maintenance"] = maintenance
                path = fixture / "play.yml"
                path.write_text(yaml.safe_dump([play]))
                return subprocess.run(
                    [str(Path(os.sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(path)],
                    cwd=ROOT, env=os.environ | {"ANSIBLE_CONFIG": str(ROOT / "ansible.cfg")},
                    text=True, capture_output=True, timeout=150,
                )

            def source_plan(version):
                release = json.loads(run_helm("list", "--all", "-n", namespace, "-o", "json"))[0]
                values = json.loads(run_helm("get", "values", "lifecycle", "-n", namespace, "-o", "json"))
                return {
                    "namespace": namespace, "release": "lifecycle", "source_chart": release["chart"],
                    "source_revision": int(release["revision"]),
                    "source_values_sha256": hashlib.sha256(
                        json.dumps(values, sort_keys=True, separators=(",", ":")).encode()
                    ).hexdigest(),
                    "target_chart": "lifecycle-" + version,
                    "target_chart_sha256": artifacts[version][1],
                    "target_values_sha256": hashlib.sha256(
                        json.dumps(variables["chart_values"], sort_keys=True, separators=(",", ":")).encode()
                    ).hexdigest(),
                }

            result = apply("1.0.0")
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            claim = subprocess.check_output(
                [kubectl, "--kubeconfig", kubeconfig, "-n", namespace, "get", "pvc/lifecycle-data",
                 "-o", "jsonpath={.metadata.uid} {.spec.volumeName}"], text=True
            )
            result = apply("1.1.0")
            self.assertNotEqual(0, result.returncode, "Unapproved version change succeeded")
            plan = source_plan("1.1.0")
            result = apply("1.1.0", plan)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            revision = source_plan("1.1.0")["source_revision"]
            self.assertEqual(2, revision, "Version-only change did not invoke Helm")
            result = apply("1.1.0", plan)
            self.assertNotEqual(0, result.returncode, "Stale approval was reused")
            result = apply("1.1.0")
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertEqual(revision, source_plan("1.1.0")["source_revision"], "Rerun upgraded unchanged release")
            variables["chart_values"] = {"fail": True}
            result = apply("1.2.0", source_plan("1.2.0"))
            self.assertNotEqual(0, result.returncode, "Failed target was reported successful")
            release = json.loads(run_helm("list", "--all", "-n", namespace, "-o", "json"))[0]
            self.assertEqual(("lifecycle-1.1.0", "deployed"), (release["chart"], release["status"]))
            self.assertEqual({"fail": False}, json.loads(run_helm("get", "values", "lifecycle", "-n", namespace, "-o", "json")))
            after = subprocess.check_output(
                [kubectl, "--kubeconfig", kubeconfig, "-n", namespace, "get", "pvc/lifecycle-data",
                 "-o", "jsonpath={.metadata.uid} {.spec.volumeName}"], text=True
            )
            self.assertEqual(claim, after, "PVC or PV identity changed")
            marker = subprocess.check_output(
                [kubectl, "--kubeconfig", kubeconfig, "-n", namespace, "exec", "deployment/lifecycle",
                 "--", "cat", "/data/marker"], text=True
            )
            self.assertEqual("original-data", marker.strip())

    def test_chart_post_renderer_is_scoped_and_optional(self):
        tasks = yaml.safe_load((ROOT / "tasks/install-pinned-chart.yml").read_text())
        upgrade = next(task for task in tasks if task["name"].startswith("Apply the pinned release"))
        context = {"chart_name": "valkey", "chart_namespace": "valkey", "chart_version": "0.12.1"}
        command = Templar(variables=context).template(trust_as_template(upgrade["ansible.builtin.command"]["argv"]))
        self.assertNotIn("--post-renderer", command)
        context["chart_post_renderer"] = "/protected/postgresql-post-renderer.sh"
        command = Templar(variables=context).template(trust_as_template(upgrade["ansible.builtin.command"]["argv"]))
        self.assertEqual(["--post-renderer", context["chart_post_renderer"]], command[-2:])

    def test_postgresql_reload_projection_preserves_private_key_mode_and_main_image(self):
        script = TEMPLATES.get_template("postgresql-post-renderer.sh.j2").render(
            chart_namespace="postgres", lab_project_dir=str(ROOT),
            lookup=lambda name, path: Path(path).read_text(),
        )
        patch = yaml.safe_load(script.split('cat >"$directory/patch.yaml" <<\'YAML\'\n')[1].split("\nYAML")[0])
        kustomization = yaml.safe_load(script.split('cat >"$directory/kustomization.yaml" <<\'YAML\'\n')[1].split("\nYAML")[0])
        spec = patch["spec"]["template"]["spec"]
        tls_volume = next(volume for volume in spec["volumes"] if volume["name"] == "tls")
        self.assertEqual(0o640, tls_volume["secret"]["defaultMode"])
        self.assertTrue(spec["shareProcessNamespace"])
        self.assertTrue(all(mount["readOnly"] for mount in spec["containers"][0]["volumeMounts"]))
        self.assertEqual(
            "spec.template.spec.containers.[name=postgresql].image",
            kustomization["replacements"][0]["source"]["fieldPath"],
        )
        self.assertEqual(
            ["spec.template.spec.containers.[name=tls-reloader].image"],
            kustomization["replacements"][0]["targets"][0]["fieldPaths"],
        )
        values = yaml.safe_load((ROOT / "playbooks/30-install-postgresql.yml").read_text())[0]["vars"]["chart_values"]
        self.assertFalse(values["tls"]["volumePermissions"]["enabled"])

    def test_postgresql_tls_reload_rejects_invalid_material_and_requires_served_identity(self):
        script = ROOT / "templates/postgresql-tls-reload.sh.j2"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bins = root / "bin"
            bins.mkdir()
            version = root / "tls" / "version"
            version.mkdir(parents=True)
            (version.parent / "..data").symlink_to(version)
            for name in ("old", "new"):
                subprocess.run(
                    ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                     "-days", "1", "-subj", "/CN=postgres.postgres.svc.cluster.local",
                     "-addext", "subjectAltName=DNS:postgres.postgres.svc.cluster.local",
                     "-addext", "extendedKeyUsage=serverAuth",
                     "-keyout", str(root / f"{name}.key"), "-out", str(root / f"{name}.crt")],
                    check=True, capture_output=True,
                )
            (bins / "openssl").write_text(
                '#!/bin/bash\nif [[ "$1" == s_client ]]; then cat "$PEER_CERT"; '
                'else exec /usr/bin/openssl "$@"; fi\n'
            )
            (bins / "pg_ctl").write_text(
                '#!/bin/bash\nprintf "%s\\n" "$*" >>"$SIGNALS"\n'
                'if [[ "${3:-}" == reload && "$CHANGE_PEER" == yes ]]; then '
                'cp "$NEW_CERT" "$PEER_CERT"; fi\n'
            )
            (bins / "sleep").write_text("#!/bin/sh\nexit 0\n")
            for path in bins.iterdir():
                path.chmod(0o700)
            for case in ("malformed-certificate", "mismatched-key", "unchanged-peer", "renewed-peer"):
                with self.subTest(case=case):
                    (version / "tls.crt").write_bytes((root / "new.crt").read_bytes())
                    (version / "tls.key").write_bytes((root / "new.key").read_bytes())
                    (version / "ca.crt").write_bytes((root / "new.crt").read_bytes())
                    peer = root / "peer.crt"
                    peer.write_bytes((root / "old.crt").read_bytes())
                    signals = root / "signals"
                    signals.unlink(missing_ok=True)
                    if case == "malformed-certificate":
                        (version / "tls.crt").write_text("not a certificate")
                    elif case == "mismatched-key":
                        (version / "tls.key").write_bytes((root / "old.key").read_bytes())
                    result = subprocess.run(
                        ["bash", str(script), "once"], text=True, capture_output=True,
                        env=os.environ | {
                            "PATH": str(bins) + os.pathsep + os.environ["PATH"],
                            "POSTGRES_TLS_DIRECTORY": str(version.parent),
                            "POSTGRES_TLS_SERVER_NAME": "postgres.postgres.svc.cluster.local",
                            "PGDATA": str(root / "pgdata"), "SIGNALS": str(signals),
                            "PEER_CERT": str(peer), "NEW_CERT": str(root / "new.crt"),
                            "CHANGE_PEER": "yes" if case == "renewed-peer" else "no",
                        },
                    )
                    if case == "renewed-peer":
                        self.assertEqual(0, result.returncode, result.stderr)
                        self.assertIn("renewed serving certificate verified", result.stderr)
                        self.assertEqual((root / "new.crt").read_bytes(), peer.read_bytes())
                    else:
                        self.assertNotEqual(0, result.returncode)
                        self.assertIn("ERROR:", result.stderr)
                        self.assertNotIn("serving certificate verified:", result.stderr)
                        self.assertEqual((root / "old.crt").read_bytes(), peer.read_bytes())
                    if case in ("malformed-certificate", "mismatched-key"):
                        self.assertFalse(signals.exists())
                    else:
                        self.assertIn(" reload\n", signals.read_text())

    def test_containerd_apparmor_override_allows_only_the_stacked_same_container_peer(self):
        profile = (ROOT / "templates/cri-containerd.apparmor.d.j2").read_text()
        self.assertIn("profile cri-containerd.apparmor.d ", profile)
        self.assertIn(
            "signal (send,receive) peer=cri-containerd.apparmor.d//&unconfined,", profile
        )
        self.assertIn(
            "ptrace (trace,tracedby,read,readby) peer=cri-containerd.apparmor.d//&unconfined,",
            profile,
        )
        self.assertIn("signal (send,receive) peer=cri-containerd.apparmor.d,", profile)
        self.assertIn("ptrace (trace,tracedby,read,readby) peer=cri-containerd.apparmor.d,", profile)
        self.assertNotIn("cri-containerd.apparmor.d//&*", profile)
        self.assertNotIn("kernel.apparmor_restrict_unprivileged_unconfined=0", profile)

    def test_failed_chart_recovery_requires_explicit_approval_and_unchanged_values(self):
        tasks = yaml.safe_load((ROOT / "tasks/install-pinned-chart.yml").read_text())
        release_guard = next(
            task for task in tasks if task["name"] == "Refuse implicit version changes or unresolved failed releases"
        )
        conditions = release_guard["ansible.builtin.assert"]["that"]

        def accepted(status, approved, chart="postgresql-2.2.0"):
            context = {
                "release": {"chart": chart, "status": status},
                "chart_name": "postgresql",
                "chart_version": "2.2.0",
                "chart_recovery_approved": approved,
            }
            return all(
                Templar(variables=context).evaluate_expression(trust_as_template(condition))
                for condition in conditions
            )

        self.assertTrue(accepted("deployed", False))
        self.assertFalse(accepted("failed", False))
        self.assertTrue(accepted("failed", True))
        self.assertFalse(accepted("failed", True, chart="postgresql-2.1.0"))
        self.assertFalse(accepted("pending-upgrade", True))

        values_guard = next(
            task for task in tasks if task["name"] == "Require unchanged values before recovering a failed chart release"
        )
        values_condition = trust_as_template(values_guard["ansible.builtin.assert"]["that"][1])
        expected = {"image": {"tag": "18.7-trixie"}}
        context = {
            "chart_existing_values": {"stdout": json.dumps(expected), "rc": 0},
            "chart_values": expected,
        }
        self.assertTrue(Templar(variables=context).evaluate_expression(values_condition))
        context["chart_existing_values"]["stdout"] = json.dumps({"image": {"tag": "18.6"}})
        self.assertFalse(Templar(variables=context).evaluate_expression(values_condition))

    def test_layer2_advertisements_use_each_nodes_own_physical_interface(self):
        hosts = {"node1": {"lan_interface": "eno1"}, "node2": {"lan_interface": "enp2s0"}}
        pool, *advertisements = yaml.safe_load_all(
            TEMPLATES.get_template("metallb-pool.yaml.j2").render(
                groups={"rke2_servers": list(hosts)},
                hostvars=hosts,
                metallb_start="192.168.2.50",
                metallb_end="192.168.2.99",
            )
        )
        self.assertEqual(["192.168.2.50-192.168.2.99"], pool["spec"]["addresses"])
        self.assertEqual(len(hosts), len(advertisements))
        for node, advertisement in zip(hosts, advertisements):
            self.assertEqual([hosts[node]["lan_interface"]], advertisement["spec"]["interfaces"])
            self.assertEqual(
                [{"matchLabels": {"kubernetes.io/hostname": node}}],
                advertisement["spec"]["nodeSelectors"],
            )
            self.assertEqual([pool["metadata"]["name"]], advertisement["spec"]["ipAddressPools"])

    def test_storage_reader_moves_nodes_without_recreating_the_claim(self):
        context = {
            "groups": {"rke2_servers": ["node1", "node2", "node3"]},
            "longhorn_test_namespace": "storage-test",
            "longhorn_test_image": "busybox:test",
        }
        template = TEMPLATES.get_template("longhorn-smoke-test.yaml.j2")
        claim, writer = yaml.safe_load_all(
            template.render(**context, longhorn_test_phase="writer")
        )
        reader_documents = list(
            yaml.safe_load_all(template.render(**context, longhorn_test_phase="reader"))
        )
        self.assertEqual(1, len(reader_documents))
        reader = reader_documents[0]
        self.assertNotEqual(writer["spec"]["nodeName"], reader["spec"]["nodeName"])
        self.assertEqual("longhorn", claim["spec"]["storageClassName"])
        for pod in (writer, reader):
            self.assertEqual(
                claim["metadata"]["name"],
                pod["spec"]["volumes"][0]["persistentVolumeClaim"]["claimName"],
            )
            self.assertEqual(claim["metadata"]["namespace"], pod["metadata"]["namespace"])
        self.assertIn("sync", writer["spec"]["containers"][0]["command"][-1])
        self.assertIn("cat /data/probe", reader["spec"]["containers"][0]["command"][-1])

    def test_signing_secret_keeps_parseable_pem_through_ansible_and_json(self):
        play = yaml.safe_load((ROOT / "playbooks/30-configure-workload-ca.yml").read_text())[0]
        import_tasks = next(task["block"] for task in play["tasks"] if "block" in task)
        secret_input = next(
            task["ansible.builtin.command"]["stdin"]
            for task in import_tasks
            if task["name"].startswith("Create the signing Secret")
        )
        key = subprocess.run(
            ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        for source in (key, key.strip(), "\n" + key + "\n"):
            with self.subTest(trailing_newline=source.endswith("\n")):
                context = {
                    "workload_pki": {"workload_intermediate_ca_key": source},
                    "workload_ca_chain": "public-chain\n",
                    "workload_ca_secret_name": "workload-ca-key-pair",
                }
                context["workload_ca_key"] = Templar(variables=context).template(
                    trust_as_template(play["vars"]["workload_ca_key"])
                )
                payload = Templar(variables=context).template(trust_as_template(secret_input))
                transported = base64.b64decode(json.loads(payload)["data"]["tls.key"])
                verification = subprocess.run(
                    ["openssl", "pkey", "-check", "-noout"],
                    input=transported,
                    capture_output=True,
                )
                self.assertEqual(0, verification.returncode, verification.stderr)
                self.assertTrue(transported.endswith(b"\n"))
                self.assertNotIn(b"\\n", transported)

    def test_named_ingress_and_fallback_use_distinct_same_namespace_secrets(self):
        certificate, pod, service, ingress = yaml.safe_load_all(
            TEMPLATES.get_template("workload-tls-smoke-test.yaml.j2").render(
                workload_tls_test_namespace="tls-test",
                workload_tls_test_hostname="tls-smoke.example.home.arpa",
                workload_tls_test_image="busybox:test",
                rke2_initial_server="node1",
            )
        )
        wildcard, store = yaml.safe_load_all(
            TEMPLATES.get_template("traefik-workload-tls.yaml.j2").render(
                lab_dns_suffix="example.home.arpa"
            )
        )
        self.assertEqual(certificate["spec"]["dnsNames"], ingress["spec"]["tls"][0]["hosts"])
        self.assertEqual(
            certificate["spec"]["secretName"], ingress["spec"]["tls"][0]["secretName"]
        )
        self.assertEqual(
            {certificate["metadata"]["namespace"]},
            {resource["metadata"]["namespace"] for resource in (pod, service, ingress)},
        )
        self.assertEqual(
            wildcard["spec"]["secretName"], store["spec"]["defaultCertificate"]["secretName"]
        )
        self.assertEqual(wildcard["metadata"]["namespace"], store["metadata"]["namespace"])
        self.assertNotEqual(certificate["spec"]["secretName"], wildcard["spec"]["secretName"])
        self.assertEqual(["*.example.home.arpa"], wildcard["spec"]["dnsNames"])

    def test_packaged_ingress_uses_current_chart_paths_without_exposing_dashboard(self):
        manifest = yaml.safe_load(
            TEMPLATES.get_template("rke2-traefik-config.yaml.j2").render()
        )
        values = yaml.safe_load(manifest["spec"]["valuesContent"])
        self.assertEqual("HelmChartConfig", manifest["kind"])
        self.assertEqual("LoadBalancer", values["service"]["spec"]["type"])
        self.assertEqual(
            "websecure", values["ports"]["web"]["http"]["redirections"]["entryPoint"]["to"]
        )
        self.assertTrue(values["ports"]["websecure"]["http"]["tls"]["enabled"])
        self.assertFalse(values["api"]["dashboard"])
        self.assertFalse(values["ingressRoute"]["dashboard"]["enabled"])
        self.assertFalse(values["ports"]["traefik"]["expose"]["default"])

    def test_multus_keeps_cni_configuration_across_node_restarts(self):
        manifest = yaml.safe_load(TEMPLATES.get_template("rke2-multus-config.yaml.j2").render())
        values = yaml.safe_load(manifest["spec"]["valuesContent"])
        self.assertEqual(("HelmChartConfig", "rke2-multus"), (manifest["kind"], manifest["metadata"]["name"]))
        self.assertIs(False, values["config"]["cni_conf"]["cleanupConfigOnExit"])

    def test_application_secret_transport_and_existing_credential_guards(self):
        helper = yaml.safe_load((ROOT / "tasks/create-application-secret.yml").read_text())[0]
        tasks = helper["block"]
        passwords = {"postgres-password": 'Aa1!"quoted"\\value', "user-password": "line1\nline2"}
        context = {
            "application_secret_values": passwords,
            "application_secret_name": "postgres-auth",
            "application_secret_namespace": "postgres",
        }
        context["application_secret_data"] = Templar(variables=context).template(
            trust_as_template(helper["vars"]["application_secret_data"])
        )
        create = next(task for task in tasks if task["name"].startswith("Create the application"))
        payload = json.loads(
            Templar(variables=context).template(
                trust_as_template(create["ansible.builtin.command"]["stdin"])
            )
        )
        self.assertEqual(
            passwords,
            {key: base64.b64decode(value).decode() for key, value in payload["data"].items()},
        )
        guard = next(task for task in tasks if task["name"].startswith("Refuse changing"))
        context["secret"] = payload

        def accepted():
            return all(
                Templar(variables=context).evaluate_expression(trust_as_template(condition))
                for condition in guard["ansible.builtin.assert"]["that"]
            )

        self.assertTrue(accepted())
        for field in ("data", "ownership", "type"):
            with self.subTest(field=field):
                context["secret"] = deepcopy(payload)
                if field == "data":
                    context["secret"]["data"]["user-password"] = base64.b64encode(b"changed").decode()
                elif field == "ownership":
                    context["secret"]["metadata"]["labels"].clear()
                else:
                    context["secret"]["type"] = "kubernetes.io/tls"
                self.assertFalse(accepted())

    def test_missing_application_secret_is_rejected_when_persistent_data_exists(self):
        tasks = yaml.safe_load((ROOT / "tasks/create-application-secret.yml").read_text())[0]["block"]
        guard = next(task for task in tasks if task["name"].startswith("Refuse generating"))
        expression = trust_as_template(guard["ansible.builtin.assert"]["that"][0])
        for secret_exists, data_exists, expected in (
            (False, False, True),
            (False, True, False),
            (True, True, True),
        ):
            with self.subTest(secret_exists=secret_exists, data_exists=data_exists):
                result = Templar(
                    variables={
                        "application_existing_secret": {"stdout": "{}" if secret_exists else ""},
                        "application_persistent_data_exists": data_exists,
                    }
                ).evaluate_expression(expression)
                self.assertEqual(expected, result)

    def test_monitoring_discovers_domain_storage_and_certificate_health(self):
        controllers, longhorn, certificates, certificate_alerts = yaml.safe_load_all(
            TEMPLATES.get_template("monitoring-servicemonitors.yaml.j2").render(
                dib_namespace="directory",
                dib_primary_release="first",
                dib_secondary_release="second",
            )
        )
        self.assertEqual(["directory"], controllers["spec"]["namespaceSelector"]["matchNames"])
        self.assertEqual(
            ["first", "second"],
            controllers["spec"]["selector"]["matchExpressions"][0]["values"],
        )
        self.assertEqual(
            {"bind-metrics", "kea-metrics"},
            {endpoint["port"] for endpoint in controllers["spec"]["endpoints"]},
        )
        self.assertEqual(["longhorn-system"], longhorn["spec"]["namespaceSelector"]["matchNames"])
        self.assertEqual({"app": "longhorn-manager"}, longhorn["spec"]["selector"]["matchLabels"])
        self.assertEqual(["cert-manager"], certificates["spec"]["namespaceSelector"]["matchNames"])
        self.assertEqual(
            {
                "app.kubernetes.io/component": "controller",
                "app.kubernetes.io/instance": "cert-manager",
                "app.kubernetes.io/name": "cert-manager",
            },
            certificates["spec"]["selector"]["matchLabels"],
        )
        self.assertEqual(["http-metrics"], [entry["port"] for entry in certificates["spec"]["endpoints"]])
        self.assertTrue(certificates["spec"]["endpoints"][0]["honorLabels"])
        for resource in (controllers, longhorn, certificates, certificate_alerts):
            self.assertEqual("monitoring", resource["metadata"]["labels"]["release"])
        rules = certificate_alerts["spec"]["groups"][0]["rules"]
        self.assertEqual(
            {"UbuntuLabCertificateNotReady", "UbuntuLabCertificateExpiring"},
            {rule["alert"] for rule in rules},
        )
        self.assertTrue(any("certmanager_certificate_ready_status" in rule["expr"] for rule in rules))
        self.assertTrue(
            any("certmanager_certificate_expiration_timestamp_seconds" in rule["expr"] for rule in rules)
        )

    def test_monitoring_refuses_preexisting_operator_crds_without_its_release(self):
        play = yaml.safe_load((ROOT / "playbooks/50-install-monitoring.yml").read_text())[0]
        guard = next(
            task for task in play["tasks"]
            if task["name"] == "Refuse reusing monitoring CRDs without the existing release"
        )
        condition = trust_as_template(guard["ansible.builtin.assert"]["that"][0])
        for crds, release, expected in (
            ([], [], True),
            (["customresourcedefinition.apiextensions.k8s.io/other.example.com"], [], True),
            (
                ["customresourcedefinition.apiextensions.k8s.io/servicemonitors.monitoring.coreos.com"],
                [],
                False,
            ),
            (
                ["customresourcedefinition.apiextensions.k8s.io/servicemonitors.monitoring.coreos.com"],
                [{"name": "monitoring"}],
                True,
            ),
        ):
            with self.subTest(crds=crds, release=release):
                result = Templar(
                    variables={
                        "monitoring_existing_crds": {"stdout_lines": crds},
                        "monitoring_existing_release": {"stdout": json.dumps(release)},
                    }
                ).evaluate_expression(condition)
                self.assertEqual(expected, result)

    def test_longhorn_monitoring_policy_limits_source_and_destination(self):
        policy = yaml.safe_load(
            TEMPLATES.get_template("monitoring-longhorn-network-policy.yaml.j2").render()
        )
        self.assertEqual("longhorn-system", policy["metadata"]["namespace"])
        self.assertEqual({"app": "longhorn-manager"}, policy["spec"]["podSelector"]["matchLabels"])
        self.assertEqual(["Ingress"], policy["spec"]["policyTypes"])
        rule = policy["spec"]["ingress"][0]
        self.assertEqual([{"protocol": "TCP", "port": 9500}], rule["ports"])
        self.assertEqual(1, len(rule["from"]))
        source = rule["from"][0]
        self.assertEqual(
            {"kubernetes.io/metadata.name": "monitoring"},
            source["namespaceSelector"]["matchLabels"],
        )
        self.assertEqual(
            {
                "app.kubernetes.io/name": "prometheus",
                "operator.prometheus.io/name": "monitoring-kube-prometheus-prometheus",
            },
            source["podSelector"]["matchLabels"],
        )

    def test_application_installs_refuse_retained_claims_without_their_release(self):
        for application in ("monitoring", "valkey", "gitea"):
            stage = "30" if application == "valkey" else "50"
            play = yaml.safe_load((ROOT / f"playbooks/{stage}-install-{application}.yml").read_text())[0]
            guard = next(
                task for task in play["tasks"]
                if task["name"] == "Refuse installing over retained claims without their release"
            )
            condition = trust_as_template(guard["ansible.builtin.assert"]["that"][0])
            for claims, release, expected in (
                ("", [], True),
                (f"persistentvolumeclaim/{application}", [], False),
                (f"persistentvolumeclaim/{application}", [{"name": application}], True),
            ):
                with self.subTest(application=application, claims=claims, release=release):
                    result = Templar(
                        variables={
                            f"{application}_existing_claims": {"stdout": claims},
                            f"{application}_existing_release": {"stdout": json.dumps(release)},
                        }
                    ).evaluate_expression(condition)
                    self.assertEqual(expected, result)

    def test_gitea_values_keep_verified_tls_and_a_local_recovery_administrator(self):
        play = yaml.safe_load((ROOT / "playbooks/50-install-gitea.yml").read_text())[0]
        values = Templar(
            variables={
                **PINS,
                "lab_dns_suffix": "example.home.arpa",
                "lab_subnet": "192.0.2.0/24",
                "dib_primary_ip": "192.0.2.8",
                "dib_primary_release": "first",
                "gitea_domain_dn": "DC=example,DC=home,DC=arpa",
                "gitea_image_digest": "sha256:test",
                "gitea_image": "example/image:test",
            }
        ).template(trust_tree(play["vars"]["chart_values"]))
        config = values["gitea"]["config"]
        ldap = values["gitea"]["ldap"][0]
        self.assertEqual("LDAPS", ldap["securityProtocol"])
        self.assertNotIn("skipTlsVerify", ldap)
        self.assertEqual("first-0.example.home.arpa", ldap["host"])
        self.assertEqual(
            [{"ip": "192.0.2.8", "hostnames": [ldap["host"]]}],
            values["global"]["hostAliases"],
        )
        self.assertIn("CN=Domain Admins,CN=Users,DC=example,DC=home,DC=arpa", ldap["adminFilter"])
        self.assertEqual("gitea-admin-auth", values["gitea"]["admin"]["existingSecret"])
        self.assertEqual("initialOnlyNoReset", values["gitea"]["admin"]["passwordMode"])
        self.assertEqual("verify-full", config["database"]["SSL_MODE"])
        self.assertEqual("LoadBalancer", values["service"]["ssh"]["type"])
        self.assertEqual(["192.0.2.0/24"], values["service"]["ssh"]["loadBalancerSourceRanges"])
        self.assertEqual("git-ssh.example.home.arpa", config["server"]["SSH_DOMAIN"])
        self.assertEqual("gitea-tls", values["ingress"]["tls"][0]["secretName"])
        self.assertEqual(["git.example.home.arpa"], values["ingress"]["tls"][0]["hosts"])
        environment = {entry["name"]: entry["value"] for entry in values["deployment"]["env"]}
        self.assertEqual("/ca-bundle/combined.pem", environment["SSL_CERT_FILE"])
        self.assertEqual("/ca-bundle/combined.pem", environment["PGSSLROOTCERT"])
        bundle_command = values["preExtraInitContainers"][0]["command"][-1]
        self.assertIn("/etc/ssl/certs/ca-certificates.crt", bundle_command)
        self.assertIn("/workload-ca/ca.crt", bundle_command)
        self.assertIn("chmod 600 /data/gitea/conf/app.ini", values["postExtraInitContainers"][0]["command"][-1])

    def test_rancher_values_keep_private_ca_and_bootstrap_credentials_out_of_helm(self):
        play = yaml.safe_load((ROOT / "playbooks/50-install-rancher.yml").read_text())[0]
        values = Templar(
            variables={
                **PINS,
                "rancher_hostname": "rancher.example.home.arpa",
                "rancher_image_digest": "sha256:test",
            }
        ).template(trust_tree(play["vars"]["chart_values"]))
        certificate = yaml.safe_load(
            TEMPLATES.get_template("rancher-certificate.yaml.j2").render(
                lab_dns_suffix="example.home.arpa"
            )
        )
        self.assertTrue(values["privateCA"])
        self.assertEqual("strict", values["agentTLSMode"])
        self.assertEqual("secret", values["ingress"]["tls"]["source"])
        self.assertEqual(certificate["spec"]["secretName"], values["ingress"]["tls"]["secretName"])
        self.assertEqual([values["hostname"]], certificate["spec"]["dnsNames"])
        self.assertEqual("cattle-system", certificate["metadata"]["namespace"])
        self.assertNotIn("bootstrapPassword", values)
        self.assertEqual(
            {"name": "rancher-bootstrap-auth", "key": "password"},
            values["extraEnv"][0]["valueFrom"]["secretKeyRef"],
        )

    def test_rancher_rejects_implicit_upgrade_or_failed_release_recovery(self):
        play = yaml.safe_load((ROOT / "playbooks/50-install-rancher.yml").read_text())[0]
        guard = next(
            task for task in play["tasks"]
            if task["name"] == "Refuse implicit Rancher upgrades or failed-release recovery"
        )
        for status, existing, wanted, expected in (
            ("deployed", {"replicas": 3}, {"replicas": 3}, True),
            ("failed", {"replicas": 3}, {"replicas": 3}, False),
            ("deployed", {"replicas": 1}, {"replicas": 3}, False),
        ):
            context = {
                "rancher_existing_release": {"stdout": json.dumps([{"status": status}])},
                "rancher_existing_values": {"stdout": json.dumps(existing)},
                "chart_values": wanted,
            }
            with self.subTest(status=status, existing=existing):
                result = all(
                    Templar(variables=context).evaluate_expression(trust_as_template(condition))
                    for condition in guard["ansible.builtin.assert"]["that"]
                )
                self.assertEqual(expected, result)

    def test_rancher_recovery_admin_must_be_unique_and_not_linked_to_ad(self):
        play = yaml.safe_load((ROOT / "playbooks/50-install-rancher.yml").read_text())[0]
        guard = next(
            task for task in play["tasks"]
            if task["name"] == "Require the local recovery administrator to remain separate from AD"
        )
        for users, expected in (
            ([{"principalIds": ["local://admin"]}], True),
            ([{"principalIds": ["local://admin", "activedirectory_user://user"]}], False),
            ([], False),
            ([{"principalIds": []}, {"principalIds": []}], False),
        ):
            context = {"rancher_local_admin": {"stdout": json.dumps({"items": users})}}
            with self.subTest(users=users):
                result = all(
                    Templar(variables=context).evaluate_expression(trust_as_template(condition))
                    for condition in guard["ansible.builtin.assert"]["that"]
                )
                self.assertEqual(expected, result)

    def test_gitea_database_guard_rejects_partial_or_unowned_resources(self):
        script = (ROOT / "templates/gitea-postgresql.sh.j2").read_text()
        with tempfile.TemporaryDirectory() as directory:
            psql = Path(directory) / "psql"
            psql.write_text(
                """#!/bin/sh
case "$*" in
  *"FROM pg_roles WHERE rolname"*) echo "$ROLE_COUNT" ;;
  *"FROM pg_database WHERE datname"*) echo "$DATABASE_COUNT" ;;
  *"FROM pg_roles r"*) echo "$SAFE_ROLE" ;;
  *"FROM pg_database d"*) echo "$SAFE_DATABASE" ;;
  *) echo unexpected-psql-command >&2; exit 1 ;;
esac
"""
            )
            psql.chmod(0o755)
            for role, database, safe_role, safe_database, expected, output in (
                ("0", "0", "0", "0", 0, "absent"),
                ("1", "0", "0", "0", 1, ""),
                ("1", "1", "0", "1", 1, ""),
                ("1", "1", "1", "1", 0, "present"),
            ):
                with self.subTest(role=role, database=database, safe_role=safe_role):
                    environment = os.environ | {
                        "PATH": f"{directory}:{os.environ['PATH']}",
                        "POSTGRES_USER": "postgres",
                        "POSTGRES_PASSWORD": "unused",
                        "ROLE_COUNT": role,
                        "DATABASE_COUNT": database,
                        "SAFE_ROLE": safe_role,
                        "SAFE_DATABASE": safe_database,
                    }
                    result = subprocess.run(
                        ["bash", "-c", script, "--", "inspect"],
                        env=environment,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(expected, result.returncode, result.stderr)
                    self.assertEqual(output, result.stdout.strip())

    def test_application_directory_guard_rejects_unowned_or_privileged_identities(self):
        environment = TEMPLATES.overlay()
        environment.filters = dict(environment.filters, quote=shlex.quote)
        with tempfile.TemporaryDirectory() as directory:
            samba = Path(directory) / "samba-tool"
            samba.write_text(
                """#!/bin/sh
case "$1 $2" in
  "user list") printf '%s\\n' "$USERS" ;;
  "user show") printf '%s\\n' "$DETAILS" ;;
  *) exit 1 ;;
esac
"""
            )
            samba.chmod(0o755)
            for account, reserved in (("gitea-ldap", "gitea-recovery"), ("rancher-ldap", "")):
                description = f"Ubuntu-Lab {account} search identity"
                script = environment.get_template("application-directory.sh.j2").render(
                    application_directory_account=account,
                    application_directory_description=description,
                    application_directory_reserved_username=reserved,
                    application_domain_dn="DC=example,DC=home,DC=arpa",
                    lab_dns_suffix="example.home.arpa",
                    dib_primary_release="first",
                    dib_secondary_release="second",
                )
                details = (
                    f"dn: CN={account},CN=Users,DC=example,DC=home,DC=arpa\n"
                    f"description: {description}\n"
                    "primaryGroupID: 513\nuserAccountControl: 66048\n"
                )
                for users, identity, expected in (
                    ("unrelated", details, 0),
                    (account, details, 0),
                    (account, details + "memberOf: CN=Domain Admins\n", 1),
                    (account, details.replace(description, "unowned"), 1),
                ):
                    with self.subTest(account=account, users=users, expected=expected):
                        result = subprocess.run(
                            ["bash", "-c", script, "--", "inspect"],
                            env=os.environ | {
                                "PATH": f"{directory}:{os.environ['PATH']}",
                                "USERS": users,
                                "DETAILS": identity,
                            },
                            capture_output=True,
                            text=True,
                        )
                        self.assertEqual(expected, result.returncode, result.stderr)
                        if expected == 0:
                            self.assertEqual("present" if users == account else "absent", result.stdout.strip())
                if reserved:
                    result = subprocess.run(
                        ["bash", "-c", script, "--", "inspect"],
                        env=os.environ | {
                            "PATH": f"{directory}:{os.environ['PATH']}",
                            "USERS": f"{account}\n{reserved}",
                            "DETAILS": details,
                        },
                        capture_output=True,
                        text=True,
                    )
                    self.assertNotEqual(0, result.returncode)
                    self.assertIn("recovery username conflicts", result.stderr)

    def test_application_dns_guard_refuses_conflicts_partial_records_and_dns_errors(self):
        environment = TEMPLATES.overlay()
        environment.filters = dict(environment.filters, quote=shlex.quote)
        with tempfile.TemporaryDirectory() as directory:
            dig = Path(directory) / "dig"
            dig.write_text(
                """#!/usr/bin/env python3
import os
import sys

args = sys.argv[1:]
scenario = os.environ["DNS_SCENARIO"]
if "+comments" in args:
    status = "SERVFAIL" if scenario == "error" else "NOERROR"
    print(f";; ->>HEADER<<- opcode: QUERY, status: {status}, id: 1")
else:
    name, record_type = args[-2:]
    if scenario == "partial" and "@192.0.2.9" in args:
        sys.exit(0)
    if record_type == "A" and scenario == "conflict":
        print("192.0.2.77")
    elif record_type == "A" and scenario in ("owned", "partial"):
        print("192.0.2.50" if name.startswith("git.") else "192.0.2.51")
    elif record_type == "TXT" and scenario in ("owned", "partial"):
        print('"ubuntu-lab:gitea:http"' if name.startswith("git.") else '"ubuntu-lab:gitea:ssh"')
"""
            )
            dig.chmod(0o755)
            records = [
                {"name": "git.example.home.arpa", "address": "192.0.2.50", "marker": "ubuntu-lab:gitea:http"},
                {"name": "git-ssh.example.home.arpa", "address": "192.0.2.51", "marker": "ubuntu-lab:gitea:ssh"},
            ]
            for selected in (records, records[:1]):
                script = environment.get_template("application-dns.sh.j2").render(
                    lab_dns_suffix="example.home.arpa",
                    dib_primary_ip="192.0.2.8",
                    dib_secondary_ip="192.0.2.9",
                    dib_primary_release="first",
                    application_dns_records=selected,
                )
                for scenario, expected in (("owned", 0), ("conflict", 1), ("partial", 1), ("error", 1)):
                    with self.subTest(records=len(selected), scenario=scenario):
                        result = subprocess.run(
                            ["sh", "-c", script],
                            input="unused\n",
                            env=os.environ | {
                                "PATH": f"{directory}:{os.environ['PATH']}",
                                "DNS_SCENARIO": scenario,
                            },
                            capture_output=True,
                            text=True,
                        )
                        self.assertEqual(expected, result.returncode, result.stderr)
                        if scenario == "owned":
                            self.assertEqual("unchanged", result.stdout.strip())
                        elif scenario == "conflict":
                            self.assertIn("not the expected lab-owned record", result.stderr)
                        elif scenario == "partial":
                            self.assertIn("partial or not replicated", result.stderr)
                        else:
                            self.assertIn("DNS query", result.stderr)


if __name__ == "__main__":
    unittest.main()
