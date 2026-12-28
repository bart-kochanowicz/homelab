import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github/workflows/terraform-dispatch.yaml"
)

STAMP = "2026-12-22T18:26:23.5155712Z "
SAVED = STAMP + "Plan saved on Houston; apply requires approval of this exact plan.\n"
CHANGED_LOG = (
    STAMP + "\x1b[1mPlan:\x1b[0m 0 to add, 1 to change, 0 to destroy.\n" + SAVED
)
EMPTY_LOG = (
    STAMP
    + "\x1b[0m\x1b[1m\x1b[32mNo changes.\x1b[0m\x1b[1m "
    + "Your infrastructure matches the configuration.\x1b[0m\n"
    + SAVED
)


class TerraformRunPollingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.functions = re.findall(
            r"          wait_for_run\(\) \{\n(.*?)\n          \}",
            WORKFLOW.read_text(),
            re.DOTALL,
        )
        if len(cls.functions) != 2:
            raise AssertionError("Both plan and apply must have their polling tested.")

    def check_polling(
        self, responses: list[str], succeeds: bool, requests: int
    ) -> None:
        for job, body in zip(("plan", "apply"), self.functions):
            with self.subTest(job=job), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                gh = root / "gh"
                gh.write_text(
                    f"#!{sys.executable}\n"
                    + textwrap.dedent("""\
                    import json, os, sys
                    from pathlib import Path
                    assert sys.argv[1:3] == [
                        "api", "repos/bart-kochanowicz/homelab-automation/actions/runs/123"
                    ], "Only status reads may be retried."
                    counter = Path(os.environ["REQUEST_COUNT"])
                    count = int(counter.read_text()) if counter.exists() else 0
                    counter.write_text(str(count + 1))
                    responses = json.loads(os.environ["RESPONSES"])
                    response = responses[min(count, len(responses) - 1)]
                    if response in ("404", "invalid_json"):
                        print("HTTP 404" if response == "404" else "unexpected end of JSON input",
                              file=sys.stderr)
                        sys.exit(1)
                    print(response)
                """)
                )
                gh.chmod(0o700)
                sleep = root / "sleep"
                sleep.write_text("#!/bin/sh\nexit 0\n")
                sleep.chmod(0o700)
                counter = root / "count"
                env = dict(
                    os.environ,
                    PATH=str(root) + os.pathsep + os.environ["PATH"],
                    REQUEST_COUNT=str(counter),
                    RESPONSES=json.dumps(responses),
                )
                function = (
                    "wait_for_run() {\n"
                    + textwrap.dedent(body)
                    + "\n}\nwait_for_run 123"
                )
                result = subprocess.run(
                    ["bash", "-euo", "pipefail", "-c", function],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode == 0, succeeds, result.stderr)
                self.assertEqual(int(counter.read_text()), requests, result.stderr)

    def test_new_run_404_then_success(self):
        self.check_polling(["404", "pending", "success"], True, 3)

    def test_empty_json_response_then_success(self):
        self.check_polling(["invalid_json", "success"], True, 2)

    def test_persistent_api_error_stops_after_six_reads(self):
        self.check_polling(["404"], False, 6)

    def test_successful_read_resets_error_budget(self):
        self.check_polling(
            ["404"] * 5 + ["pending"] + ["404"] * 5 + ["success"], True, 12
        )

    def test_failed_cancelled_or_timed_out_run_stops_immediately(self):
        for status in ("failure", "cancelled", "timed_out"):
            with self.subTest(status=status):
                self.check_polling([status], False, 1)


class TerraformRootDispatchTests(unittest.TestCase):
    def test_jobs_with_the_dispatch_token_use_a_protected_environment(self):
        jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
        environments = {
            name: job.get("environment")
            for name, job in jobs.items()
            if "AUTOMATION_DISPATCH_TOKEN" in yaml.safe_dump(job)
        }
        self.assertEqual(
            environments, {"plan": "terraform-plan", "apply": "terraform-production"}
        )

    def test_selected_roots_apply_only_their_saved_plans(self):
        workflow = yaml.safe_load(WORKFLOW.read_text())
        for selection, roots in (
            ("crafty", ["crafty"]),
            ("unifi", ["unifi"]),
            ("cloudflare", ["cloudflare"]),
            ("all", ["cloudflare", "unifi", "crafty"]),
        ):
            with (
                self.subTest(selection=selection),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                requests = root / "requests"
                output = root / "outputs"
                gh = root / "gh"
                gh.write_text(
                    f"#!{sys.executable}\n"
                    + textwrap.dedent("""\
                    import json, os, sys
                    from pathlib import Path
                    args = sys.argv[1:]
                    if any(value.endswith("/dispatches") for value in args):
                        fields = dict(args[index + 1].split("=", 1)
                                      for index, value in enumerate(args) if value == "-f")
                        assert fields.pop("ref") == "main"
                        inputs = {key.removeprefix("inputs[").removesuffix("]"): value
                                  for key, value in fields.items()}
                        with Path(os.environ["REQUESTS"]).open("a") as log:
                            log.write(json.dumps(inputs) + "\\n")
                        print({"cloudflare": 101, "unifi": 102, "crafty": 103}[inputs["terraform_root"]])
                    elif any(value.endswith("/git/ref/heads/main") for value in args):
                        print(os.environ["SOURCE_SHA"])
                    elif any("/jobs?" in value for value in args):
                        run = next(value for value in args if "/jobs?" in value)
                        print(run.split("/runs/")[1].split("/")[0])
                    elif any(value.endswith("/logs") for value in args):
                        assert "--allow-escape-sequences" in args
                        print(os.environ["PLAN_LOG"], end="")
                    elif any("/actions/runs/" in value for value in args):
                        print("success")
                    else:
                        raise SystemExit("Unexpected GitHub request")
                """)
                )
                gh.chmod(0o700)
                env = dict(
                    os.environ,
                    PATH=str(root) + os.pathsep + os.environ["PATH"],
                    GH_TOKEN="test-only",
                    SOURCE_SHA="a" * 40,
                    VALIDATION_RUN_ID="10",
                    GITHUB_RUN_ID="20",
                    ROOT=selection,
                    APPROVE_UNCHANGED="false",
                    PLAN_LOG=CHANGED_LOG,
                    REQUESTS=str(requests),
                    GITHUB_OUTPUT=str(output),
                    GITHUB_STEP_SUMMARY=str(root / "summary"),
                )
                plan_step = workflow["jobs"]["plan"]["steps"][0]
                result = subprocess.run(
                    ["bash", "-euo", "pipefail", "-c", plan_step["run"]],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                planned = [
                    json.loads(line) for line in requests.read_text().splitlines()
                ]
                self.assertEqual([item["terraform_root"] for item in planned], roots)
                for item in planned:
                    self.assertEqual(item["operation"], "plan")
                    self.assertEqual(item["source_sha"], env["SOURCE_SHA"])
                    self.assertEqual(item["validation_run_id"], "10")
                    self.assertEqual(item["approval_run_id"], "20")
                plan_outputs = dict(
                    line.split("=", 1) for line in output.read_text().splitlines()
                )
                apply_step = workflow["jobs"]["apply"]["steps"][0]
                for name, expression in apply_step["env"].items():
                    if name.endswith("_PLAN"):
                        match = re.fullmatch(
                            r"\$\{\{ needs\.plan\.outputs\.(\w+) \}\}", expression
                        )
                        if match is None:
                            self.fail(
                                f"Unexpected plan output expression: {expression}"
                            )
                        field = match.group(1)
                        self.assertEqual(
                            workflow["jobs"]["plan"]["outputs"][field],
                            "${{ steps.plan.outputs." + field + " }}",
                        )
                        env[name] = plan_outputs.get(field, "")
                result = subprocess.run(
                    ["bash", "-euo", "pipefail", "-c", apply_step["run"]],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                applied = [
                    json.loads(line) for line in requests.read_text().splitlines()
                ][len(roots) :]
                self.assertEqual([item["terraform_root"] for item in applied], roots)
                for item in applied:
                    self.assertEqual(item["operation"], "apply")
                    self.assertEqual(
                        item["plan_run_id"], plan_outputs[item["terraform_root"]]
                    )
                    self.assertEqual(item["source_sha"], env["SOURCE_SHA"])
                    self.assertEqual(item["validation_run_id"], "10")
                    self.assertEqual(item["approval_run_id"], "20")


class TerraformManualDispatchTests(unittest.TestCase):
    """A manual run picks main's latest Validate run and plans only if it passed."""

    def run_plan(self, runs: list[dict[str, object]]) -> tuple[int, str, list[str]]:
        workflow = yaml.safe_load(WORKFLOW.read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            requests = root / "requests"
            gh = root / "gh"
            gh.write_text(
                f"#!{sys.executable}\n"
                + textwrap.dedent("""\
                import json, os, subprocess, sys
                from pathlib import Path
                args = sys.argv[1:]
                jq = args[args.index("--jq") + 1] if "--jq" in args else None
                def answer(document):
                    output = subprocess.run(["jq", "-r", jq], input=json.dumps(document),
                                            capture_output=True, text=True, check=True).stdout
                    print(output, end="")
                if any(value.endswith("/git/ref/heads/main") for value in args):
                    answer({"object": {"sha": "b" * 40}})
                elif any("/workflows/validate.yaml/runs?" in value for value in args):
                    query = next(value for value in args if "validate.yaml/runs?" in value)
                    assert "head_sha=" + "b" * 40 in query and "branch=main" in query
                    answer({"workflow_runs": json.loads(os.environ["RUNS"])})
                elif any(value.endswith("/dispatches") for value in args):
                    with Path(os.environ["REQUESTS"]).open("a") as log:
                        log.write(" ".join(args) + "\\n")
                    print(101)
                elif any("/jobs?" in value for value in args):
                    print(101)
                elif any(value.endswith("/logs") for value in args):
                    print(os.environ["PLAN_LOG"], end="")
                elif any("/actions/runs/" in value for value in args):
                    print("success")
                else:
                    raise SystemExit("Unexpected GitHub request")
            """)
            )
            gh.chmod(0o700)
            env = dict(
                os.environ,
                PATH=str(root) + os.pathsep + os.environ["PATH"],
                GH_TOKEN="test-only",
                SOURCE_SHA="",
                VALIDATION_RUN_ID="",
                GITHUB_RUN_ID="20",
                ROOT="crafty",
                APPROVE_UNCHANGED="false",
                PLAN_LOG=CHANGED_LOG,
                RUNS=json.dumps(runs),
                REQUESTS=str(requests),
                GITHUB_OUTPUT=str(root / "outputs"),
                GITHUB_STEP_SUMMARY=str(root / "summary"),
            )
            plan_step = workflow["jobs"]["plan"]["steps"][0]
            result = subprocess.run(
                ["bash", "-euo", "pipefail", "-c", plan_step["run"]],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            dispatched = requests.read_text().splitlines() if requests.exists() else []
            return result.returncode, result.stderr, dispatched

    def test_passed_validation_is_planned(self):
        code, stderr, dispatched = self.run_plan(
            [{"id": 10, "status": "completed", "conclusion": "success"}]
        )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(len(dispatched), 1)
        self.assertIn("inputs[validation_run_id]=10", dispatched[0])

    def test_failed_running_or_missing_validation_is_not_planned(self):
        for runs in (
            [{"id": 10, "status": "completed", "conclusion": "failure"}],
            [{"id": 10, "status": "completed", "conclusion": "cancelled"}],
            [{"id": 10, "status": "in_progress", "conclusion": None}],
            [],
        ):
            with self.subTest(runs=runs):
                code, stderr, dispatched = self.run_plan(runs)
                self.assertNotEqual(code, 0)
                self.assertIn("Validate has not passed", stderr)
                self.assertEqual(dispatched, [])


class TerraformEmptyPlanTests(unittest.TestCase):
    """Only a plan proven empty skips approval; any doubt still asks for it."""

    def run_plan(
        self, logs: dict[str, str | None], approve_unchanged: bool = False
    ) -> tuple[dict[str, str], str, str]:
        workflow = yaml.safe_load(WORKFLOW.read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            gh = root / "gh"
            gh.write_text(
                f"#!{sys.executable}\n"
                + textwrap.dedent("""\
                import json, os, subprocess, sys
                args = sys.argv[1:]
                logs = json.loads(os.environ["LOGS"])
                ids = {"cloudflare": 101, "unifi": 102, "crafty": 103}
                jq = args[args.index("--jq") + 1] if "--jq" in args else None
                url = next(value for value in args if value.startswith("repos/"))
                if url.endswith("/dispatches"):
                    print(next(ids[value.split("=")[1]] for value in args
                               if value.startswith("inputs[terraform_root]=")))
                elif url.endswith("/git/ref/heads/main"):
                    print(os.environ["SOURCE_SHA"])
                elif "/jobs?" in url:
                    run = int(url.split("/runs/")[1].split("/")[0])
                    name = next(key for key, value in ids.items() if value == run)
                    jobs = {"jobs": [{"id": 1, "name": "verify-source"},
                                     {"id": run + 1000, "name": "Terraform plan / " + name}]}
                    print(subprocess.run(["jq", "-r", jq], input=json.dumps(jobs), check=True,
                                         capture_output=True, text=True).stdout, end="")
                elif url.endswith("/logs"):
                    assert "--allow-escape-sequences" in args
                    job = int(url.split("/jobs/")[1].split("/")[0])
                    log = logs[next(key for key, value in ids.items() if value + 1000 == job)]
                    if log is None:
                        sys.exit("HTTP 404")
                    print(log, end="")
                elif "/actions/runs/" in url:
                    print("success")
                else:
                    raise SystemExit("Unexpected GitHub request")
            """)
            )
            gh.chmod(0o700)
            sleep = root / "sleep"
            sleep.write_text("#!/bin/sh\nexit 0\n")
            sleep.chmod(0o700)
            env = dict(
                os.environ,
                PATH=str(root) + os.pathsep + os.environ["PATH"],
                GH_TOKEN="test-only",
                SOURCE_SHA="a" * 40,
                VALIDATION_RUN_ID="10",
                GITHUB_RUN_ID="20",
                ROOT="all" if len(logs) > 1 else next(iter(logs)),
                APPROVE_UNCHANGED=str(approve_unchanged).lower(),
                LOGS=json.dumps(logs),
                GITHUB_OUTPUT=str(root / "outputs"),
                GITHUB_STEP_SUMMARY=str(root / "summary"),
            )
            result = subprocess.run(
                [
                    "bash",
                    "-euo",
                    "pipefail",
                    "-c",
                    workflow["jobs"]["plan"]["steps"][0]["run"],
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            outputs = dict(
                line.split("=", 1)
                for line in (root / "outputs").read_text().splitlines()
            )
            plans = {key: outputs[key] for key in logs if key in outputs}
            return (
                plans,
                (root / "summary").read_text(),
                result.stdout + result.stderr,
            )

    def test_only_changed_roots_ask_for_approval(self):
        plans, summary, _ = self.run_plan(
            {"cloudflare": EMPTY_LOG, "unifi": CHANGED_LOG, "crafty": EMPTY_LOG}
        )
        self.assertEqual(plans, {"unifi": "102"})
        self.assertIn("Review these plans: **unifi**", summary)

    def test_no_changes_ask_for_nothing(self):
        plans, summary, _ = self.run_plan(
            dict.fromkeys(("cloudflare", "unifi", "crafty"), EMPTY_LOG)
        )
        self.assertEqual(plans, {})
        self.assertIn("nothing to approve", summary)

    def test_uncertain_result_asks_for_approval(self):
        for name, log in {
            "unreadable log": None,
            "empty log": "",
            "truncated log": EMPTY_LOG.removesuffix(SAVED),
            "unknown wording": STAMP + "Nothing to do.\n" + SAVED,
            "output changes": STAMP + "Changes to Outputs:\n" + EMPTY_LOG,
            "plan summary": EMPTY_LOG + CHANGED_LOG,
            "phrase inside a value": STAMP
            + '  + note = "No changes. Your infrastructure matches the configuration."\n'
            + SAVED,
        }.items():
            with self.subTest(name):
                plans, _, _ = self.run_plan({"crafty": log})
                self.assertEqual(plans, {"crafty": "103"})

    def test_manual_run_can_ask_for_an_unchanged_plan(self):
        plans, _, _ = self.run_plan({"crafty": EMPTY_LOG}, approve_unchanged=True)
        self.assertEqual(plans, {"crafty": "103"})

    def test_private_log_is_not_printed(self):
        for log in (EMPTY_LOG, CHANGED_LOG, STAMP + "Error\n"):
            _, summary, printed = self.run_plan(
                {"crafty": STAMP + "private-value\n" + log}
            )
            self.assertNotIn("private-value", summary + printed)

    def test_manual_input_reaches_the_plan_step(self):
        step = yaml.safe_load(WORKFLOW.read_text())["jobs"]["plan"]["steps"][0]
        self.assertEqual(
            step["env"]["APPROVE_UNCHANGED"],
            "${{ inputs.approve_unchanged || false }}",
        )

    def test_private_gate_can_identify_the_approved_plans(self):
        # homelab-automation finds the approval by this job name and these step fields.
        apply = yaml.safe_load(WORKFLOW.read_text())["jobs"]["apply"]
        self.assertEqual(apply["name"], "Approve and apply saved plans")
        for root in ("cloudflare", "unifi", "crafty"):
            self.assertIn(
                f"{root}:${{{{ needs.plan.outputs.{root} }}}}",
                apply["steps"][0]["name"],
            )

    def test_apply_needs_a_plan_with_changes(self):
        apply = yaml.safe_load(WORKFLOW.read_text())["jobs"]["apply"]
        self.assertEqual(apply["environment"], "terraform-production")
        self.assertEqual(
            apply["if"].split(" || "),
            [
                f"needs.plan.outputs.{root}"
                for root in ("cloudflare", "unifi", "crafty")
            ],
        )


class TerraformSupersededRunTests(unittest.TestCase):
    """New plans cancel only older runs that still wait for approval."""

    def cancelled(
        self,
        selection: str,
        runs: dict[int, str],
        statuses: dict[int, str] | None = None,
        cancel_fails: bool = False,
    ) -> list[int]:
        job = yaml.safe_load(WORKFLOW.read_text())["jobs"]["cancel-superseded"]
        self.assertEqual(job["permissions"], {"actions": "write"})
        self.assertEqual(job["needs"], "plan")
        self.assertEqual(
            job["steps"][0]["env"],
            {
                "GH_TOKEN": "${{ github.token }}",
                "SOURCE_SHA": "${{ needs.plan.outputs.source_sha }}",
                "ROOT": "${{ inputs.terraform_root || 'all' }}",
            },
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            requests = root / "requests"
            gh = root / "gh"
            gh.write_text(
                f"#!{sys.executable}\n"
                + textwrap.dedent("""\
                import json, os, subprocess, sys
                from pathlib import Path
                args = sys.argv[1:]
                url = next(value for value in args if value.startswith("repos/"))
                assert url.startswith("repos/bart-kochanowicz/homelab/")
                if "/workflows/terraform-dispatch.yaml/runs?" in url:
                    assert "status=waiting" in url
                    runs = [{"id": int(key), "head_sha": value}
                            for key, value in json.loads(os.environ["RUNS"]).items()]
                    print(subprocess.run(["jq", "-r", args[args.index("--jq") + 1]],
                                         input=json.dumps({"workflow_runs": runs}), check=True,
                                         capture_output=True, text=True).stdout, end="")
                elif url.endswith("/cancel"):
                    assert args[args.index("--method") + 1] == "POST"
                    with Path(os.environ["REQUESTS"]).open("a") as log:
                        log.write(url.split("/")[-2] + "\\n")
                    sys.exit(int(os.environ["CANCEL_STATUS"]))
                else:
                    print(json.loads(os.environ["STATUSES"]).get(url.split("/")[-1], "waiting"))
            """)
            )
            gh.chmod(0o700)
            result = subprocess.run(
                ["bash", "-euo", "pipefail", "-c", job["steps"][0]["run"]],
                env=dict(
                    os.environ,
                    PATH=str(root) + os.pathsep + os.environ["PATH"],
                    GH_TOKEN="test-only",
                    SOURCE_SHA="a" * 40,
                    GITHUB_RUN_ID="20",
                    ROOT=selection,
                    RUNS=json.dumps(runs),
                    STATUSES=json.dumps(statuses or {}),
                    CANCEL_STATUS=str(int(cancel_fails)),
                    REQUESTS=str(requests),
                    GITHUB_STEP_SUMMARY=str(root / "summary"),
                ),
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            if not requests.exists():
                return []
            return [int(line) for line in requests.read_text().splitlines()]

    def test_full_run_cancels_every_older_waiting_run(self):
        runs = {9: "b" * 40, 10: "a" * 40, 20: "a" * 40, 21: "a" * 40}
        self.assertEqual(self.cancelled("all", runs), [9, 10])

    def test_single_root_run_keeps_plans_of_the_same_commit(self):
        self.assertEqual(self.cancelled("crafty", {9: "b" * 40, 10: "a" * 40}), [9])

    def test_run_approved_meanwhile_is_not_cancelled(self):
        runs = {9: "b" * 40, 10: "b" * 40}
        self.assertEqual(self.cancelled("all", runs, {9: "in_progress"}), [10])

    def test_failed_cancel_does_not_stop_the_rest(self):
        runs = {9: "b" * 40, 10: "b" * 40}
        self.assertEqual(self.cancelled("all", runs, cancel_fails=True), [9, 10])

    def test_no_waiting_runs(self):
        self.assertEqual(self.cancelled("all", {}), [])


if __name__ == "__main__":
    unittest.main()
