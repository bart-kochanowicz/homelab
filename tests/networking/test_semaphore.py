import re
from typing import Any

import yaml

from .support import ROOT, GatewayTestCase

HOSTNAME = "semaphore.thecavespace.net"
HOUSTON = "10.0.70.10/32"
CREDENTIAL_NAMES = re.compile(
    r"^(AWS_|TF_VAR_|CLOUDFLARE_|UNIFI_|GARAGE_)|(_TOKEN|_KEY|_SECRET)$"
)


class SemaphoreTests(GatewayTestCase):
    def app(self) -> list[dict[str, Any]]:
        return self.rendered("apps-semaphore.yaml")

    def kind(self, resources: list[dict[str, Any]], kind: str) -> dict[str, Any]:
        return next(item for item in resources if item["kind"] == kind)

    def test_server_runs_restricted_with_pinned_image_and_data_on_nvme(self):
        resources = self.app()
        deployment = self.kind(resources, "Deployment")
        claim = self.kind(resources, "PersistentVolumeClaim")
        pod = deployment["spec"]["template"]["spec"]
        self.assertEqual(deployment["spec"]["replicas"], 1)
        self.assertEqual(deployment["spec"]["strategy"], {"type": "Recreate"})
        self.assertFalse(pod["automountServiceAccountToken"])
        # Service links would set SEMAPHORE_PORT, which Semaphore parses as config.
        self.assertIs(pod["enableServiceLinks"], False)
        self.assertEqual(
            pod["securityContext"],
            {
                "runAsNonRoot": True,
                "runAsUser": 1001,
                "runAsGroup": 1001,
                "fsGroup": 1001,
                "fsGroupChangePolicy": "OnRootMismatch",
                "seccompProfile": {"type": "RuntimeDefault"},
            },
        )
        version = yaml.safe_load(
            (ROOT / "infra/ansible/inventory/host_vars/houston-01.yml").read_text()
        )["semaphore_runner_version"]
        for container in pod["initContainers"] + pod["containers"]:
            with self.subTest(container=container["name"]):
                self.assertRegex(
                    container["image"],
                    r"^docker\.io/semaphoreui/semaphore-community:v"
                    + re.escape(version)
                    + r"@sha256:[0-9a-f]{64}$",
                )
                self.assertEqual(
                    container["securityContext"],
                    {
                        "allowPrivilegeEscalation": False,
                        "readOnlyRootFilesystem": True,
                        "capabilities": {"drop": ["ALL"]},
                    },
                )
        self.assertEqual(claim["spec"]["storageClassName"], "local-path-nvme")
        self.assertEqual(
            claim["metadata"]["annotations"]["argocd.argoproj.io/sync-options"],
            "Prune=false,Delete=false",
        )
        backup = next(
            item
            for item in self.rendered("system-backups.yaml")
            if item["kind"] == "PreBackupPod"
            and item["metadata"]["namespace"] == "semaphore"
        )
        source = next(
            item
            for item in backup["spec"]["pod"]["spec"]["volumes"]
            if item["name"] == "data"
        )
        self.assertEqual(
            source["persistentVolumeClaim"]["claimName"], claim["metadata"]["name"]
        )
        self.assertIn(
            "/data/database.sqlite",
            backup["spec"]["pod"]["spec"]["initContainers"][0]["args"][0],
        )

    def test_tasks_run_only_on_remote_runners_and_pod_holds_no_provider_credentials(
        self,
    ):
        deployment = self.kind(self.app(), "Deployment")
        pod = deployment["spec"]["template"]["spec"]
        server = pod["containers"][0]
        env = {item["name"]: item for item in server["env"]}
        self.assertEqual(
            env["SEMAPHORE_DEFAULT_GLOBAL_RUNNERS_MODE"]["value"], "require"
        )
        self.assertEqual(
            server["command"],
            ["/sbin/tini", "--", "/usr/local/bin/semaphore", "server", "--no-config"],
        )
        secret_refs = {
            name: item["valueFrom"]["secretKeyRef"]
            for container in pod["initContainers"] + pod["containers"]
            for name, item in {i["name"]: i for i in container["env"]}.items()
            if "valueFrom" in item
        }
        self.assertEqual(
            secret_refs,
            {
                "SEMAPHORE_ADMIN_PASSWORD": {
                    "name": "semaphore-secret",
                    "key": "admin-password",
                },
                "SEMAPHORE_ACCESS_KEY_ENCRYPTION": {
                    "name": "semaphore-secret",
                    "key": "access-key-encryption",
                },
                "SEMAPHORE_COOKIE_HASH": {
                    "name": "semaphore-secret",
                    "key": "cookie-hash",
                },
                "SEMAPHORE_COOKIE_ENCRYPTION": {
                    "name": "semaphore-secret",
                    "key": "cookie-encryption",
                },
                "SEMAPHORE_RUNNER_REGISTRATION_TOKEN": {
                    "name": "semaphore-secret",
                    "key": "runner-registration-token",
                },
            },
        )
        self.assertNotIn("SEMAPHORE_ADMIN_PASSWORD", env)
        for container in pod["initContainers"] + pod["containers"]:
            self.assertNotIn("envFrom", container)
            for item in container["env"]:
                if not item["name"].startswith("SEMAPHORE_"):
                    self.assertIsNone(CREDENTIAL_NAMES.search(item["name"]))
        sealed = self.kind(self.app(), "SealedSecret")
        self.assertEqual(
            set(sealed["spec"]["encryptedData"]),
            {ref["key"] for ref in secret_refs.values()},
        )
        mounted = {
            volume["secret"]["secretName"]
            for volume in pod["volumes"]
            if "secret" in volume
        }
        self.assertEqual(mounted, {"semaphore-backend-tls"})

    def test_admin_route_requires_verified_backend_tls(self):
        resources = self.app()
        deployment = self.kind(resources, "Deployment")
        route = self.kind(resources, "HTTPRoute")
        service = self.kind(resources, "Service")
        certificate = self.kind(resources, "Certificate")
        policy = self.kind(resources, "BackendTLSPolicy")
        server = deployment["spec"]["template"]["spec"]["containers"][0]
        env = {item["name"]: item.get("value") for item in server["env"]}
        self.assertEqual(env["SEMAPHORE_WEB_ROOT"], f"https://{HOSTNAME}")
        self.assertEqual(env["SEMAPHORE_TLS_ENABLED"], "true")
        mount = next(
            item for item in server["volumeMounts"] if item["name"] == "backend-tls"
        )
        self.assertTrue(mount["readOnly"])
        self.assertEqual(
            env["SEMAPHORE_TLS_CERT_FILE"], mount["mountPath"] + "/tls.crt"
        )
        self.assertEqual(env["SEMAPHORE_TLS_KEY_FILE"], mount["mountPath"] + "/tls.key")
        self.assertEqual(certificate["spec"]["dnsNames"], [HOSTNAME])
        self.assertEqual(certificate["spec"]["secretName"], "semaphore-backend-tls")
        self.assertEqual(
            deployment["metadata"]["annotations"][
                "secret.reloader.stakater.com/reload"
            ],
            certificate["spec"]["secretName"],
        )
        self.assertEqual(
            certificate["spec"]["secretTemplate"]["labels"],
            {"homelab/reload": "semaphore-tls"},
        )
        for probe in ("startupProbe", "livenessProbe", "readinessProbe"):
            self.assertEqual(
                server[probe]["httpGet"],
                {"path": "/api/ping", "port": "https", "scheme": "HTTPS"},
            )
        self.assertEqual(route["spec"]["hostnames"], [HOSTNAME])
        self.assertEqual(
            route["spec"]["parentRefs"],
            [
                {
                    "name": "private-admin",
                    "namespace": "private-admin",
                    "sectionName": "semaphore",
                }
            ],
        )
        self.assertEqual(
            route["spec"]["rules"][0]["backendRefs"],
            [{"name": "semaphore", "port": 3000}],
        )
        self.assertEqual(
            service["spec"]["ports"],
            [{"name": "https", "port": 3000, "targetPort": 3000, "protocol": "TCP"}],
        )
        self.assertEqual(
            policy["spec"],
            {
                "targetRefs": [
                    {
                        "group": "",
                        "kind": "Service",
                        "name": "semaphore",
                        "sectionName": "https",
                    }
                ],
                "validation": {
                    "wellKnownCACertificates": "System",
                    "hostname": HOSTNAME,
                },
            },
        )

    def test_houston_reaches_only_the_runner_api(self):
        policy = next(
            item
            for item in self.resources_of_kind("SecurityPolicy")
            if item["metadata"]["name"] == "private-admin-access"
        )
        rules = policy["spec"]["authorization"]["rules"]
        houston = [
            rule for rule in rules if HOUSTON in rule["principal"]["clientCIDRs"]
        ]
        self.assertEqual(
            {rule["name"] for rule in houston},
            {"houston-crafty-api", "houston-semaphore-runner"},
        )
        for rule in houston:
            self.assertEqual(rule["principal"]["clientCIDRs"], [HOUSTON])
        rule = next(
            item for item in houston if item["name"] == "houston-semaphore-runner"
        )
        self.assertEqual(
            rule["principal"]["headers"],
            [{"name": ":authority", "values": [HOSTNAME, f"{HOSTNAME}:443"]}],
        )
        self.assertEqual(rule["operation"]["path"]["type"], "RegularExpression")
        allowed = rule["operation"]["path"]["value"]
        for path in ("/api/internal/runners", "/api/internal/runners?x=1"):
            self.assertIsNotNone(re.fullmatch(allowed, path), path)
        for path in (
            "/",
            "/api/ping",
            "/api/auth/login",
            "/api/internal/runners/1",
            "/api/internal/runnersx",
            "/api/runners",
            "/api/project/1/tasks",
            "/api/internal/runners/../auth/login",
        ):
            self.assertIsNone(re.fullmatch(allowed, path), path)

    def test_pod_accepts_only_the_admin_proxy_and_resolves_names_only(self):
        policies = self.rendered("system-network-policies.yaml")
        mine = [
            item
            for item in policies
            if item["kind"] == "NetworkPolicy"
            and item["metadata"]["namespace"] == "semaphore"
        ]
        self.assertEqual(
            {item["metadata"]["name"] for item in mine},
            {"default-deny", "allow-semaphore"},
        )
        app = next(
            item for item in mine if item["metadata"]["name"] == "allow-semaphore"
        )
        admin = next(
            item
            for item in policies
            if item["kind"] == "CiliumNetworkPolicy"
            and item["metadata"]["name"] == "private-proxy"
            and item["metadata"]["namespace"] == "private-admin"
        )
        self.assertEqual(
            app["spec"]["ingress"],
            [
                {
                    "from": [
                        {
                            "namespaceSelector": {
                                "matchLabels": {
                                    "kubernetes.io/metadata.name": "private-admin"
                                }
                            },
                            "podSelector": {
                                "matchLabels": admin["spec"]["endpointSelector"][
                                    "matchLabels"
                                ]
                            },
                        }
                    ],
                    "ports": [{"protocol": "TCP", "port": 3000}],
                }
            ],
        )
        self.assertEqual(len(app["spec"]["egress"]), 1)
        self.assertEqual(
            app["spec"]["egress"][0]["to"],
            [
                {
                    "namespaceSelector": {
                        "matchLabels": {"kubernetes.io/metadata.name": "kube-system"}
                    },
                    "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
                }
            ],
        )
        self.assertEqual(
            {port["port"] for port in app["spec"]["egress"][0]["ports"]}, {53}
        )
        egress = [
            rule
            for rule in admin["spec"]["egress"]
            if any(
                item.get("matchLabels", {}).get("k8s:io.kubernetes.pod.namespace")
                == "semaphore"
                for item in rule.get("toEndpoints", [])
            )
        ]
        self.assertEqual(
            egress,
            [
                {
                    "toEndpoints": [
                        {
                            "matchLabels": {
                                "k8s:io.kubernetes.pod.namespace": "semaphore",
                                "k8s:app.kubernetes.io/name": "semaphore",
                            }
                        }
                    ],
                    "toPorts": [{"ports": [{"port": "3000", "protocol": "TCP"}]}],
                }
            ],
        )
