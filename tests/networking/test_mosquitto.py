import re

from .support import GatewayTestCase, acl_allows, acl_rules

CAMERA = "10.0.50.190"
HOME_ASSISTANT_WORKER = "10.0.70.12"
BROKER_VIP = "10.0.70.202"
SUNSHINE_PC = "10.0.80.127"


class MosquittoTests(GatewayTestCase):
    def broker_resources(self):
        return self.rendered("apps-mosquitto.yaml")

    def test_broker_runs_unprivileged_from_a_pinned_image(self):
        deployment = next(
            item for item in self.broker_resources() if item["kind"] == "Deployment"
        )
        pod = deployment["spec"]["template"]["spec"]
        container = pod["containers"][0]
        self.assertEqual(deployment["spec"]["replicas"], 1)
        self.assertEqual(deployment["spec"]["strategy"], {"type": "Recreate"})
        self.assertRegex(
            container["image"],
            r"^docker\.io/library/eclipse-mosquitto:\d+\.\d+\.\d+-alpine@sha256:[0-9a-f]{64}$",
        )
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertEqual(
            pod["securityContext"],
            {
                "runAsNonRoot": True,
                "runAsUser": 1883,
                "runAsGroup": 1883,
                "fsGroup": 1883,
                "fsGroupChangePolicy": "OnRootMismatch",
                "seccompProfile": {"type": "RuntimeDefault"},
            },
        )
        self.assertEqual(
            container["securityContext"],
            {
                "allowPrivilegeEscalation": False,
                "readOnlyRootFilesystem": True,
                "capabilities": {"drop": ["ALL"]},
            },
        )
        self.assertEqual(
            container["ports"],
            [{"name": "mqtt", "containerPort": 1883, "protocol": "TCP"}],
        )
        for probe in ("startupProbe", "livenessProbe", "readinessProbe"):
            self.assertEqual(container[probe]["tcpSocket"], {"port": "mqtt"})
        self.assertIn("requests", container["resources"])
        self.assertIn("limits", container["resources"])
        self.assertNotIn("hostNetwork", pod)
        self.assertNotIn("hostPath", {key for v in pod["volumes"] for key in v})

    def test_wake_relay_is_probed_on_its_own_port_not_the_camera_port(self):
        resources = self.broker_resources()
        deployment = next(item for item in resources if item["kind"] == "Deployment")
        relay = next(
            container
            for container in deployment["spec"]["template"]["spec"]["containers"]
            if container["name"] == "doorview-wake"
        )
        script = next(item for item in resources if item["kind"] == "ConfigMap")[
            "data"
        ]["doorview-wake.py"]
        self.assertEqual(
            relay["ports"],
            [
                {"name": "wake", "containerPort": 7967, "protocol": "TCP"},
                {"name": "health", "containerPort": 7969, "protocol": "TCP"},
            ],
        )
        self.assertEqual(relay["readinessProbe"]["tcpSocket"], {"port": "health"})
        self.assertIn("HEALTH_PORT = 7969\n", script)
        self.assertIn('asyncio.start_server(health, "0.0.0.0", HEALTH_PORT)', script)

    def test_broker_requires_authentication_and_limits_the_camera_to_its_own_topics(
        self,
    ):
        resources = self.broker_resources()
        config = next(item for item in resources if item["kind"] == "ConfigMap")
        deployment = next(item for item in resources if item["kind"] == "Deployment")
        pod = deployment["spec"]["template"]["spec"]
        container = pod["containers"][0]
        settings = config["data"]["mosquitto.conf"].splitlines()
        self.assertEqual(
            [line for line in settings if line.startswith("listener ")],
            ["listener 1883", "listener 1884 127.0.0.1"],
        )
        self.assertIn("allow_anonymous false", settings)
        self.assertIn("persistence false", settings)
        self.assertNotIn("allow_anonymous true", settings)
        self.assertNotIn("per_listener_settings true", settings)
        # Only the loopback listener, for the wake-up relay in the pod, admits anonymous clients.
        self.assertEqual(
            [line for line in settings if line.startswith("listener_allow_anonymous")],
            ["listener_allow_anonymous true"],
        )
        self.assertGreater(
            settings.index("listener_allow_anonymous true"),
            settings.index("listener 1884 127.0.0.1"),
        )
        # Mosquitto refuses symlinked files, so both come from the init-container copy.
        self.assertIn("acl_file /mosquitto/runtime/acl", settings)
        self.assertIn("password_file /mosquitto/runtime/passwd", settings)

        acl = [
            line.strip() for line in config["data"]["acl"].splitlines() if line.strip()
        ]
        self.assertEqual(
            acl,
            [
                "# Anonymous clients, which only the loopback listener admits: the wake-up relay.",
                "topic read doorview/front-door-camera/live/set",
                "user home-assistant",
                "topic readwrite #",
                "user front-door-camera",
                "topic write doorview/front-door-camera/#",
                "topic write homeassistant/sensor/front-door-camera/+/config",
                "topic write homeassistant/binary_sensor/front-door-camera/+/config",
                "topic write homeassistant/event/front-door-camera/+/config",
                "topic read doorview/front-door-camera/live/set",
                "# HASS.Agent on the Sunshine PC, device name windowspc-01: its own discovery, state,",
                "# availability and command topics, and its notification and media player topics.",
                "user windowspc-01",
                "topic readwrite homeassistant/+/windowspc-01/#",
                "topic readwrite hass.agent/+/windowspc-01",
                "topic readwrite hass.agent/+/windowspc-01/#",
                "# The sleep service of Bazzite, the Sunshine PC's Linux boot: its own discovery",
                "# topics and its state, availability and command topics under its user name.",
                "user mqtt-bazzite",
                "topic readwrite homeassistant/+/mqtt-bazzite/#",
                "topic readwrite mqtt-bazzite/#",
            ],
        )

        mounts = {item["name"]: item for item in container["volumeMounts"]}
        volumes = {item["name"]: item for item in pod["volumes"]}
        self.assertEqual(
            {
                name: (item["mountPath"], item["readOnly"])
                for name, item in mounts.items()
            },
            {
                "config": ("/mosquitto/config", True),
                "runtime": ("/mosquitto/runtime", True),
            },
        )
        init = pod["initContainers"][0]
        self.assertEqual(init["image"], container["image"])
        self.assertEqual(init["securityContext"], container["securityContext"])
        self.assertEqual(
            {
                item["name"]: (item["mountPath"], item.get("readOnly", False))
                for item in init["volumeMounts"]
            },
            {
                "config": ("/mosquitto/config", True),
                "secret": ("/mosquitto/secret", True),
                "runtime": ("/mosquitto/runtime", False),
            },
        )
        self.assertIn("requests", init["resources"])
        self.assertIn("limits", init["resources"])
        self.assertEqual(
            volumes["runtime"]["emptyDir"], {"medium": "Memory", "sizeLimit": "1Mi"}
        )
        self.assertEqual(
            volumes["config"]["configMap"],
            {"name": "mosquitto-config", "defaultMode": 0o440},
        )
        self.assertEqual(
            volumes["secret"]["secret"],
            {"secretName": "mosquitto-secret", "defaultMode": 0o440},
        )
        # Only the sealed password file may be committed, never a plaintext Secret.
        self.assertFalse(any(item["kind"] == "Secret" for item in resources))
        sealed = [item for item in resources if item["kind"] == "SealedSecret"]
        self.assertEqual(len(sealed), 1)
        self.assertEqual(sealed[0]["metadata"]["name"], "mosquitto-secret")
        self.assertEqual(sealed[0]["metadata"]["namespace"], "mosquitto")
        self.assertEqual(
            list(sealed[0]["spec"]["encryptedData"]), ["passwd", "wake-pattern"]
        )
        self.assertNotIn("stringData", sealed[0]["spec"]["template"])
        self.assertNotIn("data", sealed[0]["spec"]["template"])

    def test_camera_reads_only_the_live_view_command_and_writes_only_its_own_topics(
        self,
    ):
        config = next(
            item for item in self.broker_resources() if item["kind"] == "ConfigMap"
        )
        rules = acl_rules(config["data"]["acl"])
        self.assertEqual(
            set(rules),
            {"home-assistant", "front-door-camera", "windowspc-01", "mqtt-bazzite"},
        )
        camera = "front-door-camera"
        prefix = "doorview/front-door-camera"
        # The only read grant: the live view command, one topic and no wildcard.
        self.assertEqual(
            [rule for rule in rules[camera] if rule[0] != "write"],
            [("read", f"{prefix}/live/set")],
        )
        self.assertTrue(acl_allows(rules, camera, "read", f"{prefix}/live/set"))
        for topic in (
            f"{prefix}/live",
            f"{prefix}/live/state",
            f"{prefix}/live/set/extra",
            f"{prefix}/snapshot",
            f"{prefix}/availability",
            "doorview/front-door-camera-2/live/set",
            "doorview/other/live/set",
            "homeassistant/switch/front-door-camera/live/config",
        ):
            self.assertFalse(acl_allows(rules, camera, "read", topic), topic)
        # A wildcard subscription does not get around it: the broker matches the
        # filter itself against the ACL, and no read rule is a wildcard.
        for pattern in (f"{prefix}/#", f"{prefix}/live/+", "#", "doorview/#"):
            self.assertFalse(acl_allows(rules, camera, "read", pattern), pattern)
        # Writing is what it was: its own prefix and its own discovery topics.
        for topic in (
            f"{prefix}/snapshot",
            f"{prefix}/live",
            f"{prefix}/live/state",
            f"{prefix}/availability",
            "homeassistant/sensor/front-door-camera/battery/config",
            "homeassistant/binary_sensor/front-door-camera/motion/config",
            "homeassistant/event/front-door-camera/button/config",
        ):
            self.assertTrue(acl_allows(rules, camera, "write", topic), topic)
        for topic in (
            "doorview/other/state",
            "homeassistant/switch/front-door-camera/live/config",
            "homeassistant/image/front-door-camera/live/config",
            "homeassistant/sensor/other/battery/config",
            "$SYS/broker/uptime",
        ):
            self.assertFalse(acl_allows(rules, camera, "write", topic), topic)
        # Home Assistant keeps its access, which includes sending the command.
        for access in ("read", "write"):
            self.assertTrue(
                acl_allows(rules, "home-assistant", access, f"{prefix}/live/set")
            )

    def test_pc_agent_uses_only_its_own_device_topics(self):
        config = next(
            item for item in self.broker_resources() if item["kind"] == "ConfigMap"
        )
        rules = acl_rules(config["data"]["acl"])
        pc = "windowspc-01"
        # What HASS.Agent publishes and subscribes to under its device name.
        for topic in (
            "homeassistant/sensor/windowspc-01/lastactive/config",
            "homeassistant/sensor/windowspc-01/lastactive/state",
            "homeassistant/sensor/windowspc-01/availability",
            "homeassistant/button/windowspc-01/sleep/config",
            "homeassistant/button/windowspc-01/sleep/set",
            "homeassistant/button/windowspc-01/sleep/action",
            "hass.agent/devices/windowspc-01",
            "hass.agent/notifications/windowspc-01",
            "hass.agent/media_player/windowspc-01/cmd",
        ):
            for access in ("read", "write"):
                self.assertTrue(acl_allows(rules, pc, access, topic), topic)
        # Nothing of another device, the camera or the broker.
        for topic in (
            "homeassistant/sensor/front-door-camera/battery/config",
            "homeassistant/button/windowspc-02/sleep/set",
            "homeassistant/status",
            "doorview/front-door-camera/live/set",
            "doorview/front-door-camera/snapshot",
            "hass.agent/devices/other",
            "$SYS/broker/uptime",
        ):
            for access in ("read", "write"):
                self.assertFalse(acl_allows(rules, pc, access, topic), topic)
        for pattern in ("#", "homeassistant/#", "hass.agent/#", "doorview/#"):
            self.assertFalse(acl_allows(rules, pc, "read", pattern), pattern)

    def test_bazzite_sleep_service_uses_only_its_own_topics(self):
        config = next(
            item for item in self.broker_resources() if item["kind"] == "ConfigMap"
        )
        rules = acl_rules(config["data"]["acl"])
        user = "mqtt-bazzite"
        for topic in (
            "homeassistant/button/mqtt-bazzite/sleep/config",
            "homeassistant/sensor/mqtt-bazzite/lastactive/config",
            "mqtt-bazzite/availability",
            "mqtt-bazzite/sleep/set",
            "mqtt-bazzite/lastactive/state",
        ):
            for access in ("read", "write"):
                self.assertTrue(acl_allows(rules, user, access, topic), topic)
        # Nothing of HASS.Agent on the same PC, the camera or the broker.
        for topic in (
            "homeassistant/button/windowspc-01/sleep/set",
            "hass.agent/devices/windowspc-01",
            "homeassistant/sensor/front-door-camera/battery/config",
            "homeassistant/status",
            "doorview/front-door-camera/live/set",
            "mqtt-bazzite-2/sleep/set",
            "$SYS/broker/uptime",
        ):
            for access in ("read", "write"):
                self.assertFalse(acl_allows(rules, user, access, topic), topic)
        for pattern in ("#", "homeassistant/#", "hass.agent/#", "doorview/#"):
            self.assertFalse(acl_allows(rules, user, "read", pattern), pattern)

    def test_broker_vip_is_allocated_only_to_the_broker_service(self):
        service = next(
            item for item in self.broker_resources() if item["kind"] == "Service"
        )
        pool = next(
            item
            for item in self.resources_of_kind("IPAddressPool")
            if item["metadata"]["name"] == "mosquitto"
        )
        announcement = self.resources_of_kind("L2Advertisement")[0]
        self.assertEqual(pool["metadata"]["namespace"], "metallb-system")
        self.assertEqual(pool["spec"]["addresses"], [BROKER_VIP + "/32"])
        self.assertFalse(pool["spec"]["autoAssign"])
        allocation = pool["spec"]["serviceAllocation"]
        self.assertEqual(allocation["namespaces"], ["mosquitto"])
        self.assertEqual(len(allocation["serviceSelectors"]), 1)
        selector = allocation["serviceSelectors"][0]["matchLabels"]
        self.assertEqual(
            selector,
            {
                "app.kubernetes.io/name": "mosquitto",
                "app.kubernetes.io/part-of": "homelab",
            },
        )
        self.assertEqual(service["metadata"]["namespace"], "mosquitto")
        self.assertLessEqual(selector.items(), service["metadata"]["labels"].items())
        self.assertEqual(
            service["metadata"]["annotations"],
            {
                "metallb.io/address-pool": "mosquitto",
                "metallb.io/loadBalancerIPs": BROKER_VIP,
            },
        )
        spec = service["spec"]
        self.assertEqual(spec["type"], "LoadBalancer")
        self.assertEqual(spec["loadBalancerClass"], "metallb.io/metallb")
        self.assertFalse(spec["allocateLoadBalancerNodePorts"])
        # Local keeps the camera's source address, which the pod policy matches.
        self.assertEqual(spec["externalTrafficPolicy"], "Local")
        self.assertEqual(
            spec["loadBalancerSourceRanges"],
            [CAMERA + "/32", HOME_ASSISTANT_WORKER + "/32", SUNSHINE_PC + "/32"],
        )
        self.assertEqual(
            spec["ports"],
            [
                {"name": "mqtt", "port": 1883, "targetPort": "mqtt", "protocol": "TCP"},
                {"name": "wake", "port": 7967, "targetPort": "wake", "protocol": "TCP"},
            ],
        )
        self.assertIn("mosquitto", announcement["spec"]["ipAddressPools"])

    def test_only_the_camera_home_assistant_and_the_pc_reach_the_broker(self):
        policies = self.rendered("system-network-policies.yaml")
        in_namespace = [
            item
            for item in policies
            if item["metadata"].get("namespace") == "mosquitto"
        ]
        deny = next(item for item in in_namespace if item["kind"] == "NetworkPolicy")
        self.assertEqual(deny["metadata"]["name"], "default-deny")
        self.assertEqual(deny["spec"]["podSelector"], {})
        self.assertEqual(deny["spec"]["policyTypes"], ["Ingress", "Egress"])
        allow = next(
            item for item in in_namespace if item["kind"] == "CiliumNetworkPolicy"
        )
        self.assertEqual(
            allow["spec"]["endpointSelector"],
            {"matchLabels": {"app.kubernetes.io/name": "mosquitto"}},
        )
        port = [{"ports": [{"port": "1883", "protocol": "TCP"}]}]
        camera = [
            {
                "ports": [
                    {"port": "1883", "protocol": "TCP"},
                    {"port": "7967", "protocol": "TCP"},
                ]
            }
        ]
        self.assertEqual(
            allow["spec"]["ingress"],
            [
                {"fromCIDR": [CAMERA + "/32"], "toPorts": camera},
                # The PC reaches MQTT only, never the camera's wake-up port.
                {"fromCIDR": [SUNSHINE_PC + "/32"], "toPorts": port},
                {"fromEntities": ["host", "remote-node"], "toPorts": port},
            ],
        )
        self.assertNotIn("egress", allow["spec"])
        self.assertNotIn("ingressDeny", allow["spec"])

    def test_namespace_and_project_admit_exactly_the_broker_resources(self):
        namespace = next(
            item
            for item in self.rendered("system-app-namespaces.yaml")
            if item["kind"] == "Namespace" and item["metadata"]["name"] == "mosquitto"
        )
        labels = namespace["metadata"]["labels"]
        self.assertEqual(labels["pod-security.kubernetes.io/enforce"], "restricted")
        self.assertEqual(labels["pod-security.kubernetes.io/audit"], "restricted")
        self.assertEqual(labels["pod-security.kubernetes.io/warn"], "restricted")
        self.assertEqual(
            namespace["metadata"]["annotations"]["argocd.argoproj.io/sync-options"],
            "Prune=false,Delete=false",
        )
        project = next(
            item
            for item in self.rendered("system-argocd.yaml")
            if item["kind"] == "AppProject"
            and item["metadata"]["name"] == "applications"
        )
        self.assertIn(
            {"namespace": "mosquitto", "server": "https://kubernetes.default.svc"},
            project["spec"]["destinations"],
        )
        platform = next(
            item
            for item in self.rendered("system-argocd.yaml")
            if item["kind"] == "AppProject" and item["metadata"]["name"] == "platform"
        )
        # The network-policies application belongs to the platform project.
        self.assertIn(
            {"namespace": "mosquitto", "server": "https://kubernetes.default.svc"},
            platform["spec"]["destinations"],
        )
        allowed = {
            (item["group"], item["kind"])
            for item in project["spec"]["namespaceResourceWhitelist"]
        }
        groups = {
            "ConfigMap": "",
            "Service": "",
            "ServiceAccount": "",
            "Deployment": "apps",
            "SealedSecret": "bitnami.com",
        }
        for item in self.broker_resources():
            self.assertIn((groups[item["kind"]], item["kind"]), allowed)
            self.assertEqual(item["metadata"]["namespace"], "mosquitto")
            self.assertRegex(
                item["metadata"]["name"], re.compile(r"^mosquitto(-config|-secret)?$")
            )
