import json
import unittest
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
TEMPLATES.globals.update(PINS)


class ApplicationMetricsTests(unittest.TestCase):
    def test_database_ingress_is_scoped_to_its_consumers_and_egress_is_disabled(self):
        play = yaml.safe_load((ROOT / "playbooks/30-install-postgresql.yml").read_text())[0]
        network = play["vars"]["chart_values"]["networkPolicy"]
        self.assertTrue(network["enabled"])
        self.assertFalse(network["ingress"]["allowSameNamespace"])
        peers = network["ingress"]["extraFrom"]
        self.assertEqual(
            ["gitea", "dib", "postgres"],
            [peer["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] for peer in peers],
        )
        self.assertEqual("stork-server", peers[1]["podSelector"]["matchLabels"]["app.kubernetes.io/component"])
        self.assertTrue(network["egress"]["enabled"])
        for key in ("allowSameNamespacePostgreSQL", "allowDNS", "allowHTTPS"):
            self.assertFalse(network["egress"][key])

    def test_gitea_context_and_network_boundary_preserve_known_dependency_ports(self):
        variables = yaml.safe_load((ROOT / "playbooks/50-install-gitea.yml").read_text())[0]["vars"]
        context = variables["chart_values"]["containerSecurityContext"]
        self.assertTrue(context["readOnlyRootFilesystem"])
        self.assertFalse(context["allowPrivilegeEscalation"])
        self.assertEqual(["ALL"], context["capabilities"]["drop"])
        self.assertEqual("RuntimeDefault", variables["chart_values"]["podSecurityContext"]["seccompProfile"]["type"])
        for key in ("preExtraInitContainers", "postExtraInitContainers"):
            for container in variables["chart_values"][key]:
                self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])
                self.assertFalse(container["securityContext"]["allowPrivilegeEscalation"])
                self.assertEqual(["ALL"], container["securityContext"]["capabilities"]["drop"])
        ingress = variables["application_network_policy_ingress"]
        egress = variables["application_network_policy_egress"]
        self.assertEqual([3000, 2222, 3000], [rule["ports"][0]["port"] for rule in ingress])
        self.assertEqual([5432, 6379, 53, 636, 22], [rule["ports"][0]["port"] for rule in egress])
        self.assertEqual("{{ dib_primary_ip }}/32", egress[3]["to"][0]["ipBlock"]["cidr"])
        valkey = yaml.safe_load((ROOT / "playbooks/30-install-valkey.yml").read_text())[0]["vars"]
        self.assertEqual(["Egress"], valkey["application_network_policy_types"])
        self.assertEqual([], valkey["application_network_policy_egress"])

    def test_postgresql_exporter_uses_tls_secret_and_has_a_narrow_network_path(self):
        resources = list(
            yaml.safe_load_all(
                TEMPLATES.get_template("monitoring-application-metrics.yaml.j2").render()
            )
        )
        exporter = next(item for item in resources if item["kind"] == "Deployment")
        network = next(item for item in resources if item["kind"] == "NetworkPolicy")
        container = exporter["spec"]["template"]["spec"]["containers"][0]
        environment = {item["name"]: item for item in container["env"]}

        self.assertEqual(
            "quay.io/prometheuscommunity/postgres-exporter:v0.18.0@sha256:3a9be51b73ac4f007cec8a36d824253c0607d065196072b61d8808714d7e8044",
            container["image"],
        )
        self.assertIn("sslmode=verify-full", environment["DATA_SOURCE_URI"]["value"])
        self.assertIn("sslrootcert=/tls/ca.crt", environment["DATA_SOURCE_URI"]["value"])
        self.assertEqual("postgres-metrics-auth", environment["DATA_SOURCE_PASS"]["valueFrom"]["secretKeyRef"]["name"])
        self.assertEqual("postgres-metrics-auth", environment["DATA_SOURCE_USER"]["valueFrom"]["secretKeyRef"]["name"])
        self.assertEqual(0o444, exporter["spec"]["template"]["spec"]["volumes"][0]["secret"]["defaultMode"])
        self.assertEqual(
            [{"protocol": "TCP", "port": 9187}],
            network["spec"]["ingress"][0]["ports"],
        )
        self.assertEqual(2, len(network["spec"]["egress"]))
        self.assertEqual("postgres", network["spec"]["egress"][0]["to"][0]["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"])
        self.assertEqual("kube-system", network["spec"]["egress"][1]["to"][0]["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"])

    def test_valkey_metrics_acl_is_separate_from_health_and_application_users(self):
        play = yaml.safe_load((ROOT / "playbooks/30-install-valkey.yml").read_text())[0]
        values = play["vars"]["chart_values"]
        permissions = values["auth"]["aclUsers"]["metrics"]["permissions"]
        exporter = values["extraContainers"][0]
        prometheus_ingress = values["networkPolicy"]["ingress"][1]

        self.assertEqual("valkey-users", values["auth"]["usersExistingSecret"])
        self.assertEqual("valkey-auth", values["extraValkeySecrets"][0]["name"])
        mode = values["extraValkeySecrets"][0]["defaultMode"]
        self.assertIs(type(mode), int)
        self.assertEqual(0o440, mode)
        self.assertEqual("-@all +ping", values["auth"]["aclUsers"]["default"]["permissions"])
        self.assertIn("+info", permissions)
        self.assertNotIn("+@all", permissions)
        self.assertNotIn("+set", permissions.lower())
        self.assertEqual(
            "ghcr.io/oliver006/redis_exporter:v1.79.0@sha256:67e175f144212fe5796b3134dae1f3db33782b57dc53f7c6f5d938f8f70d9754",
            Templar(variables=PINS).template(trust_as_template(exporter["image"])),
        )
        self.assertTrue(any("rediss://localhost:6379" in arg for arg in exporter["args"]))
        self.assertEqual("metrics", exporter["env"][0]["value"])
        self.assertEqual("valkey-users", exporter["env"][1]["valueFrom"]["secretKeyRef"]["name"])
        self.assertEqual("monitoring", prometheus_ingress["from"][0]["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"])
        self.assertEqual(9121, prometheus_ingress["ports"][0]["port"])

    def test_postgresql_exporter_service_ownership_is_checked_before_apply(self):
        play = yaml.safe_load((ROOT / "playbooks/50-install-monitoring.yml").read_text())[0]
        tasks = play["tasks"]
        names = [task["name"] for task in tasks]
        service_check_name = "Check ownership of the PostgreSQL exporter Service"
        service_refusal_name = "Refuse replacing an unrelated PostgreSQL exporter Service"
        apply_name = "Apply the protected application exporters, network path and ServiceMonitors"
        service_check = next(task for task in tasks if task["name"] == service_check_name)
        service_refusal = next(task for task in tasks if task["name"] == service_refusal_name)

        self.assertIn("service/ubuntu-lab-postgresql-exporter", service_check["ansible.builtin.command"]["argv"])
        self.assertIn(
            "monitoring_existing_postgres_service.stdout",
            yaml.safe_dump(service_refusal),
        )
        self.assertIn(
            "app.kubernetes.io/managed-by",
            yaml.safe_dump(service_refusal),
        )
        self.assertLess(names.index(service_check_name), names.index(apply_name))
        self.assertLess(names.index(service_refusal_name), names.index(apply_name))

    def test_gitea_metrics_token_is_injected_from_a_secret_not_helm_values(self):
        play = yaml.safe_load((ROOT / "playbooks/50-install-gitea.yml").read_text())[0]
        values = play["vars"]["chart_values"]
        metrics = values["gitea"]["metrics"]
        token_env = next(
            item
            for item in values["gitea"]["additionalConfigFromEnvs"]
            if item["name"] == "GITEA__METRICS__TOKEN"
        )

        self.assertIs(True, metrics["enabled"])
        self.assertIs(False, metrics["serviceMonitor"]["enabled"])
        self.assertNotIn("token", metrics)
        self.assertEqual(
            {"name": "gitea-metrics-auth", "key": "token"},
            token_env["valueFrom"]["secretKeyRef"],
        )

    def test_postgresql_metrics_role_is_read_only_and_validates_existing_identity(self):
        script = (ROOT / "templates/postgresql-metrics-user.sh.j2").read_text()

        self.assertIn("GRANT pg_monitor TO ubuntu_lab_metrics", script)
        self.assertIn("NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS", script)
        self.assertIn("shobj_description(r.oid, 'pg_authid') = 'ubuntu-lab:postgres-metrics'", script)
        self.assertIn('"$mode" == inspect', script)
        self.assertNotIn("ALTER ROLE", script)
        self.assertNotIn("GRANT ALL", script)

    def test_owned_service_monitors_use_release_selector_and_gitea_bearer_auth(self):
        resources = list(
            yaml.safe_load_all(
                TEMPLATES.get_template("monitoring-application-metrics.yaml.j2").render()
            )
        )
        monitors = {item["metadata"]["name"]: item for item in resources if item["kind"] == "ServiceMonitor"}

        self.assertEqual(
            {"ubuntu-lab-postgresql", "ubuntu-lab-valkey", "ubuntu-lab-gitea"},
            set(monitors),
        )
        for monitor in monitors.values():
            self.assertEqual("ubuntu-lab", monitor["metadata"]["labels"]["app.kubernetes.io/managed-by"])
            self.assertEqual("monitoring", monitor["metadata"]["labels"]["release"])
        self.assertEqual(["postgres"], monitors["ubuntu-lab-postgresql"]["spec"]["namespaceSelector"]["matchNames"])
        self.assertEqual(["valkey"], monitors["ubuntu-lab-valkey"]["spec"]["namespaceSelector"]["matchNames"])
        gitea_endpoint = monitors["ubuntu-lab-gitea"]["spec"]["endpoints"][0]
        self.assertEqual("Bearer", gitea_endpoint["authorization"]["type"])
        self.assertEqual(
            {"name": "gitea-metrics-token", "key": "token"},
            gitea_endpoint["authorization"]["credentials"],
        )


class GrafanaDashboardTests(unittest.TestCase):
    def setUp(self):
        self.resources = list(
            yaml.safe_load_all(
                TEMPLATES.get_template("monitoring-dashboards.yaml.j2").render()
            )
        )
        self.dashboards = {
            resource["metadata"]["name"]: json.loads(next(iter(resource["data"].values())))
            for resource in self.resources
        }

    def test_seven_owned_dashboards_have_unique_uids_and_real_prometheus_datasource(self):
        expected = {
            "ubuntu-lab-dashboard-overview",
            "ubuntu-lab-dashboard-longhorn",
            "ubuntu-lab-dashboard-postgresql",
            "ubuntu-lab-dashboard-valkey",
            "ubuntu-lab-dashboard-gitea",
            "ubuntu-lab-dashboard-bind",
            "ubuntu-lab-dashboard-kea",
        }
        self.assertEqual(expected, set(self.dashboards))
        uids = [dashboard["uid"] for dashboard in self.dashboards.values()]
        self.assertEqual(len(uids), len(set(uids)))
        for resource, dashboard in zip(self.resources, self.dashboards.values()):
            self.assertEqual("ubuntu-lab", resource["metadata"]["labels"]["app.kubernetes.io/managed-by"])
            self.assertEqual("1", resource["metadata"]["labels"]["grafana_dashboard"])
            for panel in dashboard["panels"]:
                if "targets" in panel:
                    self.assertEqual(
                        {"type": "prometheus", "uid": "prometheus"},
                        panel["datasource"],
                    )

    def test_dashboards_use_application_metrics_and_preserve_no_data_distinction(self):
        expressions = [
            target["expr"]
            for dashboard in self.dashboards.values()
            for panel in dashboard["panels"]
            for target in panel.get("targets", [])
        ]
        joined = "\n".join(expressions)
        for metric in (
            "longhorn_volume_robustness",
            "pg_up",
            "pg_stat_activity_count",
            "redis_up",
            "redis_memory_used_bytes",
            "gitea_repositories",
            "bind_up",
            "bind_resolver_cache_hit_ratio",
            "kea_dhcp4_packets_received_total",
        ):
            self.assertIn(metric, joined)
        self.assertNotIn("or vector(0)", joined)
        overview_text = self.dashboards["ubuntu-lab-dashboard-overview"]["panels"][0]["options"]["content"]
        self.assertIn("No data", overview_text)
        self.assertIn("not AD replication", overview_text)

    def test_overview_links_to_the_six_service_dashboards(self):
        overview = self.dashboards["ubuntu-lab-dashboard-overview"]
        self.assertEqual(
            ["ubuntu-lab-service"],
            overview["links"][0]["tags"],
        )
        self.assertEqual(6, sum("ubuntu-lab-service" in dashboard["tags"] for name, dashboard in self.dashboards.items() if name != "ubuntu-lab-dashboard-overview"))


if __name__ == "__main__":
    unittest.main()
