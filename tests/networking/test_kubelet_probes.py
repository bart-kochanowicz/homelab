import re
import unittest
from typing import Any, NamedTuple

from .support import ROOT, load, selects

PROBE_PREFIX = "kubelet-probes-"
# Plain-HTTP ports that also serve an API without authentication. Node-local
# traffic, which includes Home Assistant on the worker, may only GET probe paths.
API_PORTS = {
    ("monitoring", "alertmanager", 9093),
    ("monitoring", "prometheus", 9090),
    ("monitoring", "loki", 3100),
    ("monitoring", "kube-state-metrics", 8080),
    ("crafty-controller", "alloy", 12345),
    ("sealed-secrets", "sealed-secrets-web", 8080),
    ("cloudflared", "cloudflared", 2000),
}
REGEX_SYNTAX = set(".*+?[](){}|^$\\")
# Node-local clients other than the kubelet: Home Assistant publishes to the
# broker, and each Talos node ships its logs to Alloy through a NodePort.
NODE_CLIENTS = {
    ("mosquitto", "mosquitto", 1883),
    ("crafty-controller", "alloy", 1515),
    ("crafty-controller", "alloy", 1516),
}


class Probe(NamedTuple):
    port: int
    kind: str
    scheme: str
    path: str


class Pod(NamedTuple):
    namespace: str
    name: str
    labels: dict[str, str]
    probes: list[Probe]


def operator_pods() -> list[Pod]:
    """Pods whose specs the Prometheus Operator and Envoy Gateway generate at runtime.

    The probes match the live pod specs of the pinned operator versions.
    """
    proxies = [
        Pod(
            namespace,
            "envoy-proxy",
            {
                "app.kubernetes.io/name": "envoy",
                "app.kubernetes.io/component": "proxy",
                "app.kubernetes.io/managed-by": "envoy-gateway",
                "gateway.envoyproxy.io/owning-gateway-name": namespace,
                "gateway.envoyproxy.io/owning-gateway-namespace": namespace,
            },
            [
                Probe(19003, "httpGet", "HTTP", "/ready"),
                Probe(19002, "httpGet", "HTTP", "/healthz"),
            ],
        )
        for namespace in ("private-home", "private-admin")
    ]
    return [
        Pod(
            "monitoring",
            "alertmanager",
            {
                "app.kubernetes.io/name": "alertmanager",
                "alertmanager": "kube-prometheus-stack-alertmanager",
            },
            [
                Probe(9093, "httpGet", "HTTP", "/-/healthy"),
                Probe(9093, "httpGet", "HTTP", "/-/ready"),
            ],
        ),
        Pod(
            "monitoring",
            "prometheus",
            {
                "app.kubernetes.io/name": "prometheus",
                "operator.prometheus.io/name": "kube-prometheus-stack-prometheus",
            },
            [
                Probe(9090, "httpGet", "HTTP", "/-/ready"),
                Probe(9090, "httpGet", "HTTP", "/-/healthy"),
            ],
        ),
        *proxies,
    ]


def template_probes(template: dict[str, Any]) -> list[Probe]:
    probes: list[Probe] = []
    containers: list[dict[str, Any]] = template["spec"].get("containers", [])
    for container in containers:
        declared: list[dict[str, Any]] = container.get("ports") or []
        ports: dict[str, Any] = {
            port.get("name", ""): port["containerPort"] for port in declared
        }
        for key in ("startupProbe", "livenessProbe", "readinessProbe"):
            probe: dict[str, Any] = container.get(key) or {}
            for kind in ("httpGet", "tcpSocket", "grpc"):
                if kind in probe:
                    action: dict[str, Any] = probe[kind]
                    port = ports.get(action["port"], action["port"])
                    probes.append(
                        Probe(
                            int(port),
                            kind,
                            action.get("scheme", "HTTP" if kind == "httpGet" else ""),
                            action.get("path", ""),
                        )
                    )
    return probes


class KubeletProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rendered = ROOT / ".cache/rendered"
        for name in ("helm-envoy-gateway.yaml", "helm-metallb.yaml"):
            if not (rendered / name).is_file():
                raise RuntimeError(
                    "Run make validate-kustomize validate-helm before these tests"
                )
        files = sorted(rendered.glob("*.yaml"))
        resources: list[dict[str, Any]] = []
        for path in files:
            for item in load(path):
                item["_source"] = path.name
                resources.append(item)
        for item in load(ROOT / ".cache/argocd.yaml"):
            item["metadata"].setdefault("namespace", "argocd")
            item["_source"] = "argocd.yaml"
            resources.append(item)
        cls.policies = [
            item
            for item in resources
            if item["kind"] in {"NetworkPolicy", "CiliumNetworkPolicy"}
        ]
        cls.probe_policies = [
            item
            for item in cls.policies
            if item["kind"] == "CiliumNetworkPolicy"
            and item["metadata"]["name"].startswith(PROBE_PREFIX)
        ]
        cls.pods = operator_pods()
        for item in resources:
            spec = item.get("spec", {})
            if item["kind"] in {"Deployment", "StatefulSet", "DaemonSet", "Job"}:
                template = spec["template"]
            elif item["kind"] == "CronJob":
                template = spec["jobTemplate"]["spec"]["template"]
            else:
                continue
            if template["spec"].get("hostNetwork"):
                continue
            cls.pods.append(
                Pod(
                    item["metadata"]["namespace"],
                    item["metadata"]["name"],
                    template["metadata"].get("labels", {}),
                    template_probes(template),
                )
            )

    def isolating(self, pod: Pod, include_probes: bool) -> list[dict[str, Any]]:
        """Policies that enforce ingress on the pod."""
        found: list[dict[str, Any]] = []
        for policy in self.policies:
            if policy["metadata"].get("namespace") != pod.namespace:
                continue
            if not include_probes and policy in self.probe_policies:
                continue
            spec = policy["spec"]
            if policy["kind"] == "NetworkPolicy":
                if "Ingress" in spec["policyTypes"] and selects(
                    spec["podSelector"], pod.labels
                ):
                    found.append(policy)
            elif ("ingress" in spec or "ingressDeny" in spec) and selects(
                spec["endpointSelector"], pod.labels
            ):
                found.append(policy)
        return found

    @staticmethod
    def host_rules(policy: dict[str, Any], port: int) -> list[dict[str, Any]]:
        """toPorts entries that admit the host entity on the port."""
        found: list[dict[str, Any]] = []
        rules: list[dict[str, Any]] = policy["spec"].get("ingress", [])
        for rule in rules:
            if "host" not in rule.get("fromEntities", []):
                continue
            entries: list[dict[str, Any]] = rule.get("toPorts", [])
            for to_ports in entries:
                if {"port": str(port), "protocol": "TCP"} in to_ports["ports"]:
                    found.append(to_ports)
        return found

    def test_every_probe_of_an_isolated_pod_is_admitted_from_the_host(self):
        checked = 0
        for pod in self.pods:
            policies = self.isolating(pod, include_probes=True)
            if not policies:
                continue
            for probe in pod.probes:
                with self.subTest(pod=f"{pod.namespace}/{pod.name}", probe=probe):
                    entries = [
                        entry
                        for policy in policies
                        for entry in self.host_rules(policy, probe.port)
                    ]
                    self.assertTrue(entries, "no host allowance on the probe port")
                    self.assertTrue(
                        any(self.admits(entry, probe) for entry in entries),
                        "the HTTP rules reject the probe",
                    )
                    checked += 1
        self.assertGreater(checked, 30)

    @staticmethod
    def admits(entry: dict[str, Any], probe: Probe) -> bool:
        http = entry.get("rules", {}).get("http")
        if not http:
            return True
        return probe.kind == "httpGet" and any(
            rule.get("method") == "GET" and re.fullmatch(rule["path"], probe.path)
            for rule in http
        )

    def test_api_ports_admit_the_host_only_for_get_on_probe_paths(self):
        for namespace, name, port in API_PORTS:
            pod = next(
                pod
                for pod in self.pods
                if pod.namespace == namespace
                and (pod.name == name or pod.name.endswith(f"-{name}"))
            )
            paths = {probe.path for probe in pod.probes if probe.port == port}
            self.assertTrue(paths, f"{namespace}/{name} has no probe on {port}")
            for policy in self.isolating(pod, include_probes=True):
                for entry in self.host_rules(policy, port):
                    with self.subTest(pod=name, policy=policy["metadata"]["name"]):
                        http = entry.get("rules", {}).get("http", [])
                        self.assertTrue(http, "an L4 host allowance admits the API")
                        for rule in http:
                            self.assertEqual(set(rule), {"method", "path"})
                            self.assertEqual(rule["method"], "GET")
                            self.assertFalse(set(rule["path"]) & REGEX_SYNTAX)
                            self.assertIn(rule["path"], paths)

    def test_probe_policies_never_isolate_an_open_pod(self):
        for policy in self.probe_policies:
            selected = [
                pod
                for pod in self.pods
                if pod.namespace == policy["metadata"]["namespace"]
                and selects(policy["spec"]["endpointSelector"], pod.labels)
            ]
            with self.subTest(policy=policy["metadata"]["name"]):
                self.assertTrue(selected, "selects no known pod")
                for pod in selected:
                    self.assertTrue(
                        self.isolating(pod, include_probes=False),
                        f"{pod.name} has no other ingress policy",
                    )
                self.assertEqual(list(policy["spec"]), ["endpointSelector", "ingress"])
                for rule in policy["spec"]["ingress"]:
                    self.assertEqual(rule["fromEntities"], ["host"])

    def test_host_reaches_only_probe_ports_and_documented_node_clients(self):
        for pod in self.pods:
            probe_ports = {probe.port for probe in pod.probes}
            for policy in self.isolating(pod, include_probes=True):
                if policy["kind"] != "CiliumNetworkPolicy":
                    continue
                rules: list[dict[str, Any]] = policy["spec"].get("ingress", [])
                for rule in rules:
                    if "host" not in rule.get("fromEntities", []):
                        continue
                    with self.subTest(pod=pod.name, policy=policy["metadata"]["name"]):
                        self.assertIn("toPorts", rule, "host admitted on every port")
                        entries: list[dict[str, Any]] = rule["toPorts"]
                        for entry in entries:
                            for port in entry["ports"]:
                                number = int(port["port"])
                                self.assertTrue(
                                    number in probe_ports
                                    or (pod.namespace, pod.name, number)
                                    in NODE_CLIENTS,
                                    f"host admitted on {number}",
                                )

    def test_probe_allowances_share_an_application_with_an_isolating_policy(self):
        for policy in self.probe_policies:
            for pod in self.pods:
                if pod.namespace != policy["metadata"]["namespace"] or not selects(
                    policy["spec"]["endpointSelector"], pod.labels
                ):
                    continue
                sources = {
                    other["_source"]
                    for other in self.isolating(pod, include_probes=False)
                }
                with self.subTest(policy=policy["metadata"]["name"], pod=pod.name):
                    self.assertIn(policy["_source"], sources)

    def test_tls_and_tcp_probe_ports_carry_no_http_rules(self):
        for pod in self.pods:
            for probe in pod.probes:
                if probe.kind == "httpGet" and probe.scheme == "HTTP":
                    continue
                for policy in self.isolating(pod, include_probes=True):
                    for rule in policy["spec"].get("ingress", []):
                        for to_ports in rule.get("toPorts", []):
                            if {
                                "port": str(probe.port),
                                "protocol": "TCP",
                            } in to_ports["ports"]:
                                with self.subTest(pod=pod.name, port=probe.port):
                                    self.assertNotIn("rules", to_ports)


if __name__ == "__main__":
    unittest.main()
