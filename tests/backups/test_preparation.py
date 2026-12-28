import json
import os
import shlex
import subprocess
import tarfile
from pathlib import Path

from .support import DATABASES, PvcBackupTestCase


class PvcStreamTests(PvcBackupTestCase):
    def stream(
        self, namespace: str, staging: Path
    ) -> tuple[subprocess.CompletedProcess[bytes], list[str]]:
        """Run the backup command with a `sleep` that only records its argument."""
        commands, waits = staging / "bin", staging / "waits"
        commands.mkdir()
        sleep = commands / "sleep"
        sleep.write_text(f"#!/bin/sh\necho \"$1\" >> '{waits}'\n")
        sleep.chmod(0o700)
        command = self.prebackups[namespace]["spec"]["backupCommand"]
        result = subprocess.run(
            shlex.split(command.replace("/staging", str(staging))),
            env=os.environ | {"PATH": f"{commands}{os.pathsep}{os.environ['PATH']}"},
            capture_output=True,
            timeout=30,
        )
        return result, waits.read_text().split() if waits.exists() else []

    def test_stream_stays_open_after_the_whole_archive_was_written(self):
        content = bytes(range(256)) * 4096
        for namespace in self.prebackups:
            with self.subTest(namespace=namespace):
                staging = self.root / namespace
                staging.mkdir()
                self.archive_path(namespace, staging).write_bytes(content)
                result, waits = self.stream(namespace, staging)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, content)
                self.assertEqual(waits, ["60"])

    def test_unreadable_archive_fails_the_backup(self):
        for namespace in self.prebackups:
            with self.subTest(namespace=namespace):
                staging = self.root / namespace
                staging.mkdir()
                result, waits = self.stream(namespace, staging)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(waits, [])


class PvcPreparationTests(PvcBackupTestCase):
    def test_missing_database_fails_before_producing_an_archive(self):
        source, staging = self.source("n8n")
        result = self.prepare("n8n", source, staging)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.archive_path("n8n", staging).exists())

    def test_corrupt_database_fails_before_producing_an_archive(self):
        source, staging = self.source("monitoring")
        (source / DATABASES["monitoring"][0]).write_bytes(b"not a SQLite database\n")
        result = self.prepare("monitoring", source, staging)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.archive_path("monitoring", staging).exists())

    def test_missing_or_corrupt_zigbee_database_fails_before_producing_an_archive(self):
        for state in ("missing", "corrupt"):
            with self.subTest(state=state):
                source, staging = (
                    self.root / state / "source",
                    self.root / state / "staging",
                )
                source.mkdir(parents=True)
                staging.mkdir()
                self.open_wal("home-assistant_v2.db", source)
                if state == "corrupt":
                    (source / "zigbee.db").write_bytes(b"not a SQLite database\n")
                result = self.prepare("home-assistant", source, staging)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.archive_path("home-assistant", staging).exists())

    def test_archive_contains_prepared_database_without_live_wal_or_application_logs(
        self,
    ):
        source, staging = self.source("home-assistant")
        for name in DATABASES["home-assistant"]:
            self.open_wal(name, source)
        (source / "home-assistant.log").write_text("excluded log fixture\n")
        (source / "home-assistant.log.1").write_text("excluded rotated log fixture\n")
        (source / "media/front-door").mkdir(parents=True)
        (source / "media/front-door/2026-11-20_18-24-14.jpg").write_bytes(b"jpeg")
        (source / "media/other.txt").write_text("kept media fixture\n")
        result = self.prepare("home-assistant", source, staging)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with tarfile.open(self.archive_path("home-assistant", staging)) as bundle:
            names = {name.removeprefix("./") for name in bundle.getnames()}
        self.assertEqual(names, {*DATABASES["home-assistant"], "files.tar"})
        with tarfile.open(staging / "files.tar") as files:
            names = {name.removeprefix("./") for name in files.getnames()}
        self.assertIn(".storage/settings.json", names)
        self.assertFalse(
            {
                name + suffix
                for name in DATABASES["home-assistant"]
                for suffix in ("", "-wal", "-shm")
            }
            & names
        )
        self.assertFalse({"home-assistant.log", "home-assistant.log.1"} & names)
        self.assertIn("media/other.txt", names)
        self.assertFalse(any(name.startswith("media/front-door") for name in names))

    def test_crafty_copy_excludes_disposable_stats_and_the_runtime_lock(self):
        source, staging = self.source("crafty-controller")
        self.open_wal(DATABASES["crafty-controller"][0], source)
        (source / "db/servers/example").mkdir(parents=True)
        (source / "db/servers/example/crafty_server_stats.sqlite").write_bytes(
            b"live stats fixture"
        )
        (source / "session.lock").write_text("runtime lock fixture")
        prepared = self.prepare("crafty-controller", source, staging)
        self.assertEqual(prepared.returncode, 0, prepared.stdout + prepared.stderr)
        with tarfile.open(staging / "files.tar") as files:
            names = {name.removeprefix("./") for name in files.getnames()}
        self.assertNotIn("session.lock", names)
        self.assertFalse(any(name.startswith("db/servers") for name in names))
        self.assertFalse(
            {"db/crafty.sqlite" + suffix for suffix in ("", "-wal", "-shm")} & names
        )

    def test_crafty_preparation_mounts_only_panel_configuration_and_keeps_four_weekly_copies(
        self,
    ):
        spec = self.prebackups["crafty-controller"]["spec"]["pod"]["spec"]
        source = next(
            volume for volume in spec["volumes"] if "persistentVolumeClaim" in volume
        )
        self.assertEqual(
            source["persistentVolumeClaim"]["claimName"], "crafty-data-nvme"
        )
        mount = next(
            mount
            for mount in spec["initContainers"][0]["volumeMounts"]
            if mount["name"] == source["name"]
        )
        self.assertEqual(mount["subPath"], "app-config")
        schedule = next(
            item["spec"]
            for item in self.resources
            if item["kind"] == "Schedule"
            and item["metadata"]["namespace"] == "crafty-controller"
        )
        self.assertEqual(schedule["backup"]["schedule"], "0 3 * * 1")
        self.assertEqual(
            schedule["prune"]["retention"],
            {
                "keepDaily": 1,
                "keepWeekly": 4,
                "hostnames": ["crafty-controller"],
                "tags": ["homelab"],
            },
        )

    def test_preparation_is_tokenless_and_only_init_containers_can_access_live_pvcs(
        self,
    ):
        for namespace in DATABASES:
            with self.subTest(namespace=namespace):
                spec = self.prebackups[namespace]["spec"]["pod"]["spec"]
                self.assertFalse(spec["automountServiceAccountToken"])
                self.assertNotIn("fsGroup", spec["securityContext"])
                self.assertFalse(spec.get("hostNetwork", False))
                self.assertFalse(spec.get("hostPID", False))
                self.assertEqual(len(spec["initContainers"]), 1)
                self.assertEqual(len(spec["containers"]), 1)
                live = next(
                    volume
                    for volume in spec["volumes"]
                    if "persistentVolumeClaim" in volume
                )
                self.assertTrue(live["persistentVolumeClaim"]["readOnly"])
                init_mount = next(
                    mount
                    for mount in spec["initContainers"][0]["volumeMounts"]
                    if mount["name"] == live["name"]
                )
                self.assertTrue(init_mount["readOnly"])
                main_mounts = spec["containers"][0]["volumeMounts"]
                self.assertNotIn(live["name"], {mount["name"] for mount in main_mounts})
                self.assertTrue(all(mount["readOnly"] for mount in main_mounts))
                self.assertNotIn("KUBECONFIG", json.dumps(spec))
