import re
from pathlib import Path
from typing import Any

from .support import GatewayTestCase

TERRAFORM = Path(__file__).resolve().parents[2] / "terraform"

LABELS = {"app.kubernetes.io/name": "cloudflared"}


class CloudflaredTests(GatewayTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.policies = cls.rendered("system-network-policies.yaml")

    def policy(self, kind: str, namespace: str | None, name: str) -> dict[str, Any]:
        return next(
            item
            for item in self.policies
            if item["kind"] == kind
            and item["metadata"]["name"] == name
            and item["metadata"].get("namespace") == namespace
        )

    def test_connector_runs_without_privileges_or_cluster_credentials(self):
        resources = self.rendered("system-cloudflared.yaml")
        self.assertLessEqual(
            {item["kind"] for item in resources},
            {"Deployment", "ServiceAccount", "SealedSecret"},
        )
        deployment = next(item for item in resources if item["kind"] == "Deployment")
        self.assertEqual(deployment["metadata"]["namespace"], "cloudflared")
        pod = deployment["spec"]["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertNotIn("hostNetwork", pod)
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        self.assertEqual(
            pod["securityContext"]["seccompProfile"], {"type": "RuntimeDefault"}
        )
        (container,) = pod["containers"]
        self.assertRegex(
            container["image"],
            r"^docker\.io/cloudflare/cloudflared:\d{4}\.\d+\.\d+@sha256:[0-9a-f]{64}$",
        )
        self.assertEqual(
            container["securityContext"],
            {
                "allowPrivilegeEscalation": False,
                "readOnlyRootFilesystem": True,
                "capabilities": {"drop": ["ALL"]},
            },
        )
        # The token comes from a file: arguments and the environment are easier to leak.
        self.assertNotIn("env", container)
        self.assertIn("--token-file=/etc/cloudflared/token", container["args"])
        (volume,) = pod["volumes"]
        self.assertEqual(volume["secret"]["secretName"], "cloudflared-token")

    def test_connector_reaches_only_dns_cloudflare_and_home_assistant(self):
        deny = self.policy("NetworkPolicy", "cloudflared", "default-deny")
        self.assertEqual(
            deny["spec"], {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]}
        )
        spec = self.policy("CiliumNetworkPolicy", "cloudflared", "cloudflared")["spec"]
        self.assertEqual(spec["endpointSelector"], {"matchLabels": LABELS})
        self.assertNotIn("ingress", spec)
        self.assertEqual(
            spec["egress"],
            [
                {
                    "toEndpoints": [
                        {
                            "matchLabels": {
                                "k8s:io.kubernetes.pod.namespace": "kube-system",
                                "k8s:k8s-app": "kube-dns",
                            }
                        }
                    ],
                    "toPorts": [
                        {
                            "ports": [
                                {"port": "53", "protocol": "UDP"},
                                {"port": "53", "protocol": "TCP"},
                            ]
                        }
                    ],
                },
                {
                    "toCIDR": ["198.41.192.0/24", "198.41.200.0/24"],
                    "toPorts": [
                        {
                            "ports": [
                                {"port": "7844", "protocol": "UDP"},
                                {"port": "7844", "protocol": "TCP"},
                            ]
                        }
                    ],
                },
                {
                    "toEntities": ["host", "remote-node"],
                    "toPorts": [{"ports": [{"port": "8123", "protocol": "TCP"}]}],
                },
            ],
        )
        selecting = [
            item["metadata"]["name"]
            for item in self.policies
            if item["metadata"].get("namespace") == "cloudflared"
        ]
        self.assertEqual(
            sorted(selecting),
            ["cloudflared", "default-deny", "kubelet-probes-cloudflared"],
        )

    def test_nodes_admit_the_connector_only_on_the_home_assistant_port(self):
        firewall = self.policy(
            "CiliumClusterwideNetworkPolicy", None, "homelab-host-firewall"
        )
        rules = [
            rule
            for rule in firewall["spec"]["ingress"]
            if "cloudflared" in str(rule.get("fromEndpoints"))
        ]
        self.assertEqual(
            rules,
            [
                {
                    "fromEndpoints": [
                        {
                            "matchLabels": {
                                "k8s:io.kubernetes.pod.namespace": "cloudflared",
                                "k8s:app.kubernetes.io/name": "cloudflared",
                            }
                        }
                    ],
                    "toPorts": [{"ports": [{"port": "8123", "protocol": "TCP"}]}],
                }
            ],
        )

    def test_private_gateways_never_admit_the_connector(self):
        for namespace in ("private-home", "private-admin"):
            with self.subTest(namespace=namespace):
                gateway = self.policy("CiliumNetworkPolicy", namespace, "private-proxy")
                self.assertNotIn("cloudflared", str(gateway["spec"]))
                self.assertTrue(gateway["spec"]["ingressDeny"])

    def test_the_public_name_depends_on_the_rules_that_protect_it(self):
        # `terraform test` does not see dependencies, so this reads the source.
        module = (TERRAFORM / "modules/cloudflare/remote-access/route.tf").read_text()
        record = module.split('resource "cloudflare_dns_record" "this"')[1]
        depends_on = re.search(r"depends_on = \[(.*?)\]", record, re.DOTALL)
        assert depends_on is not None
        self.assertEqual(
            set(re.findall(r"cloudflare_[\w.]+", depends_on[1])),
            {
                "cloudflare_ruleset.client_certificate",
                "cloudflare_ruleset.cache_bypass",
                "cloudflare_zero_trust_tunnel_cloudflared_config.this",
            },
        )

    def test_home_assistant_is_the_only_published_application(self):
        root = "\n".join(
            path.read_text() for path in sorted((TERRAFORM / "cloudflare").glob("*.tf"))
        )
        self.assertEqual(root.count("modules/cloudflare/remote-access"), 1)
        values = dict(re.findall(r'^\s+(\w+)\s+= "([^"]+)"$', root, re.MULTILINE))
        self.assertEqual(values["hostname"], "ha-remote.thecavespace.net")
        self.assertEqual(
            values["origin"],
            "https://home-assistant.home-assistant.svc.cluster.local:8123",
        )
        self.assertEqual(values["origin_server_name"], "ha.thecavespace.net")
        # Every Cloudflare resource, so another record, route or a rule that skips the
        # certificate check (such as cloudflare_access_rule) needs a change here.
        sources = [
            path.read_text()
            for directory in ("cloudflare", "modules/cloudflare")
            for path in (TERRAFORM / directory).rglob("*.tf")
            if ".terraform" not in path.parts
        ]
        resources = re.findall(
            r'^resource "(cloudflare_\w+)" "(\w+)"', "\n".join(sources), re.MULTILINE
        )
        self.assertEqual(
            sorted(resources),
            [
                ("cloudflare_certificate_authorities_hostname_associations", "this"),
                ("cloudflare_client_certificate", "this"),
                ("cloudflare_d1_database", "this"),
                ("cloudflare_dns_record", "dmarc"),
                ("cloudflare_dns_record", "this"),
                ("cloudflare_email_routing_address", "recipient"),
                ("cloudflare_email_sending_subdomain", "this"),
                ("cloudflare_r2_bucket", "terraform_state_backups"),
                ("cloudflare_r2_bucket_lock", "terraform_state_backups"),
                ("cloudflare_r2_managed_domain", "terraform_state_backups"),
                ("cloudflare_ruleset", "cache_bypass"),
                ("cloudflare_ruleset", "client_certificate"),
                ("cloudflare_workers_cron_trigger", "this"),
                ("cloudflare_workers_script", "this"),
                ("cloudflare_workers_script_subdomain", "this"),
                ("cloudflare_zero_trust_tunnel_cloudflared", "this"),
                ("cloudflare_zero_trust_tunnel_cloudflared_config", "this"),
            ],
        )
        proxied = re.findall(r"proxied\s*=\s*(\w+)", "\n".join(sources))
        self.assertEqual(sorted(proxied), ["false", "true"])


if __name__ == "__main__":
    import unittest

    unittest.main()
