import json
import time
from datetime import timedelta
from urllib.request import Request, urlopen

import yaml

from .support import LOGGING, LoggingTestCase

RUNNER = "github-runner.service"
SYSTEMD = "init.scope"
LISTENING = "2026-12-24 17:51:41Z: Listening for Jobs"
STOPPED = "github-runner.service: Deactivated successfully."
BRIEF_ERROR = (
    "2026-12-24 18:00:00Z: Runner connect error: timeout. Retrying until reconnected."
)
EXITED = "Runner listener exited with error code null"
JOB = "2026-12-24 18:05:00Z: Running job: Terraform plan / unifi"


class RunnerAlertTests(LoggingTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rule = yaml.safe_load((LOGGING / "runner-rules.yaml").read_text())[
            "groups"
        ][0]["rules"][0]

    def journal(self, node: str, service: str, message: str, age: timedelta) -> None:
        stamp = str(time.time_ns() - int(age.total_seconds() * 1e9))
        stream = {"node": node, "source": "journal", "service_name": service}
        request = Request(
            self.url + "/loki/api/v1/push",
            data=json.dumps(
                {"streams": [{"stream": stream, "values": [[stamp, message]]}]}
            ).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=10) as response:
            self.assertEqual(response.status, 204)

    def offline(self, node: str) -> bool:
        return bool(self.query(self.rule["expr"].replace("houston-01", node)))

    def test_clean_exit_alerts_until_the_runner_listens_again(self):
        node = "deprecated-runner"
        self.journal(node, RUNNER, LISTENING, timedelta(minutes=9))
        self.assertFalse(self.offline(node))
        self.journal(node, SYSTEMD, STOPPED, timedelta(minutes=8))
        self.assertTrue(self.offline(node))
        self.journal(node, RUNNER, LISTENING, timedelta(minutes=7))
        self.assertFalse(self.offline(node))

    def test_failed_unit_alerts(self):
        node = "failed-runner"
        self.journal(node, RUNNER, LISTENING, timedelta(minutes=9))
        self.journal(
            node,
            SYSTEMD,
            "github-runner.service: Failed with result 'exit-code'.",
            timedelta(minutes=8),
        )
        self.assertTrue(self.offline(node))

    def test_crashing_listener_alerts_while_the_service_keeps_running(self):
        node = "crashing-runner"
        self.journal(node, RUNNER, LISTENING, timedelta(minutes=9))
        self.journal(node, RUNNER, EXITED, timedelta(minutes=8))
        self.assertTrue(self.offline(node))
        self.journal(node, RUNNER, JOB, timedelta(minutes=7))
        self.assertFalse(self.offline(node))

    def test_brief_connection_error_does_not_alert(self):
        node = "flaky-runner"
        self.journal(node, RUNNER, LISTENING, timedelta(minutes=9))
        self.journal(node, RUNNER, BRIEF_ERROR, timedelta(minutes=8))
        self.assertFalse(self.offline(node))

    def test_one_missed_daily_session_is_tolerated_but_two_days_are_not(self):
        self.journal("daily-runner", RUNNER, LISTENING, timedelta(hours=47))
        self.assertFalse(self.offline("daily-runner"))
        self.journal("silent-runner", RUNNER, LISTENING, timedelta(hours=49))
        self.assertTrue(self.offline("silent-runner"))

    def test_other_units_and_hosts_do_not_change_the_result(self):
        node = "busy-runner"
        self.journal(node, RUNNER, LISTENING, timedelta(minutes=9))
        self.journal(
            node,
            SYSTEMD,
            "talos-etcd-backup.service: Deactivated successfully.",
            timedelta(minutes=8),
        )
        self.journal("other-runner", SYSTEMD, STOPPED, timedelta(minutes=7))
        self.assertFalse(self.offline(node))
        self.assertTrue(self.offline("missing-runner"))

    def test_the_rule_is_mounted_for_loki(self):
        config = next(
            item["data"]
            for item in self.resources
            if item["kind"] == "ConfigMap"
            and item["metadata"]["name"] == "minecraft-log-rules"
        )
        group = yaml.safe_load(config["actions-runner.yaml"])["groups"][0]
        self.assertEqual(group["rules"], [self.rule])
