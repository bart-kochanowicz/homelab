"""Check parallel CI setup, test discovery and failure reporting."""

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


class ValidationDownloadTests(unittest.TestCase):
    """Downloads are retried, kept by version, and never replaced by a skip."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="homelab-ci-downloads-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.script = self.root / "scripts/validation-downloads.sh"
        self.script.parent.mkdir()
        shutil.copy(ROOT / "scripts/validation-downloads.sh", self.script)
        (self.root / "crds").mkdir()
        (self.root / "crds/kustomization.yaml").write_text("resources: [v1]\n")
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        kustomize = bin_dir / "kustomize"
        kustomize.write_text(
            f"#!{sys.executable}\n"
            + textwrap.dedent("""\
                import os, sys
                from pathlib import Path
                if sys.argv[1] == "version":
                    sys.exit(print("v5"))
                log = Path("builds")
                with log.open("a") as file:
                    file.write("x")
                output = Path(sys.argv[sys.argv.index("--output") + 1])
                output.write_text("incomplete")
                if len(log.read_text()) <= int(os.environ["TEST_FAILURES"]):
                    sys.exit("503 Service Unavailable")
                output.write_text(Path("crds/kustomization.yaml").read_text())
                """)
        )
        kustomize.chmod(0o755)
        temporary = self.root / "tmp"
        temporary.mkdir()
        self.environment = os.environ | {
            "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
            "TMPDIR": str(temporary),
            "VALIDATION_RETRY_DELAYS": "0 0",
        }

    def download(
        self, *arguments: str, failures: int = 0
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.script), *arguments],
            cwd=self.root,
            env=self.environment | {"TEST_FAILURES": str(failures)},
            capture_output=True,
            text=True,
            timeout=15,
        )

    def builds(self) -> int:
        return len((self.root / "builds").read_text())

    def test_crds_survive_a_brief_outage_and_are_downloaded_once(self):
        result = self.download("crds", "crds", failures=2)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.builds(), 3)
        rendered = self.root / result.stdout.strip()
        self.assertEqual(rendered.read_text(), "resources: [v1]\n")

        again = self.download("crds", "crds", failures=99)
        self.assertEqual((again.returncode, again.stdout), (0, result.stdout))
        self.assertEqual(self.builds(), 3)

    def test_changed_crds_are_downloaded_again(self):
        self.download("crds", "crds")
        (self.root / "crds/kustomization.yaml").write_text("resources: [v2]\n")
        result = self.download("crds", "crds")
        rendered = self.root / result.stdout.strip()
        self.assertEqual(rendered.read_text(), "resources: [v2]\n")

    def test_crds_that_never_download_fail_every_run(self):
        for _ in range(2):
            result = self.download("crds", "crds", failures=99)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertIn("503 Service Unavailable", result.stderr)
        self.assertEqual(self.builds(), 6)

    def test_schemas_come_from_the_pinned_commit_or_fail(self):
        upstream = self.root / "upstream"
        schemas = upstream / "master-standalone-strict"
        schemas.mkdir(parents=True)
        (schemas / "pod-v1.json").write_text("{}")
        (upstream / "unrelated").touch()

        def git(*arguments: str) -> str:
            identity = ("-c", "user.name=test", "-c", "user.email=test@example.com")
            return subprocess.run(
                ["git", "-C", str(upstream), *identity, *arguments],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

        git("init", "--quiet")
        git("config", "uploadpack.allowFilter", "true")
        git("add", ".")
        git("-c", "commit.gpgsign=false", "commit", "--quiet", "--message", "schemas")
        script = re.sub(
            r"(?m)^SCHEMAS_REPOSITORY=.*",
            f"SCHEMAS_REPOSITORY=file://{upstream}",
            self.script.read_text(),
        )

        self.script.write_text(script)
        result = self.download("schemas")
        self.assertNotEqual(result.returncode, 0, "the fixture lacks the real commit")
        self.assertEqual(result.stdout, "")

        commit = git("rev-parse", "HEAD")
        self.script.write_text(
            re.sub(r"(?m)^SCHEMAS_COMMIT=.*", f"SCHEMAS_COMMIT={commit}", script)
        )
        result = self.download("schemas")
        self.assertEqual(result.returncode, 0, result.stderr)
        downloaded = self.root / result.stdout.strip()
        self.assertEqual([p.name for p in downloaded.iterdir()], ["pod-v1.json"])

        upstream.rename(self.root / "unreachable")
        again = self.download("schemas")
        self.assertEqual((again.returncode, again.stdout), (0, result.stdout))

    def test_every_remote_kustomization_is_downloaded_with_retries(self):
        makefile = (ROOT / "Makefile").read_text()
        match = re.search(r"(?m)^REMOTE_CRD_DIRS := (.*)$", makefile)
        assert match
        directories = match[1].split()
        remote = [
            str(path.parent.relative_to(ROOT))
            for path in sorted(ROOT.glob("[as]*/*/kustomization.yaml"))
            if any(
                "://" in resource
                for resource in yaml.safe_load(path.read_text()).get("resources", [])
            )
        ]
        self.assertEqual(sorted(directories), remote)

        workflow = (ROOT / ".github/workflows/validate.yaml").read_text()
        for directory in directories:
            with self.subTest(directory=directory):
                # The cache key covers kustomization.yaml only.
                files = [path.name for path in (ROOT / directory).iterdir()]
                self.assertEqual(files, ["kustomization.yaml"])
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
                self.assertIn(f"'{directory}/**'", workflow)
