import contextlib
import hashlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.error import HTTPError

from PIL import Image

from .support import ROOT, GatewayTestCase, acl_allows, acl_rules

CARD = "front-door-events-card.js"


class HomeAssistantGatewayTests(GatewayTestCase):
    def test_home_assistant_route_only_uses_its_private_home_listener_and_service(self):
        resources = self.rendered("apps-home-assistant.yaml")
        routes = [item for item in resources if item["kind"] == "HTTPRoute"]
        self.assertEqual(len(routes), 1)
        route = routes[0]
        self.assertEqual(route["metadata"]["namespace"], "home-assistant")
        spec = route["spec"]
        self.assertEqual(
            spec["parentRefs"],
            [
                {
                    "name": "private-home",
                    "namespace": "private-home",
                    "sectionName": "home-assistant",
                }
            ],
        )
        self.assertEqual(spec["hostnames"], ["ha.thecavespace.net"])
        self.assertEqual(len(spec["rules"]), 1)
        rule = spec["rules"][0]
        self.assertEqual(set(rule), {"matches", "backendRefs", "timeouts"})
        self.assertEqual(
            rule["matches"], [{"path": {"type": "PathPrefix", "value": "/"}}]
        )
        self.assertEqual(
            rule["backendRefs"], [{"name": "home-assistant", "port": 8123}]
        )
        self.assertEqual(rule["timeouts"], {"request": "0s"})
        service = next(
            item
            for item in resources
            if item["kind"] == "Service"
            and item["metadata"]["name"] == rule["backendRefs"][0]["name"]
        )
        self.assertEqual(
            service["metadata"]["namespace"], route["metadata"]["namespace"]
        )
        self.assertEqual(service["spec"]["type"], "ClusterIP")
        self.assertIn(
            {"name": "https", "port": 8123, "targetPort": 8123, "protocol": "TCP"},
            service["spec"]["ports"],
        )

    def test_home_assistant_backend_tls_matches_the_mounted_certificate_and_probes(
        self,
    ):
        resources = self.rendered("apps-home-assistant.yaml")
        certificate = next(item for item in resources if item["kind"] == "Certificate")
        policy = next(item for item in resources if item["kind"] == "BackendTLSPolicy")
        service = next(item for item in resources if item["kind"] == "Service")
        deployment = next(item for item in resources if item["kind"] == "Deployment")
        self.assertEqual(
            policy["spec"]["targetRefs"],
            [
                {
                    "group": "",
                    "kind": "Service",
                    "name": service["metadata"]["name"],
                    "sectionName": service["spec"]["ports"][0]["name"],
                }
            ],
        )
        self.assertEqual(
            policy["spec"]["validation"],
            {
                "hostname": "ha.thecavespace.net",
                "wellKnownCACertificates": "System",
            },
        )
        self.assertEqual(
            set(certificate["spec"]["dnsNames"]),
            {
                policy["spec"]["validation"]["hostname"],
                "ha-backend.thecavespace.net",
            },
        )
        self.assertEqual(
            certificate["spec"]["issuerRef"]["name"], "letsencrypt-production"
        )
        self.assertEqual(certificate["spec"]["privateKey"]["rotationPolicy"], "Always")
        self.assertLess(
            int(certificate["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"]),
            int(policy["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"]),
        )
        pod = deployment["spec"]["template"]["spec"]
        container = pod["containers"][0]
        mount = next(
            item for item in container["volumeMounts"] if item["name"] == "backend-tls"
        )
        self.assertTrue(mount["readOnly"])
        self.assertFalse({"subPath", "subPathExpr"} & set(mount))
        volume = next(item for item in pod["volumes"] if item["name"] == mount["name"])
        secret = certificate["spec"]["secretName"]
        self.assertEqual(volume["secret"], {"secretName": secret, "defaultMode": 0o400})
        self.assertEqual(
            deployment["metadata"]["annotations"][
                "secret.reloader.stakater.com/reload"
            ],
            secret,
        )
        self.assertEqual(deployment["spec"]["strategy"], {"type": "Recreate"})
        for probe in ("livenessProbe", "readinessProbe"):
            self.assertEqual(container[probe]["httpGet"]["scheme"], "HTTPS")
            port = next(
                item
                for item in container["ports"]
                if item["name"] == container[probe]["httpGet"]["port"]
            )
            self.assertEqual(
                port["containerPort"], service["spec"]["ports"][0]["targetPort"]
            )
        http = self.main_configuration()["http"]
        self.assertEqual(http["ssl_certificate"], mount["mountPath"] + "/tls.crt")
        self.assertEqual(http["ssl_key"], mount["mountPath"] + "/tls.key")

    def test_home_assistant_host_access_requires_home_proxy_identity(self):
        policies = self.rendered("system-network-policies.yaml")
        host = next(
            item
            for item in policies
            if item["kind"] == "CiliumClusterwideNetworkPolicy"
            and item["metadata"]["name"] == "homelab-host-firewall"
        )
        proxy_rules = [
            rule
            for rule in host["spec"]["ingress"]
            if any(
                selector.get("matchLabels", {}).get("k8s:io.kubernetes.pod.namespace")
                == "private-home"
                for selector in rule.get("fromEndpoints", [])
            )
        ]
        self.assertEqual(len(proxy_rules), 1)
        rule = proxy_rules[0]
        self.assertEqual(set(rule), {"fromEndpoints", "toPorts"})
        self.assertEqual(
            rule["fromEndpoints"],
            [
                {
                    "matchLabels": {
                        "k8s:io.kubernetes.pod.namespace": "private-home",
                        "k8s:app.kubernetes.io/managed-by": "envoy-gateway",
                        "k8s:app.kubernetes.io/component": "proxy",
                        "k8s:gateway.envoyproxy.io/owning-gateway-name": "private-home",
                    }
                }
            ],
        )
        ports = [{"ports": [{"port": "8123", "protocol": "TCP"}]}]
        self.assertEqual(rule["toPorts"], ports)
        home = next(
            item
            for item in policies
            if item["kind"] == "CiliumNetworkPolicy"
            and item["metadata"]["name"] == "private-proxy"
            and item["metadata"]["namespace"] == "private-home"
        )
        self.assertEqual(
            home["spec"]["endpointSelector"],
            {
                "matchLabels": {
                    "app.kubernetes.io/managed-by": "envoy-gateway",
                    "app.kubernetes.io/component": "proxy",
                    "gateway.envoyproxy.io/owning-gateway-name": "private-home",
                }
            },
        )
        node_rules = [rule for rule in home["spec"]["egress"] if "toEntities" in rule]
        self.assertEqual(
            node_rules, [{"toEntities": ["host", "remote-node"], "toPorts": ports}]
        )

    @staticmethod
    def yaml_json(text: str) -> Any:
        with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as directory:
            fixture = Path(directory) / "fixture.yaml"
            fixture.write_text(text)
            result = subprocess.run(
                ["yq", "-o=json", ".", str(fixture)],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
        return json.loads(result.stdout)

    def main_configuration(self) -> dict[str, Any]:
        """The configuration.yaml owned by the platform, without the packages."""
        config = self.config_map("home-assistant-config")
        return self.yaml_json(config["data"]["configuration.yaml"])

    def packages(self) -> dict[str, dict[str, Any]]:
        return {
            Path(name).stem: self.yaml_json(text)
            for name, text in self.config_map("home-assistant-packages")["data"].items()
        }

    def front_door_configuration(self) -> dict[str, Any]:
        """The configuration that Home Assistant runs: the main file plus its packages.

        Home Assistant merges the keys of each package into the configuration; a key
        in both would be an error there, so it is one here.
        """
        configuration = self.main_configuration()
        for package in self.packages().values():
            for key, value in package.items():
                self.assertNotIn(key, configuration)
                configuration[key] = value
        return configuration

    def test_urls_and_trusted_proxies_fit_local_and_remote_access(self):
        configuration = self.main_configuration()
        homeassistant = configuration["homeassistant"]
        self.assertEqual(homeassistant["internal_url"], "https://ha.thecavespace.net")
        self.assertEqual(
            homeassistant["external_url"], "https://ha-remote.thecavespace.net"
        )
        # Only pods and the host itself may name the client in X-Forwarded-For. A wider
        # list would let internet clients pass as local ones.
        self.assertIs(configuration["http"]["use_x_forwarded_for"], True)
        self.assertEqual(
            configuration["http"]["trusted_proxies"],
            ["10.244.0.0/16", "127.0.0.1", "::1"],
        )

    def test_camera_snapshot_is_a_raw_jpeg_mqtt_image_on_a_topic_the_camera_may_write(
        self,
    ):
        configuration = self.front_door_configuration()
        self.assertEqual(
            configuration["mqtt"]["image"][0],
            {
                "name": "Front door camera snapshot",
                "unique_id": "front_door_camera_snapshot",
                "image_topic": "doorview/front-door-camera/snapshot",
                "content_type": "image/jpeg",
                "encoding": "",
            },
        )
        broker = next(
            item
            for item in self.rendered("apps-mosquitto.yaml")
            if item["kind"] == "ConfigMap"
        )
        self.assertIn(
            "topic write doorview/front-door-camera/#",
            broker["data"]["acl"].splitlines(),
        )
        self.assertIn("max_packet_size 524288", broker["data"]["mosquitto.conf"])
        # The snapshot needs no credentials, router rule or Secret of its own.
        text = json.dumps(configuration)
        self.assertNotIn("10.0.50.190", text)
        # Three shell commands, the archive pruning, the detector call and the move
        # of a picture without a person; nothing reaches the camera.
        self.assertEqual(
            set(configuration["shell_command"]),
            {
                "front_door_snapshot_cleanup",
                "front_door_person_detect",
                "front_door_snapshot_set_aside",
            },
        )

    def front_door_automation(self, automation_id: str) -> dict[str, Any]:
        return next(
            item
            for item in self.front_door_configuration()["automation front_door"]
            if item["id"] == automation_id
        )

    def test_person_alert_waits_for_a_fresh_snapshot_and_says_nothing_without_a_person(
        self,
    ):
        automation = self.front_door_automation("front_door_person_detection")
        self.assertEqual(automation["mode"], "queued")
        self.assertEqual(automation["max_exceeded"], "silent")
        self.assertEqual(
            automation["triggers"],
            [
                {
                    "trigger": "state",
                    "entity_id": "binary_sensor.front_door_camera_motion",
                    "from": "off",
                    "to": "on",
                }
            ],
        )
        image = "image.front_door_camera_snapshot"
        actions = automation["actions"]
        wait = actions[0]["then"][0]
        self.assertEqual(
            wait["wait_for_trigger"],
            # null ignores attribute changes such as the rotating access token.
            [{"trigger": "state", "entity_id": image, "to": None}],
        )
        self.assertEqual(wait["timeout"], "00:00:20")
        self.assertTrue(wait["continue_on_timeout"])
        choice = actions[2]["choose"][0]
        self.assertIn("snapshot_is_new", choice["conditions"])
        inner = choice["sequence"][2]["choose"]
        # A person, a check that did not work, and a working check that finds nobody:
        # that one sends nothing and only moves the picture out of the events panel.
        self.assertEqual(
            [branch["conditions"] for branch in inner],
            [
                "{{ person_found }}",
                "{{ not checked }}",
                "{{ checked and not person_found }}",
            ],
        )
        self.assertNotIn("notify", json.dumps(inner[2]))
        move = inner[2]["sequence"]
        self.assertEqual(
            [step["action"] for step in move],
            ["shell_command.front_door_snapshot_set_aside"],
        )
        self.assertTrue(move[0]["continue_on_error"])
        # The checked picture is the moved one: both calls use the name taken before
        # the check, not the image state after it.
        self.assertEqual(move[0]["data"], {"file": "{{ archive_file }}"})
        self.assertEqual(choice["sequence"][0]["data"], {"file": "{{ archive_file }}"})
        self.assertIn("archive_file", actions[1]["variables"])
        person = inner[0]["sequence"][1]["data"]["data"]
        self.assertEqual(person["image"], f"/api/image_proxy/{image}")
        self.assertEqual(person["attachment"], {"url": f"/api/image_proxy/{image}"})
        # Every notification opens the events panel: iOS reads url, Android clickAction.
        opens = {"url": "/front-door-gallery", "clickAction": "/front-door-gallery"}
        self.assertEqual({key: person[key] for key in opens}, opens)
        self.assertEqual(
            inner[0]["sequence"][0]["data"]["topic"],
            "doorview/front-door-camera/person",
        )
        failed = inner[1]["sequence"][0]["data"]["data"]
        self.assertEqual({key: failed[key] for key in opens}, opens)
        self.assertEqual(failed["image"], f"/api/image_proxy/{image}")
        # A picture that never arrives is reported, not silent.
        missing = actions[2]["choose"][1]
        self.assertIn("35", missing["conditions"])
        self.assertIn(
            "as_timestamp(states('image.front_door_camera_snapshot'))",
            missing["conditions"],
        )
        default = missing["sequence"][0]["data"]
        self.assertIn("no snapshot arrived", default["message"])
        self.assertEqual(default["data"], opens)
        self.assertNotIn("default", actions[2])
        # The only generic "motion detected" notification is gone.
        self.assertNotIn(
            "front_door_motion_notification",
            [
                item["id"]
                for item in self.front_door_configuration()["automation front_door"]
            ],
        )

    def test_low_battery_notification_fires_once_when_the_battery_stays_below_20(self):
        automation = self.front_door_automation("front_door_camera_battery_low")
        self.assertEqual(
            automation["triggers"],
            [
                {
                    "trigger": "numeric_state",
                    "entity_id": "sensor.front_door_camera_battery_last_known",
                    "below": 20,
                    "for": "00:10:00",
                }
            ],
        )
        # No `above` or `attribute`: it fires on the crossing only and `for` ignores a
        # short voltage sag under load. It watches the last known value, because the
        # camera's own sensor is unavailable while the camera sleeps.
        self.assertEqual(automation["mode"], "single")
        self.assertNotIn("conditions", automation)
        (action,) = automation["actions"]
        self.assertEqual(action["action"], "notify.mobile_app_iphone_bart")
        self.assertIn("front_door_camera_battery", json.dumps(automation))
        # The same phone as the person alert.
        alert = self.front_door_automation("front_door_person_detection")
        self.assertIn(f'"action": "{action["action"]}"', json.dumps(alert["actions"]))

    def test_last_known_battery_keeps_the_reading_of_the_last_wake_up(self):
        configuration = self.front_door_configuration()
        (entry,) = configuration["template"]
        self.assertEqual(
            entry["triggers"],
            [
                {
                    "trigger": "state",
                    "entity_id": "sensor.front_door_camera_battery",
                    "not_to": ["unavailable", "unknown"],
                }
            ],
        )
        (sensor,) = entry["sensor"]
        self.assertEqual(sensor["unique_id"], "front_door_camera_battery_last_known")
        self.assertEqual(
            self.entity_id("sensor", sensor),
            "sensor.front_door_camera_battery_last_known",
        )
        self.assertEqual(sensor["unit_of_measurement"], "%")
        self.assertEqual(sensor["device_class"], "battery")
        self.assertIn("trigger.to_state.state", sensor["state"])

    def test_notification_automation_does_not_depend_on_the_archive(self):
        automations = self.front_door_configuration()["automation front_door"]
        self.assertEqual(
            [item["id"] for item in automations],
            [
                "front_door_camera_battery_low",
                "front_door_snapshot_archive",
                "front_door_person_detection",
                "front_door_snapshot_retention",
            ],
        )
        alert = json.dumps(automations[2])
        self.assertNotIn("image.snapshot", alert)

    def test_person_check_never_stops_the_alert_and_never_blocks_the_archive(self):
        automation = self.front_door_automation("front_door_person_detection")
        self.assertEqual(automation["mode"], "queued")
        self.assertEqual(
            [item["entity_id"] for item in automation["triggers"]],
            ["binary_sensor.front_door_camera_motion"],
        )
        call = automation["actions"][2]["choose"][0]["sequence"][0]
        self.assertEqual(call["action"], "shell_command.front_door_person_detect")
        # A detector that is down or slow must not stop the automation: the next
        # step reports that the check did not work.
        self.assertTrue(call["continue_on_error"])
        variables = automation["actions"][2]["choose"][0]["sequence"][1]["variables"]
        self.assertIn("'detections' in answer", variables["checked"])
        # It does not write the archive: that is another automation.
        self.assertNotIn("image.snapshot", json.dumps(automation))

    def detector_script(self, archive: Path, url: str) -> ModuleType:
        """The detector client, pointed at a test archive and server."""
        path = ROOT / "apps/home-assistant/config/bin/front-door-person-detect.py"
        # Not imported: that would leave a bytecode file in the delivered folder.
        module = ModuleType("person_detect")
        exec(compile(path.read_text(), path, "exec"), module.__dict__)
        module.__dict__.update(ARCHIVE=archive, URL=url)
        return module

    def test_detector_call_accepts_only_an_archive_file_name(self):
        command = self.front_door_configuration()["shell_command"][
            "front_door_person_detect"
        ]
        # Home Assistant runs a command that contains a template without a shell
        # (create_subprocess_exec after shlex.split): it must only start the script
        # with the file as its one argument, with no pipe, quote or `;` that only a
        # shell would understand.
        self.assertEqual(
            command, "python3 /config/bin/front-door-person-detect.py {{ file }}"
        )
        script = ROOT / "apps/home-assistant/config/bin/front-door-person-detect.py"
        self.assertIn('ARCHIVE = Path("/config/media/front-door")', script.read_text())
        # Anything else is refused before it is read.
        for argument in (
            "/etc/passwd",
            "/config/media/front-door/../../etc/passwd",
            "/config/media/front-door/2026-11-23_14-05-24.jpg.sh",
            "/config/media/front-door/2026-11-23_14-05-24.jpg\n",
            "/config/media/front-door/a/b/-11-23_14-05-24.jpg",
            "2026-11-23_14-05-24.jpg",
            "",
        ):
            result = subprocess.run(
                [sys.executable, str(script), argument],
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(result.returncode, 2, argument)
            self.assertEqual(result.stdout, b"")

    def test_detector_answer_lists_only_confident_people(self):
        script = self.detector_script(Path("/archive"), "http://127.0.0.1:1/infer")
        self.assertEqual(
            script.archived_file("/archive/2026-11-23_14-05-24.jpg"),
            Path("/archive/2026-11-23_14-05-24.jpg"),
        )
        answer = {
            "outputs": [
                {"name": "boxes", "data": [0.0] * 16},
                {"name": script.SCORES, "data": [0.97, 0.93, 0.5, 0.49]},
                {"name": script.CLASSES, "data": [1.0, 18.0, 1.0, 1.0]},
            ]
        }
        # The second is a dog and the last one is below the limit.
        self.assertEqual(
            script.people(answer),
            [
                {"label": "person", "confidence": 97.0},
                {"label": "person", "confidence": 50.0},
            ],
        )
        # An answer of another shape is a failed check, not "nobody is there".
        with self.assertRaises(KeyError):
            script.people({"outputs": []})
        # The pixels follow a JSON header whose length the server is told.
        request = script.infer_request(2, 1, b"RGBRGB")
        length = int(request.get_header("Inference-header-content-length"))
        self.assertEqual(
            json.loads(request.data[:length])["inputs"],
            [{"name": "image_tensor:0", "shape": [1, 1, 2, 3], "datatype": "UINT8"}],
        )
        self.assertEqual(request.data[length:], b"RGBRGB")

    def test_detector_prints_what_the_automation_reads(self):
        requests: list[tuple[dict[str, Any], bytes]] = []
        answers: list[tuple[int, bytes]] = []

        class Server(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                length = int(self.headers["Inference-Header-Content-Length"])
                requests.append((json.loads(body[:length]), body[length:]))
                status, answer = answers.pop(0)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Server)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as directory:
            script = self.detector_script(
                Path(directory), f"http://127.0.0.1:{server.server_port}/infer"
            )
            picture = Path(directory) / "2026-11-23_14-05-24.jpg"

            def run(mode: str, status: int, scores: list[float]) -> str:
                Image.new(mode, (4, 2), "white").save(picture)
                outputs = [
                    {"name": script.SCORES, "data": scores},
                    {"name": script.CLASSES, "data": [1.0] * len(scores)},
                ]
                answers.append((status, json.dumps({"outputs": outputs}).encode()))
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    try:
                        self.assertEqual(script.main([str(picture)]), 0)
                    except HTTPError as error:
                        error.close()
                return output.getvalue()

            # The automation reads `detections` and the label `person`.
            self.assertEqual(
                json.loads(run("RGB", 200, [0.97, 0.2])),
                {"detections": [{"label": "person", "confidence": 97.0}]},
            )
            # Nobody, on an infrared picture with one channel, is still an answer.
            self.assertEqual(json.loads(run("L", 200, [0.2])), {"detections": []})
            for header, pixels in requests:
                # Height before width, three channels.
                self.assertEqual(header["inputs"][0]["shape"], [1, 2, 4, 3])
                self.assertEqual(pixels, b"\xff" * 24)
            # A failed check prints nothing, so it is not taken for "nobody".
            self.assertEqual(run("RGB", 500, [0.97]), "")

    def test_detector_waits_for_the_archive_file(self):
        with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as directory:
            script = self.detector_script(Path(directory), "http://127.0.0.1:1/infer")
            picture = Path(directory) / "2026-11-23_14-05-24.jpg"
            self.assertFalse(script.wait_for_file(picture, seconds=0.3))
            picture.write_bytes(b"jpeg")
            self.assertTrue(script.wait_for_file(picture, seconds=5))

    def test_detector_runs_unprivileged_and_listens_only_on_loopback(self):
        configuration = self.rendered("apps-home-assistant.yaml")
        deployment = next(
            item for item in configuration if item["kind"] == "Deployment"
        )
        pod = deployment["spec"]["template"]["spec"]
        detector = next(
            item for item in pod["containers"] if item["name"] == "person-detector"
        )
        self.assertRegex(
            detector["image"],
            r"^docker\.io/openvino/model_server:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$",
        )
        self.assertEqual(
            detector["securityContext"],
            {
                "runAsNonRoot": True,
                "runAsUser": 65532,
                # Group root only for the model volume (root:root, mode 0770).
                "runAsGroup": 0,
                "allowPrivilegeEscalation": False,
                "readOnlyRootFilesystem": True,
                "capabilities": {"drop": ["ALL"]},
            },
        )
        self.assertIn("limits", detector["resources"])
        # It holds no credentials and does not see /config or the archive.
        mounted = {item["name"] for item in detector["volumeMounts"]}
        self.assertEqual(
            mounted,
            {"person-detector-config", "person-detector-model", "person-detector-tmp"},
        )
        self.assertNotIn("envFrom", detector)
        model = next(
            item for item in pod["volumes"] if item["name"] == "person-detector-model"
        )
        self.assertEqual(
            model["persistentVolumeClaim"]["claimName"],
            "home-assistant-person-detector-model",
        )
        self.assertEqual(detector["command"], ["bash", "/etc/person-detector/start.sh"])
        # The pod is on the host network: one API, on the loopback, at the address the
        # script calls. `--port` would also start gRPC on every address.
        start = self.config_map("person-detector-config")["data"]["start.sh"]
        options = re.findall(r"^    (--\S+) (.+?)(?: \\)?$", start, re.M)
        server = {name: value for name, value in options if "address" in name}
        self.assertEqual(server, {"--rest_bind_address": "127.0.0.1"})
        self.assertIn(("--rest_port", "8089"), options)
        self.assertNotIn("--port", dict(options))
        script = self.config_map("home-assistant-bin")["data"][
            "front-door-person-detect.py"
        ]
        self.assertEqual(
            re.findall(r"https?://[^\s\"]+", script),
            ["http://127.0.0.1:8089/v2/models/person/infer"],
        )

    def run_detector_start(
        self, root: Path, archive: Path, sha256: str
    ) -> tuple[str, subprocess.Popen[str]]:
        """Runs the start script with local paths, archive and a server that only reports."""
        start = (ROOT / "apps/home-assistant/person-detector/start.sh").read_text()
        for old, new in (
            (r"^url=.*$", f"url=file://{archive}"),
            (r"^sha256=.*$", f"sha256={sha256}"),
            (r"--proto '=https'", "--proto '=file'"),
            (r"^exec /ovms/bin/ovms", "exec echo serving"),
            (r"/models/", f"{root}/models/"),
        ):
            start, count = re.subn(old, lambda _, new=new: new, start, flags=re.M)
            self.assertGreater(count, 0, old)
        script = root / "start.sh"
        script.write_text(start)
        process = subprocess.Popen(
            ["bash", str(script)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        try:
            output, _ = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            output, _ = process.communicate()
            return output, process
        return output, process

    def test_detector_serves_only_a_verified_model_and_survives_a_failed_download(self):
        name = "faster_rcnn_inception_v2_coco_2018_01_28"
        with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as directory:
            root = Path(directory)
            (root / "models").mkdir()
            source = root / name
            source.mkdir()
            (source / "frozen_inference_graph.pb").write_bytes(b"model")
            archive = root / "model.tar.gz"
            subprocess.run(
                ["tar", "-czf", str(archive), "-C", str(root), name], check=True
            )
            good = hashlib.sha256(b"model").hexdigest()
            model = root / "models/person/1/frozen_inference_graph.pb"

            # A wrong checksum or no network: it keeps running and serves nothing.
            for source_archive, digest in (
                (archive, "0" * 64),
                (root / "missing.tar.gz", good),
            ):
                output, process = self.run_detector_start(root, source_archive, digest)
                self.assertEqual(process.returncode, -signal.SIGKILL, output)
                self.assertIn("trying again in a minute", output)
                self.assertNotIn("serving", output)
                self.assertFalse(model.exists())

            output, process = self.run_detector_start(root, archive, good)
            self.assertEqual(process.returncode, 0, output)
            self.assertIn("serving", output)
            self.assertEqual(model.read_bytes(), b"model")

            # Present and intact: no download. Damaged: replaced.
            output, _ = self.run_detector_start(root, root / "missing.tar.gz", good)
            self.assertNotIn("Downloading", output)
            self.assertIn("serving", output)
            model.write_bytes(b"damaged")
            output, _ = self.run_detector_start(root, archive, good)
            self.assertIn("Downloading", output)
            self.assertEqual(model.read_bytes(), b"model")

    def test_snapshots_are_archived_in_an_authenticated_media_directory(self):
        configuration = self.front_door_configuration()
        archive = "/config/media/front-door"
        self.assertEqual(
            configuration["homeassistant"]["media_dirs"], {"front_door": archive}
        )
        automation = self.front_door_automation("front_door_snapshot_archive")
        # The camera publishes snapshots retained, so Home Assistant sees the last
        # picture again after every restart or reconnect. Only a picture that follows
        # Motion turning on is saved: a replay is preceded by unavailable -> state.
        self.assertEqual(
            automation["triggers"],
            [
                {
                    "trigger": "state",
                    "entity_id": "binary_sensor.front_door_camera_motion",
                    "from": "off",
                    "to": "on",
                }
            ],
        )
        self.assertEqual(automation["mode"], "queued")
        image = "image.front_door_camera_snapshot"
        alert = self.front_door_automation("front_door_person_detection")
        # Same freshness rule as the alert, so both act on the same picture.
        self.assertEqual(
            automation["variables"]["snapshot_is_new"],
            alert["variables"]["snapshot_is_new"],
        )
        wait = automation["actions"][0]["then"][0]
        self.assertEqual(
            wait["wait_for_trigger"],
            # null ignores attribute changes such as the rotating access token.
            [{"trigger": "state", "entity_id": image, "to": None}],
        )
        self.assertEqual(wait["timeout"], "00:00:20")
        self.assertTrue(wait["continue_on_timeout"])
        self.assertEqual(
            automation["actions"][1]["variables"]["snapshot_is_new"],
            automation["variables"]["snapshot_is_new"],
        )
        save = automation["actions"][2]
        self.assertEqual(save["if"], "{{ snapshot_is_new }}")
        self.assertEqual(len(save["then"]), 1)
        action = save["then"][0]
        self.assertEqual(action["action"], "image.snapshot")
        self.assertEqual(action["target"], {"entity_id": image})
        filename = action["data"]["filename"]
        self.assertTrue(filename.startswith(archive + "/"))
        # Named by the picture's own arrival time, not by the motion or the run.
        self.assertIn(f"states('{image}')", filename)
        self.assertIn("'%Y-%m-%d_%H-%M-%S'", filename)
        self.assertTrue(filename.endswith(".jpg"))
        # /local serves /config/www without authentication: no picture goes there, and
        # the only /local URL is the card's script.
        text = json.dumps(configuration)
        self.assertNotIn("/www", text)
        self.assertEqual(
            re.findall(r"/local[^\"]*", text),
            [f"/local/front-door/{CARD}?v={self.card_version()}"],
        )
        self.assertNotIn("allowlist_external_dirs", text)

    def test_archive_directory_exists_before_home_assistant_validates_media_dirs(self):
        deployment = next(
            item
            for item in self.rendered("apps-home-assistant.yaml")
            if item["kind"] == "Deployment"
        )
        pod = deployment["spec"]["template"]["spec"]
        init = pod["initContainers"][0]
        self.assertEqual(init["command"][:2], ["sh", "-c"])
        self.assertTrue(
            init["command"][2].startswith("mkdir -p /config/media/front-door && ")
        )
        self.assertIn("cp -n ", init["command"][2])
        self.assertIn({"name": "config", "mountPath": "/config"}, init["volumeMounts"])
        self.assertFalse(init["securityContext"]["allowPrivilegeEscalation"])
        self.assertTrue(init["securityContext"]["readOnlyRootFilesystem"])

    def run_cleanup(self, archive: Path) -> subprocess.CompletedProcess[str]:
        command = self.front_door_configuration()["shell_command"][
            "front_door_snapshot_cleanup"
        ]
        self.assertIn("retention_days=90;", command)
        self.assertEqual(command.count("/config/media/front-door"), 1)
        return subprocess.run(
            ["sh", "-c", command.replace("/config/media/front-door", str(archive))],
            capture_output=True,
            text=True,
            timeout=15,
        )

    @staticmethod
    def age(path: Path, seconds: float) -> None:
        modified = time.time() - seconds
        os.utime(path, (modified, modified))

    def test_retention_deletes_only_archive_snapshots_older_than_ninety_days(self):
        with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as directory:
            root = Path(directory)
            archive = root / "front-door"
            archive.mkdir()
            outside = root / "outside.jpg"
            files = {
                "2026-08-01_10-00-00.jpg": 91 * 86400,
                "2026-08-23_10-00-00.jpg": 89 * 86400,
                "2026-11-12_10-00-00.jpg": 8 * 86400,
                "2026-11-20_10-00-00.jpg": 0,
                "notes.jpg": 120 * 86400,
                "2026-08-01_10-00-00.txt": 120 * 86400,
            }
            for name, age in files.items():
                path = archive / name
                path.write_bytes(b"jpeg")
                self.age(path, age)
            outside.write_bytes(b"jpeg")
            self.age(outside, 120 * 86400)
            (archive / "2026-07-01_10-00-00.jpg").symlink_to(outside)
            nested = archive / "nested"
            nested.mkdir()
            (nested / "2026-07-01_10-00-00.jpg").write_bytes(b"jpeg")
            self.age(nested / "2026-07-01_10-00-00.jpg", 120 * 86400)
            result = self.run_cleanup(archive)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                {path.name for path in archive.iterdir()},
                {
                    "2026-08-23_10-00-00.jpg",
                    "2026-11-12_10-00-00.jpg",
                    "2026-11-20_10-00-00.jpg",
                    "notes.jpg",
                    "2026-08-01_10-00-00.txt",
                    "2026-07-01_10-00-00.jpg",
                    "nested",
                },
            )
            self.assertTrue(outside.exists())
            self.assertTrue((nested / "2026-07-01_10-00-00.jpg").exists())

    def test_retention_succeeds_when_the_archive_is_empty_or_missing(self):
        with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as directory:
            archive = Path(directory) / "front-door"
            self.assertEqual(self.run_cleanup(archive).returncode, 0)
            archive.mkdir()
            result = self.run_cleanup(archive)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(archive.iterdir()), [])

    def test_retention_deletes_pictures_without_a_person_after_fourteen_days(self):
        with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as directory:
            archive = Path(directory) / "front-door"
            no_person = archive / "no-person"
            no_person.mkdir(parents=True)
            files = {
                no_person / "2026-11-01_10-00-00.jpg": 15 * 86400,
                no_person / "2026-11-12_10-00-00.jpg": 13 * 86400,
                no_person / "notes.jpg": 30 * 86400,
                archive / "2026-11-02_10-00-00.jpg": 15 * 86400,
            }
            for path, age in files.items():
                path.write_bytes(b"jpeg")
                self.age(path, age)
            result = self.run_cleanup(archive)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                {path.name for path in no_person.iterdir()},
                {"2026-11-12_10-00-00.jpg", "notes.jpg"},
            )
            # A picture with a person keeps the 90 days.
            self.assertTrue((archive / "2026-11-02_10-00-00.jpg").exists())

    def test_set_aside_moves_only_an_archive_file_into_the_no_person_folder(self):
        command = self.front_door_configuration()["shell_command"][
            "front_door_snapshot_set_aside"
        ]
        # The same rule as the detector call: the script with the file, no shell.
        self.assertEqual(command, "sh /config/bin/front-door-no-person.sh {{ file }}")
        script = (
            ROOT / "apps/home-assistant/config/bin/front-door-no-person.sh"
        ).read_text()
        self.assertIn("/config/media/front-door/????-??-??_??-??-??.jpg) ;;", script)
        with tempfile.TemporaryDirectory(dir=ROOT / ".cache") as directory:
            root = Path(directory)
            archive = root / "front-door"
            archive.mkdir()
            copy = root / "no-person.sh"
            copy.write_text(script.replace("/config/media/front-door", str(archive)))
            outside = root / "2026-11-24_10-00-00.jpg"
            outside.write_bytes(b"jpeg")
            picture = archive / "2026-11-24_10-00-00.jpg"
            picture.write_bytes(b"jpeg")
            for argument in (
                str(outside),
                f"{archive}/../2026-11-24_10-00-00.jpg",
                f"{archive}/2026-11-24_10-00-00.jpg.sh",
                f"{archive}/a/b/-11-24_10-00-00.jpg",
                "",
            ):
                result = subprocess.run(
                    ["sh", str(copy), argument],
                    capture_output=True,
                    timeout=15,
                    check=False,
                )
                self.assertEqual(result.returncode, 2, argument)
            self.assertTrue(outside.exists())
            self.assertFalse((archive / "no-person").exists())
            result = subprocess.run(
                ["sh", str(copy), str(picture)],
                capture_output=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(picture.exists())
            self.assertEqual(
                (archive / "no-person" / "2026-11-24_10-00-00.jpg").read_bytes(),
                b"jpeg",
            )

    def test_retention_runs_daily_and_at_startup_in_its_own_automation(self):
        automation = self.front_door_automation("front_door_snapshot_retention")
        self.assertEqual(
            automation["triggers"],
            [
                {"trigger": "time", "at": "04:15:00"},
                {"trigger": "homeassistant", "event": "start"},
            ],
        )
        self.assertEqual(
            automation["actions"],
            [{"action": "shell_command.front_door_snapshot_cleanup"}],
        )

    def test_archive_is_excluded_from_the_home_assistant_backup(self):
        values = json.loads(
            subprocess.run(
                ["yq", "-o=json", ".", str(ROOT / "system/backups/values.yaml")],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            ).stdout
        )
        application = next(
            item
            for item in values["applications"]
            if item["pvc"] == "home-assistant-data-nvme"
        )
        self.assertEqual(application["excludePaths"], ["media/front-door"])

    def config_map(self, prefix: str) -> dict[str, Any]:
        return next(
            item
            for item in self.rendered("apps-home-assistant.yaml")
            if item["kind"] == "ConfigMap"
            and re.fullmatch(prefix + r"(-[0-9a-z]+)?", item["metadata"]["name"])
        )

    def card_source(self) -> str:
        return self.config_map("home-assistant-www-front-door")["data"][CARD]

    def card_version(self) -> str:
        return hashlib.sha256(self.card_source().encode()).hexdigest()[:16]

    def test_card_is_a_custom_panel_that_lists_the_archive(self):
        configuration = self.front_door_configuration()
        panels = configuration["panel_custom"]
        self.assertEqual(len(panels), 1)
        panel = panels[0]
        self.assertEqual(panel["name"], "front-door-events-card")
        self.assertEqual(
            panel["module_url"],
            f"/local/front-door/{CARD}?v={self.card_version()}",
            "update ?v= to the start of the card's SHA-256 when the card changes",
        )
        self.assertFalse(panel["require_admin"])
        # The URL path of a panel needs a hyphen.
        self.assertRegex(panel["url_path"], r"^[a-z]+-[a-z-]+$")
        settings = panel["config"]
        self.assertEqual(set(settings), {"page_size", "sources", "live"})
        # The live tab drives the entities of the live view.
        entities = self.live_view_entities()
        self.assertEqual(
            settings["live"],
            {
                "switch": self.entity_id("switch", entities["switch"]),
                "image": self.entity_id("image", entities["image"]),
                "online": self.entity_id("binary_sensor", entities["binary_sensor"]),
            },
        )
        self.assertTrue(30 <= settings["page_size"] <= 50)
        media_dirs = configuration["homeassistant"]["media_dirs"]
        for source in settings["sources"]:
            self.assertEqual(set(source), {"label", "icon", "media_content_id"})
            match = re.fullmatch(
                r"media-source://media_source/([a-z_]+)", source["media_content_id"]
            )
            assert match, source
            self.assertIn(match.group(1), media_dirs)
        # The panel lists the pictures with a person: one source, the archive's own
        # files (a picture without a person is moved to a folder the card skips).
        self.assertEqual(
            [source["label"] for source in settings["sources"]], ["Person"]
        )

    def test_notifications_open_the_events_panel(self):
        panel = self.front_door_configuration()["panel_custom"][0]
        # Companion opens the path of the panel.
        path = f"/{panel['url_path']}"
        self.assertEqual(path, "/front-door-gallery")
        alert = self.front_door_automation("front_door_person_detection")
        text = json.dumps(alert)
        # The person, the failed check and the missing picture each open the panel.
        self.assertEqual(text.count(f'"url": "{path}"'), 3)
        self.assertEqual(text.count(f'"clickAction": "{path}"'), 3)

    def test_card_script_is_the_only_file_served_without_authentication(self):
        configuration = self.front_door_configuration()
        card = self.config_map("home-assistant-www-front-door")
        self.assertEqual(set(card["data"]), {CARD})
        deployment = next(
            item
            for item in self.rendered("apps-home-assistant.yaml")
            if item["kind"] == "Deployment"
        )
        pod = deployment["spec"]["template"]["spec"]
        container = pod["containers"][0]
        mounts = {item["name"]: item for item in container["volumeMounts"]}
        self.assertEqual(
            mounts["www-front-door"],
            {
                "name": "www-front-door",
                "mountPath": "/config/www/front-door",
                "readOnly": True,
            },
        )
        # Nothing but the card's directory is mounted under /config/www, and the
        # archive is not under it.
        www = [
            item["mountPath"]
            for item in container["volumeMounts"]
            if item["mountPath"].startswith("/config/www")
        ]
        self.assertEqual(www, ["/config/www/front-door"])
        for source in configuration["homeassistant"]["media_dirs"].values():
            self.assertFalse(source.startswith("/config/www"))
        volumes = {item["name"]: item for item in pod["volumes"]}
        self.assertEqual(
            volumes["www-front-door"]["configMap"]["name"], card["metadata"]["name"]
        )
        # The generated name carries a content hash, so a change rolls the pod.
        self.assertRegex(card["metadata"]["name"], r"-[0-9a-z]{10}$")

    def test_card_reaches_pictures_only_through_signed_media_source_urls(self):
        source = self.card_source()
        # Authenticated mechanisms only: the listing and a signed URL per picture.
        self.assertIn('"media_source/browse_media"', source)
        self.assertIn('"media_source/resolve_media"', source)
        # No fixed picture path, no unauthenticated route, nothing from outside.
        forbidden = [
            r"/media/",
            r"/local",
            r"/api/image_proxy",
            r"/www",
            r"authSig",
            r"\bfetch\(",
            r"XMLHttpRequest",
            r"\bWebSocket\(",
            r"\bimport\b",
            r"innerHTML",
            r"\beval\(",
            r"localStorage",
            r"https?://",
        ]
        self.assertEqual(
            [pattern for pattern in forbidden if re.search(pattern, source)], []
        )

    def test_card_reads_the_archive_file_names(self):
        source = self.card_source()
        pattern = re.search(r"const NAME = /(.+)/;", source)
        assert pattern
        name = re.compile(pattern.group(1))
        self.assertTrue(name.fullmatch("2026-11-21_18-30-00.jpg"))
        for other in ("notes.jpg", "2026-11-21_18-30-00.png", "2026-11-21 18-30.jpg"):
            self.assertIsNone(name.fullmatch(other))
        # The archive names its files with the format that the card parses and that
        # the retention matches.
        archive = self.front_door_automation("front_door_snapshot_archive")
        self.assertIn(
            "'%Y-%m-%d_%H-%M-%S'", archive["actions"][2]["then"][0]["data"]["filename"]
        )
        cleanup = self.front_door_configuration()["shell_command"][
            "front_door_snapshot_cleanup"
        ]
        self.assertIn("'????-??-??_??-??-??.jpg'", cleanup)

    LIVE = "doorview/front-door-camera/live"

    def live_view_entities(self) -> dict[str, dict[str, Any]]:
        mqtt = self.front_door_configuration()["mqtt"]
        return {
            "image": next(
                item for item in mqtt["image"] if item["unique_id"] == "front_door_live"
            ),
            "switch": mqtt["switch"][0],
            "binary_sensor": mqtt["binary_sensor"][0],
        }

    @staticmethod
    def entity_id(domain: str, entity: dict[str, Any]) -> str:
        return f"{domain}." + re.sub(r"[^a-z0-9]+", "_", entity["name"].lower())

    def test_live_frames_are_a_separate_raw_jpeg_image_entity(self):
        configuration = self.front_door_configuration()
        entities = self.live_view_entities()
        self.assertEqual(len(configuration["mqtt"]["image"]), 2)
        self.assertEqual(
            entities["image"],
            {
                "name": "Front door live",
                "unique_id": "front_door_live",
                "image_topic": self.LIVE,
                "content_type": "image/jpeg",
                "encoding": "",
            },
        )
        # Not the entity that the notification and the archive follow.
        snapshot = configuration["mqtt"]["image"][0]
        self.assertNotEqual(entities["image"]["image_topic"], snapshot["image_topic"])
        self.assertNotEqual(entities["image"]["unique_id"], snapshot["unique_id"])
        self.assertEqual(
            self.entity_id("image", entities["image"]), "image.front_door_live"
        )

    def test_live_view_switch_commands_the_camera_and_shows_what_it_reports(self):
        entities = self.live_view_entities()
        self.assertEqual(
            entities["switch"],
            {
                "name": "Front door live view",
                "unique_id": "front_door_live_view",
                "command_topic": f"{self.LIVE}/set",
                "state_topic": f"{self.LIVE}/state",
                "payload_on": "ON",
                "payload_off": "OFF",
                "state_on": "ON",
                "state_off": "OFF",
                # Not optimistic: it stays off when the camera does not answer.
                "optimistic": False,
                # A retained ON would start a view for whoever connects later.
                "retain": False,
                "qos": 0,
            },
        )
        self.assertEqual(
            self.entity_id("switch", entities["switch"]), "switch.front_door_live_view"
        )
        self.assertEqual(
            entities["binary_sensor"],
            {
                "name": "Front door camera online",
                "unique_id": "front_door_camera_online",
                "state_topic": "doorview/front-door-camera/availability",
                "payload_on": "online",
                "payload_off": "offline",
                "device_class": "connectivity",
            },
        )
        self.assertEqual(
            self.entity_id("binary_sensor", entities["binary_sensor"]),
            "binary_sensor.front_door_camera_online",
        )
        # Home Assistant 2026.10 left YAML entities with an `availability` unavailable
        # after a restart, so the camera's state is read as a state topic instead.
        for entity in entities.values():
            self.assertNotIn("availability", entity)
            self.assertNotIn("availability_topic", entity)

    def test_live_view_topics_match_what_the_broker_lets_the_camera_do(self):
        entities = self.live_view_entities()
        broker = next(
            item
            for item in self.rendered("apps-mosquitto.yaml")
            if item["kind"] == "ConfigMap"
        )
        rules = acl_rules(broker["data"]["acl"])
        camera, home_assistant = "front-door-camera", "home-assistant"
        command = entities["switch"]["command_topic"]
        # The camera reads the command and nothing else; Home Assistant sends it.
        self.assertTrue(acl_allows(rules, camera, "read", command))
        self.assertTrue(acl_allows(rules, home_assistant, "write", command))
        for topic in (
            entities["image"]["image_topic"],
            entities["switch"]["state_topic"],
            entities["binary_sensor"]["state_topic"],
        ):
            # The camera publishes these and Home Assistant reads them.
            self.assertTrue(acl_allows(rules, camera, "write", topic), topic)
            self.assertFalse(acl_allows(rules, camera, "read", topic), topic)
            self.assertTrue(acl_allows(rules, home_assistant, "read", topic), topic)
        # Frames are 640 by 360 and about 25 KB, far below the packet limit.
        self.assertIn("max_packet_size 524288", broker["data"]["mosquitto.conf"])

    def test_live_frames_are_not_recorded(self):
        configuration = self.front_door_configuration()
        # The state of an image entity is the time of its last update, so a frame
        # twice a second would be a database row each; the picture itself is never
        # stored. Only the live image is excluded.
        self.assertEqual(
            configuration["recorder"],
            {"exclude": {"entities": ["image.front_door_live"]}},
        )

    def test_live_frames_never_reach_the_archive_or_the_notification(self):
        configuration = self.front_door_configuration()
        live = ("front_door_live", "front-door-camera/live", "camera_online")
        for automation in configuration["automation front_door"]:
            text = json.dumps(automation)
            for name in live:
                self.assertNotIn(name, text)
        # The archive and the notification react to Motion alone and wait for the
        # snapshot entity, so a frame changes neither their trigger nor their picture.
        for automation_id in (
            "front_door_person_detection",
            "front_door_snapshot_archive",
        ):
            self.assertEqual(
                [
                    item["entity_id"]
                    for item in self.front_door_automation(automation_id)["triggers"]
                ],
                ["binary_sensor.front_door_camera_motion"],
            )
        # Nothing else saves a picture: the live image is not in a service call, and
        # the only file writer is the archive's image.snapshot of the snapshot image.
        text = json.dumps(configuration["automation front_door"])
        self.assertEqual(text.count("image.snapshot"), 1)
        self.assertEqual(
            self.front_door_automation("front_door_snapshot_archive")["actions"][2][
                "then"
            ][0]["target"],
            {"entity_id": "image.front_door_camera_snapshot"},
        )
        self.assertEqual(
            set(configuration["shell_command"]),
            {
                "front_door_snapshot_cleanup",
                "front_door_person_detect",
                "front_door_snapshot_set_aside",
            },
        )

    def test_live_tab_drives_only_entities_that_the_package_declares(self):
        configuration = self.front_door_configuration()
        entities = self.live_view_entities()
        live = configuration["panel_custom"][0]["config"]["live"]
        declared = {
            item["unique_id"]
            for domain in configuration["mqtt"].values()
            for item in domain
        }
        self.assertLessEqual(
            {item["unique_id"] for item in entities.values()}, declared
        )
        # The tab never uses the snapshot entity, which the notification and the archive
        # follow, so a live frame can never be sent to the phone or saved.
        self.assertNotIn("image.front_door_camera_snapshot", json.dumps(live))
        source = self.card_source()
        self.assertNotIn("image.front_door_camera_snapshot", source)
        # It changes nothing but the live-view switch, through the two switch services.
        self.assertEqual(
            set(re.findall(r'callService\("([a-z_]+)", service', source)), {"switch"}
        )
        self.assertEqual(
            set(re.findall(r'_liveCommand\("([a-z_]+)"\)', source)),
            {"turn_on", "turn_off"},
        )

    def test_platform_configuration_only_loads_the_content_directory(self):
        main = self.main_configuration()
        # The platform owns plumbing: the URLs, the media folder, the HTTP server and
        # the files that the UI edits. Cameras, automations and panels are packages.
        self.assertEqual(
            set(main),
            {
                "default_config",
                "homeassistant",
                "http",
                "automation ui",
                "script",
                "scene",
            },
        )
        self.assertEqual(main["homeassistant"]["packages"], "packages")
        packages = self.packages()
        self.assertEqual(set(packages), {"front_door", "moonlight_console"})
        self.assertEqual(
            set(packages["moonlight_console"]),
            {"input_boolean", "automation moonlight_console"},
        )
        self.assertEqual(
            set(packages["front_door"]),
            {
                "panel_custom",
                "mqtt",
                "recorder",
                "shell_command",
                "template",
                "automation front_door",
            },
        )
        # A package cannot hold `homeassistant`, so the media folder stays in the
        # main file; the package only refers to it.
        self.assertEqual(
            main["homeassistant"]["media_dirs"],
            {"front_door": "/config/media/front-door"},
        )

    def test_config_directory_mirrors_config_and_every_file_is_delivered(self):
        directory = ROOT / "apps/home-assistant"
        kustomization = self.yaml_json((directory / "kustomization.yaml").read_text())
        # The start script of the person detector is for another container.
        generators = [
            item
            for item in kustomization["configMapGenerator"]
            if item["name"] != "person-detector-config"
        ]
        listed = {file for item in generators for file in item["files"]}
        on_disk = {
            str(path.relative_to(directory))
            for path in (directory / "config").rglob("*")
            if path.is_file() and path.name != "README.md"
        }
        # A file that no generator lists would silently never reach the pod.
        self.assertEqual(listed, on_disk)
        deployment = next(
            item
            for item in self.rendered("apps-home-assistant.yaml")
            if item["kind"] == "Deployment"
        )
        pod = deployment["spec"]["template"]["spec"]
        mounts = {
            item["name"]: item["mountPath"]
            for item in pod["containers"][0]["volumeMounts"]
        }
        volumes = {item["name"]: item for item in pod["volumes"]}
        for generator in generators:
            folders = {str(Path(file).parent) for file in generator["files"]}
            self.assertEqual(len(folders), 1, "one ConfigMap per folder")
            folder = folders.pop()
            self.assertTrue(folder.startswith("config/"))
            volume = next(
                name
                for name, item in volumes.items()
                if re.fullmatch(
                    generator["name"] + r"-[0-9a-z]+",
                    item.get("configMap", {}).get("name", ""),
                )
            )
            # The folder is mounted at the same path under /config, read-only.
            self.assertEqual(
                mounts[volume], "/config/" + folder.removeprefix("config/")
            )

    def moonlight_console(self) -> dict[str, Any]:
        (automation,) = self.packages()["moonlight_console"][
            "automation moonlight_console"
        ]
        return automation

    def test_moonlight_console_webhook_id_comes_only_from_the_secret(self):
        text = self.config_map("home-assistant-packages")["data"][
            "moonlight_console.yaml"
        ]
        # The ID is read from the environment; the default in git is public, so it is
        # shorter than a real ID and the condition rejects it.
        (line,) = [item for item in text.splitlines() if "webhook_id:" in item]
        match = re.fullmatch(
            r" +webhook_id: !env_var MOONLIGHT_CONSOLE_WEBHOOK_ID (\S+)", line
        )
        self.assertIsNotNone(match)
        assert match is not None
        self.assertLess(len(match.group(1)), 32)
        automation = self.moonlight_console()
        self.assertEqual(
            automation["conditions"],
            [
                {
                    "condition": "template",
                    "value_template": "{{ trigger.webhook_id | length >= 32 }}",
                }
            ],
        )
        (trigger,) = automation["triggers"]
        self.assertEqual(
            {key: value for key, value in trigger.items() if key != "webhook_id"},
            {"trigger": "webhook", "allowed_methods": ["POST"], "local_only": True},
        )
        deployment = next(
            item
            for item in self.rendered("apps-home-assistant.yaml")
            if item["kind"] == "Deployment"
        )
        container = deployment["spec"]["template"]["spec"]["containers"][0]
        (variable,) = [
            item
            for item in container["env"]
            if item["name"] == "MOONLIGHT_CONSOLE_WEBHOOK_ID"
        ]
        # Optional, so Home Assistant starts before the SealedSecret exists.
        self.assertEqual(
            variable["valueFrom"],
            {
                "secretKeyRef": {
                    "name": "home-assistant-webhooks",
                    "key": "moonlight-console",
                    "optional": True,
                }
            },
        )

    def test_moonlight_console_wakes_the_pc_and_switches_the_tv_input(self):
        automation = self.moonlight_console()
        # A sleep stops a wake that is still waiting for the TV.
        self.assertEqual(automation["mode"], "restart")
        variables = automation["variables"]
        self.assertEqual(variables["tv"], "media_player.lg_c4")
        self.assertEqual(variables["pc_wake_button"], "button.windowspc_01_wake_on_lan")
        (action,) = automation["actions"]
        wake, _ = action["choose"]
        self.assertEqual(wake["conditions"], "{{ event == 'wake' }}")
        press, wait, *rest = wake["sequence"]
        # The PC first, and a missing button never stops the TV switch.
        self.assertEqual(press["action"], "button.press")
        self.assertEqual(press["target"], {"entity_id": "{{ pc_wake_button }}"})
        self.assertTrue(press["continue_on_error"])
        self.assertIn("states(tv)", wait["wait_template"])
        self.assertIn("media_player.select_source", json.dumps(rest))
        # The button holds the MAC and address, so the package names neither.
        self.assertNotIn("wake_on_lan.send_magic_packet", json.dumps(automation))
        # Home Assistant never turns the TV on itself: the client's broadcast does.
        self.assertNotIn("media_player.turn_on", json.dumps(automation))

    def test_moonlight_console_turns_off_only_the_tv_on_its_input_when_enabled(self):
        package = self.packages()["moonlight_console"]
        option = package["input_boolean"]["moonlight_console_tv_off_on_sleep"]
        # No `initial`: the UI choice survives a restart, and it starts off.
        self.assertNotIn("initial", option)
        (action,) = self.moonlight_console()["actions"]
        _, sleep = action["choose"]
        self.assertEqual(sleep["conditions"], "{{ event == 'sleep' }}")
        tv_step, _ = sleep["sequence"]
        self.assertEqual(
            tv_step["if"],
            [
                {
                    "condition": "state",
                    "entity_id": "input_boolean.moonlight_console_tv_off_on_sleep",
                    "state": "on",
                },
                "{{ states(tv) not in ['off', 'unavailable', 'unknown'] }}",
                "{{ state_attr(tv, 'source') == tv_source }}",
            ],
        )
        # A TV that does not answer does not stop the PC step.
        self.assertEqual(
            tv_step["then"],
            [
                {
                    "action": "media_player.turn_off",
                    "target": {"entity_id": "{{ tv }}"},
                    "continue_on_error": True,
                }
            ],
        )
        # The sleep branch never wakes the PC.
        self.assertNotIn("pc_wake_button", json.dumps(sleep))

    def test_moonlight_console_puts_only_an_unused_pc_to_sleep_when_enabled(self):
        package = self.packages()["moonlight_console"]
        option = package["input_boolean"]["moonlight_console_pc_sleep_on_sleep"]
        self.assertNotIn("initial", option)
        automation = self.moonlight_console()
        variables = automation["variables"]
        # Windows and Bazzite, which the PC boots one at a time.
        self.assertEqual(
            variables["pc_agents"],
            [
                {
                    "name": "HASS.Agent",
                    "sleep_button": "button.windowspc_01_sleep",
                    "last_active": "sensor.windowspc_01_lastactive",
                },
                {
                    "name": "the Bazzite sleep service",
                    "sleep_button": "button.mqtt_bazzite_sleep",
                    "last_active": "sensor.mqtt_bazzite_lastactive",
                },
            ],
        )
        self.assertEqual(variables["pc_sleep_delay_sec"], 15)
        self.assertEqual(variables["pc_input_grace_sec"], 5)
        # The wait must outlast the grace and one 10 s report of the agent's sensor.
        self.assertGreaterEqual(
            variables["pc_sleep_delay_sec"], variables["pc_input_grace_sec"] + 10
        )
        # Taken when the call arrives, before any delay.
        self.assertEqual(variables["slept_at"], "{{ now().isoformat() }}")
        (action,) = automation["actions"]
        _, sleep = action["choose"]
        _, pc_step = sleep["sequence"]
        self.assertEqual(
            pc_step["if"],
            [
                {
                    "condition": "state",
                    "entity_id": "input_boolean.moonlight_console_pc_sleep_on_sleep",
                    "state": "on",
                }
            ],
        )
        # The delay comes first: a wake within it restarts the automation, so the PC
        # is never put to sleep under a client that came back.
        delay, decide = pc_step["then"]
        self.assertEqual(automation["mode"], "restart")
        self.assertEqual(delay, {"delay": {"seconds": "{{ pc_sleep_delay_sec }}"}})
        # Neither agent reporting only logs; nothing in the sleep branch stops early.
        self.assertIn("reject('none') | list | count == 0", decide["if"])
        self.assertNotIn("button.press", json.dumps(decide["then"]))
        self.assertNotIn('"stop"', json.dumps(sleep))
        (each,) = decide["else"]
        self.assertEqual(each["repeat"]["for_each"], "{{ pc_agents }}")
        check, press, log = each["repeat"]["sequence"]
        template = check["variables"]["pc_state"]
        self.assertIn("states(repeat.item.last_active)", template)
        self.assertIn("as_datetime(none)", template)
        self.assertIn("as_datetime(slept_at) + grace", template)
        self.assertEqual(press["if"], "{{ pc_state == 'idle' }}")
        # A failed press of one agent does not skip the other.
        self.assertEqual(
            press["then"],
            [
                {
                    "action": "button.press",
                    "target": {"entity_id": "{{ repeat.item.sleep_button }}"},
                    "continue_on_error": True,
                }
            ],
        )
        self.assertNotIn("else", press)
        self.assertEqual(log["if"], "{{ pc_state == 'used' }}")
        self.assertNotIn("button.press", json.dumps(log))
        # Nothing else in the package touches the PC's agents.
        self.assertEqual(json.dumps(automation).count("sleep_button }}"), 1)
