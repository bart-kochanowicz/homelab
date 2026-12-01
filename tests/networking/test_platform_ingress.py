import ipaddress
import unittest
from typing import Any

from .support import ROOT, load, selects

NAMESPACES = ("monitoring", "argocd")
# A host-network client such as Home Assistant on the worker, and an Admin client.
# NetworkPolicies never admit host traffic; test_kubelet_probes covers the Cilium
# allowances that admit it on probe ports only.
WORKER = "10.0.70.12"
ADMIN = "10.0.80.5"
POD = "10.244.1.10"


class Client:
    def __init__(self, namespace: str | None, labels: dict[str, str], address: str):
        self.namespace = namespace
        self.labels = labels
        self.address = address


def host(address: str) -> Client:
    return Client(None, {}, address)


class PlatformIngressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rendered = ROOT / ".cache/rendered"
        cls.policies = [
            item
            for item in load(rendered / "system-network-policies.yaml")
            if item["kind"] == "NetworkPolicy"
            and item["metadata"]["namespace"] in NAMESPACES
        ]
        cls.monitoring = load(rendered / "system-monitoring.yaml")
        cls.logging = load(rendered / "system-logging.yaml")
        cls.argocd = load(ROOT / ".cache/argocd.yaml")
        cls.cilium = [
            item
            for name in ("system-network-policies.yaml", "system-logging.yaml")
            for item in load(rendered / name)
            if item["kind"] == "CiliumNetworkPolicy"
            and item["metadata"].get("namespace") in NAMESPACES
        ]

    def workload(self, resources: list[dict[str, Any]], kind: str, name: str):
        item = next(
            item
            for item in resources
            if item["kind"] == kind and item["metadata"]["name"] == name
        )
        return item["spec"]["template"]["metadata"]["labels"]

    def operator_pod(self, kind: str, label: str) -> dict[str, str]:
        """Labels the Prometheus Operator gives the pods of a Prometheus or Alertmanager."""
        name = next(
            item["metadata"]["name"] for item in self.monitoring if item["kind"] == kind
        )
        return {"app.kubernetes.io/name": label, label_key(kind): name}

    def pods(self) -> dict[str, tuple[str, dict[str, str]]]:
        deployment, statefulset = "Deployment", "StatefulSet"
        return {
            "alertmanager": (
                "monitoring",
                self.operator_pod("Alertmanager", "alertmanager"),
            ),
            "prometheus": ("monitoring", self.operator_pod("Prometheus", "prometheus")),
            "grafana": (
                "monitoring",
                self.workload(
                    self.monitoring, deployment, "kube-prometheus-stack-grafana"
                ),
            ),
            "kube-state-metrics": (
                "monitoring",
                self.workload(
                    self.monitoring,
                    deployment,
                    "kube-prometheus-stack-kube-state-metrics",
                ),
            ),
            "operator": (
                "monitoring",
                self.workload(
                    self.monitoring, deployment, "kube-prometheus-stack-operator"
                ),
            ),
            "loki": ("monitoring", self.workload(self.logging, statefulset, "loki")),
            **{
                name.removeprefix("argocd-"): (
                    "argocd",
                    self.workload(self.argocd, kind, name),
                )
                for kind, name in (
                    (deployment, "argocd-server"),
                    (deployment, "argocd-repo-server"),
                    (deployment, "argocd-redis"),
                    (deployment, "argocd-dex-server"),
                    (deployment, "argocd-applicationset-controller"),
                    (deployment, "argocd-notifications-controller"),
                    (statefulset, "argocd-application-controller"),
                )
            },
        }

    def allows(self, target: str, client: Client, port: int) -> bool:
        namespace, labels = self.pods()[target]
        selecting = [
            policy
            for policy in self.policies
            if policy["metadata"]["namespace"] == namespace
            and "Ingress" in policy["spec"]["policyTypes"]
            and selects(policy["spec"]["podSelector"], labels)
        ]
        self.assertTrue(selecting, f"{target} is not isolated")
        for policy in selecting:
            for rule in policy["spec"].get("ingress", []):
                ports = rule.get("ports")
                if ports is not None and {"protocol": "TCP", "port": port} not in ports:
                    continue
                if "from" not in rule or any(
                    self.peer_matches(peer, namespace, client) for peer in rule["from"]
                ):
                    return True
        return False

    @staticmethod
    def peer_matches(peer: dict[str, Any], namespace: str, client: Client) -> bool:
        if "ipBlock" in peer:
            block = peer["ipBlock"]
            address = ipaddress.ip_address(client.address)
            return address in ipaddress.ip_network(block["cidr"]) and not any(
                address in ipaddress.ip_network(cidr)
                for cidr in block.get("except", [])
            )
        # Pod selectors never match host-network traffic.
        if client.namespace is None:
            return False
        if "namespaceSelector" in peer:
            namespace_labels = {"kubernetes.io/metadata.name": client.namespace}
            if not selects(peer["namespaceSelector"], namespace_labels):
                return False
        elif client.namespace != namespace:
            return False
        return selects(peer.get("podSelector", {}), client.labels)

    def client(self, name: str) -> Client:
        namespace, labels = self.pods()[name]
        return Client(namespace, labels, POD)

    def test_platform_namespaces_deny_ingress_by_default(self):
        for namespace in NAMESPACES:
            with self.subTest(namespace=namespace):
                default = next(
                    policy
                    for policy in self.policies
                    if policy["metadata"]["namespace"] == namespace
                    and policy["metadata"]["name"] == "default-deny-ingress"
                )
                self.assertEqual(
                    default["spec"], {"podSelector": {}, "policyTypes": ["Ingress"]}
                )
        for policy in self.policies:
            with self.subTest(policy=policy["metadata"]["name"]):
                self.assertNotIn("Egress", policy["spec"]["policyTypes"])

    def test_monitoring_admits_only_the_clients_each_workload_serves(self):
        outsider = Client("n8n", self.pods()["prometheus"][1], POD)
        cases = [
            ("alertmanager", self.client("prometheus"), 9093, True),
            ("alertmanager", self.client("loki"), 9093, True),
            ("alertmanager", self.client("grafana"), 9093, True),
            ("alertmanager", self.client("prometheus"), 8080, True),
            ("alertmanager", self.client("grafana"), 8080, False),
            ("alertmanager", self.client("kube-state-metrics"), 9093, False),
            ("alertmanager", self.client("operator"), 9093, False),
            ("alertmanager", self.client("prometheus"), 9094, False),
            ("alertmanager", outsider, 9093, False),
            ("alertmanager", host(WORKER), 9093, False),
            ("alertmanager", host(ADMIN), 9093, False),
            ("prometheus", self.client("grafana"), 9090, True),
            ("prometheus", self.client("prometheus"), 9090, True),
            ("prometheus", self.client("prometheus"), 8080, True),
            ("prometheus", self.client("alertmanager"), 9090, False),
            ("prometheus", self.client("grafana"), 8080, False),
            ("prometheus", outsider, 9090, False),
            ("prometheus", host(WORKER), 9090, False),
            ("kube-state-metrics", self.client("prometheus"), 8080, True),
            ("kube-state-metrics", self.client("grafana"), 8080, False),
            ("kube-state-metrics", host(WORKER), 8080, False),
            ("operator", self.client("prometheus"), 10250, True),
            ("operator", self.client("grafana"), 10250, False),
            ("operator", host(WORKER), 10250, False),
            ("grafana", self.client("prometheus"), 3000, True),
            ("grafana", host(WORKER), 3000, False),
        ]
        for target, client, port, expected in cases:
            with self.subTest(target=target, client=client.labels, port=port):
                self.assertIs(self.allows(target, client, port), expected)

    def test_argocd_components_admit_only_each_other_and_listed_clients(self):
        proxy = Client(
            "private-admin",
            {
                "app.kubernetes.io/managed-by": "envoy-gateway",
                "app.kubernetes.io/component": "proxy",
                "gateway.envoyproxy.io/owning-gateway-name": "private-admin",
            },
            POD,
        )
        impostor = Client("n8n", self.pods()["application-controller"][1], POD)
        prometheus = self.client("prometheus")
        cases = [
            ("repo-server", self.client("application-controller"), 8081, True),
            ("repo-server", self.client("server"), 8081, True),
            ("repo-server", self.client("applicationset-controller"), 8081, True),
            ("redis", self.client("repo-server"), 6379, True),
            ("dex-server", self.client("server"), 5556, True),
            ("dex-server", self.client("server"), 5557, True),
            ("application-controller", prometheus, 8082, True),
            ("server", proxy, 8080, True),
            ("server", host(ADMIN), 8080, True),
            ("server", prometheus, 8083, True),
            ("repo-server", host(WORKER), 8081, False),
            ("repo-server", impostor, 8081, False),
            ("repo-server", prometheus, 8081, False),
            ("repo-server", proxy, 8081, False),
            ("redis", host(WORKER), 6379, False),
            ("redis", impostor, 6379, False),
            ("dex-server", host(WORKER), 5556, False),
            ("dex-server", proxy, 5556, False),
            ("application-controller", host(WORKER), 8082, False),
            ("applicationset-controller", host(WORKER), 7000, False),
            ("notifications-controller", host(WORKER), 9001, False),
            ("server", host(WORKER), 8080, False),
        ]
        for target, client, port, expected in cases:
            with self.subTest(target=target, client=client.labels, port=port):
                self.assertIs(self.allows(target, client, port), expected)

    def test_every_selector_matches_a_rendered_workload(self):
        pods = self.pods()
        for policy in self.policies:
            namespace = policy["metadata"]["namespace"]
            selector = policy["spec"]["podSelector"]
            with self.subTest(policy=policy["metadata"]["name"]):
                self.assertTrue(
                    any(
                        pod_namespace == namespace and selects(selector, labels)
                        for pod_namespace, labels in pods.values()
                    )
                )
                for rule in policy["spec"].get("ingress", []):
                    for peer in rule.get("from", []):
                        if "podSelector" not in peer:
                            continue
                        peer_namespace = (
                            peer.get("namespaceSelector", {})
                            .get("matchLabels", {})
                            .get("kubernetes.io/metadata.name", namespace)
                        )
                        if peer_namespace not in NAMESPACES:
                            continue
                        self.assertTrue(
                            any(
                                pod_namespace == peer_namespace
                                and selects(peer["podSelector"], labels)
                                for pod_namespace, labels in pods.values()
                            ),
                            peer,
                        )

    def test_no_allowance_admits_node_identities_or_node_addresses(self):
        nodes = ipaddress.ip_network("10.0.70.0/24")
        for policy in self.cilium:
            if policy["metadata"]["name"].startswith("kubelet-probes-"):
                continue
            with self.subTest(policy=policy["metadata"]["name"]):
                for rule in policy["spec"].get("ingress", []):
                    self.assertFalse(
                        set(rule.get("fromEntities", []))
                        & {"host", "remote-node", "cluster", "all", "world"}
                    )
        for policy in self.policies:
            for rule in policy["spec"].get("ingress", []):
                for peer in rule.get("from", []):
                    if "ipBlock" in peer:
                        with self.subTest(policy=policy["metadata"]["name"], peer=peer):
                            network = ipaddress.ip_network(peer["ipBlock"]["cidr"])
                            self.assertFalse(network.overlaps(nodes))


def label_key(kind: str) -> str:
    return {
        "Prometheus": "operator.prometheus.io/name",
        "Alertmanager": "alertmanager",
    }[kind]


if __name__ == "__main__":
    unittest.main()
