import re

from .support import GatewayTestCase


class VaultUITests(GatewayTestCase):
    def test_gateway_authorizes_only_dex_endpoints_for_pod_network(self):
        policy = next(
            item
            for item in self.resources_of_kind("SecurityPolicy")
            if item["metadata"]["name"] == "private-admin-access"
        )
        self.assertEqual(policy["spec"]["authorization"]["defaultAction"], "Deny")
        rule = next(
            item
            for item in policy["spec"]["authorization"]["rules"]
            if item["name"] == "vault-dex-oidc"
        )
        self.assertEqual(rule["principal"]["clientCIDRs"], ["10.244.0.0/16"])
        self.assertEqual(
            rule["principal"]["headers"][0]["values"],
            ["argocd.thecavespace.net", "argocd.thecavespace.net:443"],
        )
        self.assertEqual(rule["operation"]["path"]["type"], "RegularExpression")
        allowed = rule["operation"]["path"]["value"]
        for endpoint in (
            ".well-known/openid-configuration",
            "keys",
            "token",
            "userinfo",
        ):
            self.assertIsNotNone(re.fullmatch(allowed, "/api/dex/" + endpoint))
        for endpoint in ("auth", "callback", "token/introspect"):
            self.assertIsNone(re.fullmatch(allowed, "/api/dex/" + endpoint))

    def test_vault_oidc_egress_is_limited_to_dns_and_private_proxy(self):
        policies = self.rendered("system-network-policies.yaml")
        policy = next(
            item
            for item in policies
            if item["kind"] == "NetworkPolicy"
            and item["metadata"].get("namespace") == "vault"
            and item["metadata"]["name"] == "allow-oidc"
        )
        self.assertEqual(policy["spec"]["policyTypes"], ["Egress"])
        rules = policy["spec"]["egress"]
        self.assertEqual(len(rules), 2)
        self.assertEqual(
            {(p["protocol"], p["port"]) for rule in rules for p in rule["ports"]},
            {("UDP", 53), ("TCP", 53), ("TCP", 10443)},
        )
        self.assertEqual(
            {
                rule["to"][0]["namespaceSelector"]["matchLabels"][
                    "kubernetes.io/metadata.name"
                ]
                for rule in rules
            },
            {"kube-system", "private-admin"},
        )

    def test_private_route_validates_backend_tls(self):
        resources = self.rendered("helm-vault.yaml")
        route = next(item for item in resources if item["kind"] == "HTTPRoute")
        self.assertEqual(route["spec"]["hostnames"], ["vault.thecavespace.net"])
        self.assertEqual(route["spec"]["parentRefs"][0]["sectionName"], "vault")
        self.assertEqual(
            route["spec"]["rules"][0]["backendRefs"], [{"name": "vault", "port": 8200}]
        )
        policy = next(item for item in resources if item["kind"] == "BackendTLSPolicy")
        route_wave = int(
            route["metadata"]
            .get("annotations", {})
            .get("argocd.argoproj.io/sync-wave", "0")
        )
        policy_wave = int(
            policy["metadata"]
            .get("annotations", {})
            .get("argocd.argoproj.io/sync-wave", "0")
        )
        self.assertLessEqual(route_wave, policy_wave)
        self.assertEqual(
            policy["spec"]["targetRefs"],
            [{"group": "", "kind": "Service", "name": "vault", "sectionName": "https"}],
        )
        self.assertEqual(
            policy["spec"]["validation"],
            {
                "hostname": "vault.thecavespace.net",
                "wellKnownCACertificates": "System",
            },
        )
        certificate = next(item for item in resources if item["kind"] == "Certificate")
        self.assertEqual(
            certificate["spec"]["issuerRef"]["name"], "letsencrypt-production"
        )
        self.assertEqual(certificate["spec"]["dnsNames"], ["vault.thecavespace.net"])

    def test_only_private_admin_proxy_and_backup_can_reach_vault(self):
        policies = self.rendered("system-network-policies.yaml")
        ingress = next(
            item
            for item in policies
            if item["kind"] == "NetworkPolicy"
            and item["metadata"]["namespace"] == "vault"
            and item["metadata"]["name"] == "allow-private-admin"
        )
        # allow-backup is checked in tests/backups/test_vault_snapshot.py.
        self.assertEqual(
            {
                item["metadata"]["name"]
                for item in policies
                if item["kind"] in {"NetworkPolicy", "CiliumNetworkPolicy"}
                and item["metadata"]["namespace"] == "vault"
                and item["spec"].get("ingress")
            },
            {"allow-private-admin", "allow-backup"},
        )
        peer = ingress["spec"]["ingress"][0]["from"][0]
        self.assertEqual(
            peer["namespaceSelector"]["matchLabels"],
            {"kubernetes.io/metadata.name": "private-admin"},
        )
        proxy = next(
            item
            for item in policies
            if item["kind"] == "CiliumNetworkPolicy"
            and item["metadata"]["namespace"] == "private-admin"
            and item["metadata"]["name"] == "private-proxy"
        )
        self.assertEqual(
            peer["podSelector"]["matchLabels"],
            proxy["spec"]["endpointSelector"]["matchLabels"],
        )
        self.assertEqual(
            ingress["spec"]["ingress"][0]["ports"], [{"protocol": "TCP", "port": 8200}]
        )
        egress = [
            rule
            for rule in proxy["spec"]["egress"]
            if any(
                ep.get("matchLabels", {}).get("k8s:io.kubernetes.pod.namespace")
                == "vault"
                for ep in rule.get("toEndpoints", [])
            )
        ]
        self.assertEqual(
            egress,
            [
                {
                    "toEndpoints": [
                        {
                            "matchLabels": {
                                "k8s:io.kubernetes.pod.namespace": "vault",
                                "k8s:app.kubernetes.io/name": "vault",
                                "k8s:component": "server",
                            }
                        }
                    ],
                    "toPorts": [{"ports": [{"port": "8200", "protocol": "TCP"}]}],
                }
            ],
        )
