"""Check parallel CI setup, test discovery and failure reporting."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


class ParallelTestTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="homelab-ci-tests-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        shutil.copyfile(ROOT / "Makefile", self.root / "Makefile")
        self.modules = {
            "tests.a.test_failure",
            "tests.b.test_second",
            "tests.c.nested.test_third",
            "tests.d.test_fourth",
            "tests.e.test_fifth",
            "tests.test_root",
        }
        for module in self.modules:
            path = self.root / (module.replace(".", "/") + ".py")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        (self.root / "tests/b/support.py").touch()
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        uv = bin_dir / "uv"
        uv.write_text(
            f"#!{sys.executable}\n"
            + textwrap.dedent("""\
                import os, sys
                from pathlib import Path
                module = sys.argv[-2]
                with Path("executed").open("a") as log:
                    log.write(module + "\\n")
                sys.exit(42 if module == os.environ.get("TEST_FAIL_MODULE") else 0)
                """)
        )
        uv.chmod(0o755)
        self.environment = os.environ | {
            "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"]
        }

    def run_suite(self, failing_module: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "make",
                "--no-print-directory",
                "-o",
                "validate-gateway-api",
                "-o",
                "validate-metallb",
                "-o",
                "validate-envoy-gateway",
                "validate-workflows",
            ],
            cwd=self.root,
            env=self.environment | {"TEST_FAIL_MODULE": failing_module},
            capture_output=True,
            text=True,
            timeout=15,
        )

    def assert_all_modules_executed_once(self):
        executed = (self.root / "executed").read_text().splitlines()
        self.assertEqual(set(executed), self.modules)
        self.assertEqual(len(executed), len(self.modules))

    def test_all_modules_including_nested_and_root_tests_are_executed(self):
        result = self.run_suite()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_all_modules_executed_once()

    def test_a_failure_blocks_validation_without_skipping_other_modules(self):
        result = self.run_suite("tests.a.test_failure")
        self.assertNotEqual(result.returncode, 0)
        self.assert_all_modules_executed_once()


class ToolInstallationTests(unittest.TestCase):
    def setUp(self):
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/validate.yaml").read_text()
        )
        self.script = next(
            step["run"]
            for step in workflow["jobs"]["validate"]["steps"]
            if step["name"] == "Install validation tools"
        )

    def install(
        self, failing_tool: str = ""
    ) -> tuple[subprocess.CompletedProcess[str], list[str]]:
        with tempfile.TemporaryDirectory(prefix="homelab-ci-install-") as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            for name in ("aqua", "pipx", "sudo"):
                tool = bin_dir / name
                tool.write_text(
                    f"#!{sys.executable}\n"
                    + textwrap.dedent("""\
                        import os, sys, time
                        from pathlib import Path
                        name = Path(sys.argv[0]).name
                        if name == "aqua":
                            assert os.environ.get("GITHUB_TOKEN") == "ci-fixture-token"
                        else:
                            assert "GITHUB_TOKEN" not in os.environ
                        tool = {"aqua": "aqua", "pipx": "yamllint"}.get(name)
                        if name == "sudo":
                            tool = "sqlite-update" if "update" in sys.argv else "sqlite-install"
                        Path(tool + ".started").touch()
                        with Path("executed").open("a") as log:
                            log.write(tool + "\\n")
                        if tool != "sqlite-install":
                            deadline = time.monotonic() + 5
                            while not all(Path(t + ".started").exists()
                                          for t in ("aqua", "yamllint", "sqlite-update")):
                                if time.monotonic() >= deadline:
                                    sys.exit("Installers did not start concurrently")
                                time.sleep(0.01)
                        sys.exit(42 if tool == os.environ.get("TEST_FAIL_TOOL") else 0)
                        """)
                )
                tool.chmod(0o755)
            result = subprocess.run(
                ["bash", "-e", "-o", "pipefail", "-c", self.script],
                cwd=root,
                env=os.environ
                | {
                    "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
                    "TEST_FAIL_TOOL": failing_tool,
                    "GITHUB_TOKEN": "ci-fixture-token",
                },
                capture_output=True,
                text=True,
                timeout=15,
            )
            return result, (root / "executed").read_text().splitlines()

    def test_all_installers_start_together_and_complete_before_validation(self):
        result, executed = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertCountEqual(
            executed, ["aqua", "yamllint", "sqlite-update", "sqlite-install"]
        )
        self.assertLess(
            executed.index("sqlite-update"), executed.index("sqlite-install")
        )

    def test_any_installer_failure_blocks_validation(self):
        for tool in ("aqua", "yamllint", "sqlite-update", "sqlite-install"):
            with self.subTest(tool=tool):
                result, executed = self.install(tool)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue({"aqua", "yamllint", "sqlite-update"} <= set(executed))
                self.assertEqual("sqlite-install" in executed, tool != "sqlite-update")


class ImageScanTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="homelab-image-scan-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        shutil.copyfile(ROOT / "Makefile", self.root / "Makefile")
        inventory = self.root / ".cache/image-scan/images.txt"
        inventory.parent.mkdir(parents=True)
        inventory.write_text("first\nsecond\nthird\n")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        trivy = self.bin / "trivy"
        trivy.write_text(
            f"#!{sys.executable}\n"
            + textwrap.dedent("""\
                import json, os, sys
                from pathlib import Path
                command, target = sys.argv[1], sys.argv[-1]
                if command == "image":
                    with Path("scans").open("a") as log:
                        log.write(target + "\\n")
                    attempts = Path("scans").read_text().splitlines().count(target)
                    if attempts <= json.loads(os.environ["FAILURES"]).get(target, 0):
                        sys.exit(1)
                    output = sys.argv[sys.argv.index("--output") + 1]
                    Path(output).write_text(target)
                elif "--exit-code" in sys.argv:
                    sys.exit(Path(target).read_text() == os.environ["CRITICAL"])
                """)
        )
        trivy.chmod(0o755)

    def scan(
        self, failures: dict[str, int], critical: str = "", window: int = 900
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "make",
                "--old-file=image-inventory",
                "scan-images",
                "IMAGE_SCAN_RETRY_DELAYS=0 0",
                f"IMAGE_SCAN_RETRY_WINDOW={window}",
            ],
            cwd=self.root,
            env=os.environ
            | {
                "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
                "FAILURES": json.dumps(failures),
                "CRITICAL": critical,
            },
            capture_output=True,
            text=True,
            timeout=30,
        )

    def scans(self) -> list[str]:
        return (self.root / "scans").read_text().splitlines()

    def test_a_brief_registry_failure_is_retried(self):
        result = self.scan({"second": 2})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.scans(), ["first", "second", "second", "second", "third"])
        self.assertNotIn("Scan failed", result.stderr)

    def test_an_image_that_never_scans_fails_after_the_others_are_scanned(self):
        result = self.scan({"second": 99})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.scans(), ["first", "second", "second", "second", "third"])
        self.assertIn("Scan failed: second", result.stderr)

    def test_every_image_is_attempted_once_the_retry_window_has_passed(self):
        result = self.scan({"first": 1, "second": 1}, window=0)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.scans(), ["first", "second", "third"])
        self.assertIn("Scan failed: first", result.stderr)

    def test_critical_findings_fail_without_a_retry(self):
        result = self.scan({}, critical="second")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.scans(), ["first", "second", "third"])


class ValidationDownloadTests(unittest.TestCase):
    """Downloads are retried, checked on every use, and never become a skip."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="homelab-ci-downloads-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.script = self.root / "scripts/validation-downloads.sh"
        self.script.parent.mkdir()
        shutil.copy(ROOT / "scripts/validation-downloads.sh", self.script)
        (self.root / "crds").mkdir()
        (self.root / "crds/kustomization.yaml").write_text("resources: [v1]\n")
        (self.root / "tmp").mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.environment = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("GIT_")
        } | {
            "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
            "TMPDIR": str(self.root / "tmp"),
            "VALIDATION_RETRY_DELAYS": "0 0",
        }
        self.git = shutil.which("git")
        # Both stubs count downloads and fail the first TEST_FAILURES of them.
        self.stub(
            "kustomize",
            """
            if sys.argv[1] == "version":
                sys.exit(print("v5"))
            output = Path(sys.argv[sys.argv.index("--output") + 1])
            output.write_text("incomplete")
            if "TEST_HANG" in os.environ:
                try:
                    attempt()
                except SystemExit:
                    time.sleep(60)
            else:
                attempt()
            output.write_text(Path("crds/kustomization.yaml").read_text())
            """,
        )
        self.stub(
            "git",
            f"""
            if "fetch" in sys.argv:
                attempt()
            os.execv({self.git!r}, ["git", *sys.argv[1:]])
            """,
        )

    def stub(self, name: str, body: str):
        tool = self.bin / name
        tool.write_text(
            f"#!{sys.executable}\n"
            + textwrap.dedent("""\
                import json, os, sys, time
                from pathlib import Path

                def attempt():
                    log = Path("downloads")
                    with log.open("a") as file:
                        file.write("x")
                    if len(log.read_text()) <= int(os.environ["TEST_FAILURES"]):
                        sys.exit("503 Service Unavailable")
                """)
            + textwrap.dedent(body)
        )
        tool.chmod(0o755)

    def run_command(
        self, *command: str, failures: int = 0, **environment: str
    ) -> subprocess.CompletedProcess[str]:
        """Run with a fresh download count, kept in self.downloads."""
        log = self.root / "downloads"
        log.write_text("")
        result = subprocess.run(
            command,
            cwd=self.root,
            env=self.environment | {"TEST_FAILURES": str(failures)} | environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.downloads = len(log.read_text())
        return result

    def download(
        self, *arguments: str, failures: int = 0, **environment: str
    ) -> subprocess.CompletedProcess[str]:
        return self.run_command(
            str(self.script), *arguments, failures=failures, **environment
        )

    def path(self, result: subprocess.CompletedProcess[str]) -> Path:
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.root / result.stdout.strip()

    def upstream(self, directory: Path) -> str:
        """Point the script at a local schema repository and return its commit."""
        schemas = directory / "master-standalone-strict"
        schemas.mkdir(parents=True)
        (schemas / "pod-v1.json").write_text("{}")
        (schemas / "secret-v1.json").write_text("{}")
        (directory / "unrelated").touch()
        commit = ""
        for arguments in (
            ["init", "--quiet"],
            ["config", "uploadpack.allowFilter", "true"],
            ["config", "commit.gpgsign", "false"],
            ["config", "user.name", "test"],
            ["config", "user.email", "test@example.com"],
            ["add", "."],
            ["commit", "--quiet", "--message", "schemas"],
            ["rev-parse", "HEAD"],
        ):
            assert self.git
            commit = subprocess.run(
                [self.git, *arguments],
                cwd=directory,
                env=self.environment,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
        self.pin("REPOSITORY", f"file://{directory}")
        self.pin("COMMIT", commit)
        return commit

    def pin(self, name: str, value: str):
        text, count = re.subn(
            rf"(?m)^SCHEMAS_{name}=.*",
            f"SCHEMAS_{name}={value}",
            self.script.read_text(),
        )
        self.assertEqual(count, 1)
        self.script.write_text(text)

    def test_crds_survive_a_brief_outage_and_are_downloaded_once(self):
        first = self.download("crds", "crds", failures=2)
        self.assertEqual(self.path(first).read_text(), "resources: [v1]\n")
        self.assertEqual(self.downloads, 3)

        again = self.download("crds", "crds", failures=99)
        self.assertEqual(self.path(again), self.path(first))
        self.assertEqual(self.downloads, 0)

    def test_a_stalled_crd_download_is_stopped_and_retried(self):
        result = self.download(
            "crds", "crds", failures=1, TEST_HANG="1", VALIDATION_BUILD_TIMEOUT="1"
        )
        self.assertEqual(self.path(result).read_text(), "resources: [v1]\n")
        self.assertEqual(self.downloads, 2)

    def test_changed_crds_are_downloaded_again(self):
        self.path(self.download("crds", "crds"))
        (self.root / "crds/kustomization.yaml").write_text("resources: [v2]\n")
        rendered = self.path(self.download("crds", "crds"))
        self.assertEqual(rendered.read_text(), "resources: [v2]\n")

    def test_crds_that_never_download_fail_every_run(self):
        for _ in range(2):
            result = self.download("crds", "crds", failures=99)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertIn("503 Service Unavailable", result.stderr)
            self.assertEqual(self.downloads, 3)

    def test_truncated_crds_are_downloaded_again(self):
        rendered = self.path(self.download("crds", "crds"))
        rendered.write_text("resources:")
        self.assertNotEqual(self.download("crds", "crds", failures=99).returncode, 0)
        self.path(self.download("crds", "crds"))
        self.assertEqual(rendered.read_text(), "resources: [v1]\n")

    def test_schemas_survive_a_brief_outage_and_are_downloaded_once(self):
        self.upstream(self.root / "upstream")
        schemas = self.path(self.download("schemas", failures=2))
        self.assertEqual(self.downloads, 3)
        self.assertEqual(
            sorted(path.name for path in schemas.iterdir()),
            ["pod-v1.json", "secret-v1.json"],
        )
        self.path(self.download("schemas", failures=99))
        self.assertEqual(self.downloads, 0)

    def test_schemas_that_cannot_be_downloaded_fail(self):
        self.upstream(self.root / "upstream")
        result = self.download("schemas", failures=99)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

        self.pin("COMMIT", "0" * 40)
        result = self.download("schemas")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_incomplete_schemas_are_never_used(self):
        self.upstream(self.root / "upstream")
        schemas = self.path(self.download("schemas"))
        record = schemas.with_name("schemas.record")

        def remove_file():
            (schemas / "pod-v1.json").unlink()

        def truncate_file():
            (schemas / "pod-v1.json").write_text("")

        for damage in (remove_file, truncate_file, record.unlink):
            with self.subTest(damage=damage.__name__):
                damage()
                failed = self.download("schemas", failures=99)
                self.assertNotEqual(failed.returncode, 0)
                self.assertEqual(failed.stdout, "")
                self.path(self.download("schemas"))
                self.assertEqual((schemas / "pod-v1.json").read_text(), "{}")

    def test_schemas_do_not_touch_a_repository_from_the_environment(self):
        # Git exports GIT_DIR to hooks and to `git rebase --exec`.
        caller = self.root / "caller"
        shutil.copytree(self.root / "crds", caller / "master-standalone-strict")
        self.upstream(self.root / "upstream")
        assert self.git
        subprocess.run([self.git, "init", "--quiet", str(caller)], check=True)
        config = (caller / ".git/config").read_text()
        self.path(self.download("schemas", GIT_DIR=str(caller / ".git")))
        self.assertEqual((caller / ".git/config").read_text(), config)
        self.assertFalse((caller / ".git/index").exists())

    def make(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        shutil.copy(ROOT / "Makefile", self.root / "Makefile")
        (self.root / ".cache/rendered").mkdir(parents=True, exist_ok=True)
        (self.root / ".cache/rendered/app.yaml").touch()
        for name in ("kubeconform", "kube-linter", "helm", "yq"):
            self.stub(
                name,
                """
                with Path("calls").open("a") as calls:
                    calls.write(json.dumps([Path(sys.argv[0]).name, *sys.argv[1:]]) + "\\n")
                """,
            )
        return self.run_command("make", *arguments)

    def replace_script(self, body: str):
        self.script.write_text(f"#!/bin/sh\n{body}\n")

    def test_kubeconform_reads_only_downloaded_schemas(self):
        independent = [
            argument
            for target in (
                "kustomize",
                "gateway-api",
                "cert-manager",
                "metallb",
                "envoy-gateway",
                "backups",
            )
            for argument in ("-o", f"validate-{target}")
        ]
        self.replace_script("echo stored/schemas")
        result = self.make(*independent, "validate-kubernetes")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.root / "calls"
        command = json.loads(calls.read_text().splitlines()[0])
        self.assertEqual(command[0], "kubeconform")
        self.assertEqual(command.count("-schema-location"), 1)
        self.assertEqual(
            command[command.index("-schema-location") + 1],
            "stored/schemas/{{.ResourceKind}}{{.KindSuffix}}.json",
        )

        calls.unlink()
        self.replace_script("exit 1")
        result = self.make(*independent, "validate-kubernetes")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(calls.exists(), "validation continued without schemas")

    def test_missing_crds_stop_rendering(self):
        # Only the first directory fails, so the loop must not continue.
        self.replace_script(
            'case "$2" in *gateway*) exit 1;; esac; echo crds/kustomization.yaml'
        )
        result = self.make("KUSTOMIZE_DIRS=", "validate-kustomize")
        self.assertNotEqual(result.returncode, 0)
        rendered = self.root / ".cache/rendered"
        self.assertEqual([path.name for path in rendered.glob("*-crds.yaml")], [])

    def test_every_remote_kustomization_is_downloaded_with_retries(self):
        makefile = (ROOT / "Makefile").read_text()
        match = re.search(r"(?m)^REMOTE_CRD_DIRS := (.*)$", makefile)
        assert match
        directories = match[1].split()
        kustomizations = [
            path
            for parent in ("apps", "system")
            for path in (ROOT / parent).glob("*/kustomization.yaml")
        ]
        remote = [
            str(path.parent.relative_to(ROOT))
            for path in kustomizations
            if any(
                "://" in resource
                for resource in yaml.safe_load(path.read_text()).get("resources", [])
            )
        ]
        self.assertCountEqual(directories, remote)

        workflow = (ROOT / ".github/workflows/validate.yaml").read_text()
        for directory in directories:
            with self.subTest(directory=directory):
                # A stored result is identified by kustomization.yaml only.
                kustomization = yaml.safe_load(
                    (ROOT / directory / "kustomization.yaml").read_text()
                )
                self.assertLessEqual(
                    set(kustomization),
                    {
                        "apiVersion",
                        "kind",
                        "resources",
                        "commonAnnotations",
                        "patches",
                    },
                )
                for resource in kustomization["resources"]:
                    self.assertRegex(resource, r"^https://.+/v\d+\.\d+\.\d+/")
                for patch in kustomization.get("patches", []):
                    self.assertNotIn("path", patch)
                self.assertIn(f"'{directory}/kustomization.yaml'", workflow)
