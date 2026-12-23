import json
import subprocess
from typing import Any

from .support import ROOT, MonitoringTestCase


class MonitoringPlatformTests(MonitoringTestCase):
    def test_failed_outage_alarm_signals_raise_an_alert(self):
        # The outage alarm reports its own faults by failing Alertmanager's webhook.
        expressions = [
            rule["expr"]
            for item in self.resources
            if item["kind"] == "PrometheusRule"
            for group in item["spec"]["groups"]
            for rule in group["rules"]
            if rule.get("alert") == "AlertmanagerFailedToSendAlerts"
        ]
        self.assertEqual(len(expressions), 1)
        self.assertIn("alertmanager_notifications_failed_total", expressions[0])
        # Every integration counts, so the webhook does too.
        self.assertNotIn("integration", expressions[0])

    def test_control_plane_scraping_uses_rotating_service_account_tokens(self):
        prometheus = next(
            item for item in self.resources if item["kind"] == "Prometheus"
        )
        self.assertTrue(prometheus["spec"].get("automountServiceAccountToken", True))
        classes = {item["name"]: item for item in prometheus["spec"]["scrapeClasses"]}
        monitors = {
            item["metadata"]["name"]: item
            for item in self.resources
            if item["kind"] == "ServiceMonitor" and item["spec"].get("scrapeClass")
        }
        self.assertEqual(
            set(monitors),
            {
                f"kube-prometheus-stack-{name}"
                for name in (
                    "apiserver",
                    "coredns",
                    "kube-etcd",
                    "kubelet",
                )
            },
        )
        self.assertFalse(
            any(
                item["kind"] == "ServiceMonitor"
                and item["metadata"]["name"]
                in {
                    "kube-prometheus-stack-kube-controller-manager",
                    "kube-prometheus-stack-kube-scheduler",
                }
                for item in self.resources
            )
        )
        for name, monitor in monitors.items():
            with self.subTest(monitor=name):
                self.assertEqual(
                    classes[monitor["spec"]["scrapeClass"]]["authorization"],
                    {
                        "type": "Bearer",
                        "credentialsFile": "/var/run/secrets/kubernetes.io/serviceaccount/token",
                    },
                )
                for endpoint in monitor["spec"]["endpoints"]:
                    self.assertNotIn("bearerTokenSecret", endpoint)
                    self.assertNotIn("credentials", endpoint.get("authorization", {}))
        self.assertFalse(
            any(
                item["kind"] == "Secret"
                and item.get("type") == "kubernetes.io/service-account-token"
                for item in self.resources
            )
        )

    def test_operator_serves_a_certificate_the_repository_issues(self):
        def named(kind: str, name: str) -> dict[str, Any]:
            return next(
                item
                for item in self.resources
                if item["kind"] == kind and item["metadata"]["name"] == name
            )

        certificate = named("Certificate", "prometheus-operator")["spec"]
        self.assertEqual(certificate["issuerRef"]["name"], "homelab-internal-ca")
        volumes = named("Deployment", "kube-prometheus-stack-operator")["spec"][
            "template"
        ]["spec"]["volumes"]
        self.assertIn(
            certificate["secretName"],
            [volume.get("secret", {}).get("secretName") for volume in volumes],
        )
        tls = named("ServiceMonitor", "kube-prometheus-stack-operator")["spec"][
            "endpoints"
        ][0]["tlsConfig"]
        self.assertIn(tls["serverName"], certificate["dnsNames"])
        self.assertEqual(
            (tls["ca"]["secret"]["name"], tls["ca"]["secret"]["key"]),
            (certificate["secretName"], "ca.crt"),
        )

    def test_kube_state_metrics_cannot_read_secrets(self):
        name = "kube-prometheus-stack-kube-state-metrics"
        deployment = next(
            item
            for item in self.resources
            if item["kind"] == "Deployment" and item["metadata"]["name"] == name
        )
        pod = deployment["spec"]["template"]["spec"]
        bound = {
            (item["roleRef"]["kind"], item["roleRef"]["name"])
            for item in self.resources
            if item["kind"] in ("ClusterRoleBinding", "RoleBinding")
            and any(
                subject["kind"] == "ServiceAccount"
                and subject["name"] == pod["serviceAccountName"]
                for subject in item["subjects"]
            )
        }
        self.assertTrue(bound)
        roles = [
            item
            for item in self.resources
            if (item["kind"], item["metadata"]["name"]) in bound
        ]
        self.assertEqual(len(roles), len(bound))
        for role in roles:
            for rule in role["rules"]:
                self.assertFalse({"secrets", "*"} & set(rule["resources"]))
        # A collector without its permission would log errors on every retry.
        collectors = next(
            argument.removeprefix("--resources=").split(",")
            for argument in pod["containers"][0]["args"]
            if argument.startswith("--resources=")
        )
        self.assertIn("pods", collectors)
        self.assertNotIn("secrets", collectors)

    def test_stateful_monitoring_uses_distinct_retained_nvme_claim_templates(self):
        for kind, name, size in (
            ("Prometheus", "prometheus-data-nvme", "50Gi"),
            ("Alertmanager", "alertmanager-data-nvme", "5Gi"),
        ):
            with self.subTest(kind=kind):
                resource = next(item for item in self.resources if item["kind"] == kind)
                spec = resource["spec"]
                self.assertFalse(spec.get("paused", False))
                self.assertEqual(
                    spec["persistentVolumeClaimRetentionPolicy"],
                    {
                        "whenDeleted": "Retain",
                        "whenScaled": "Retain",
                    },
                )
                claim = spec["storage"]["volumeClaimTemplate"]
                self.assertEqual(claim["metadata"]["name"], name)
                self.assertEqual(
                    claim["metadata"]["annotations"]["argocd.argoproj.io/sync-options"],
                    "Prune=false,Delete=false",
                )
                self.assertEqual(claim["spec"]["storageClassName"], "local-path-nvme")
                self.assertEqual(
                    claim["spec"]["resources"]["requests"]["storage"], size
                )
                self.assertEqual(spec["securityContext"]["runAsUser"], 1000)
                self.assertEqual(spec["securityContext"]["runAsGroup"], 2000)

    def test_replacement_alerts_are_rendered_instead_of_inapplicable_chart_rules(self):
        names = {
            rule["alert"]
            for resource in self.resources
            if resource["kind"] == "PrometheusRule"
            for group in resource["spec"]["groups"]
            for rule in (group.get("rules") or [])
            if "alert" in rule
        }
        self.assertFalse(
            names
            & {
                "KubeSchedulerDown",
                "KubeControllerManagerDown",
                "KubeCPUOvercommit",
                "KubeMemoryOvercommit",
                "CiliumPolicyDrops",
            }
        )
        self.assertTrue(
            {
                "TalosSchedulerUnavailable",
                "TalosControllerManagerUnavailable",
                "NodeMemoryRequestsHigh",
                "NodeCpuRequestsHigh",
                "CiliumUnexpectedDrops",
            }
            <= names
        )

    def test_cilium_monitors_match_the_pinned_chart_pods_and_ports(self):
        result = subprocess.run(
            [
                "yq",
                "-o=json",
                "-I=0",
                'select(.kind == "DaemonSet" or .kind == "Deployment")',
                str(ROOT / ".cache/rendered/helm-cilium.yaml"),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        workloads = [
            json.loads(line) for line in result.stdout.splitlines() if line.strip()
        ]
        for name in ("cilium-agent", "cilium-operator"):
            monitor = next(
                item
                for item in self.resources
                if item["kind"] == "PodMonitor" and item["metadata"]["name"] == name
            )
            selector = monitor["spec"]["selector"]["matchLabels"]
            matches = [
                workload["spec"]["template"]
                for workload in workloads
                if all(
                    workload["spec"]["template"]["metadata"]["labels"].get(key) == value
                    for key, value in selector.items()
                )
            ]
            self.assertEqual(len(matches), 1)
            labels = matches[0]["metadata"]["labels"]
            self.assertEqual(labels[monitor["spec"]["jobLabel"]], name)
            ports = {
                port["name"]
                for container in matches[0]["spec"]["containers"]
                for port in container.get("ports", [])
            }
            for endpoint in monitor["spec"]["podMetricsEndpoints"]:
                self.assertIn(endpoint["port"], ports)
