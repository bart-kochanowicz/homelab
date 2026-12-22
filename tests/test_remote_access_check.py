"""Check that the outside probe tells an edge refusal from an exposed endpoint."""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST = "ha-remote.example.net"
RESOLVER = f"https://cloudflare-dns.com/dns-query?name={HOST}&type=A"

FAKE_CURL = """\
import json, os, sys
args = sys.argv[1:]
answers = json.loads(os.environ["ANSWERS"])
answer = answers.get(args[-1], answers["*"])
with open("requests", "a") as log:
    log.write(args[-1] + "\\n")
if "--dump-header" in args:
    with open(args[args.index("--dump-header") + 1], "w") as headers:
        headers.write("HTTP/2 403\\r\\n" + answer.get("header", "") + "\\r\\n")
print(answer.get("code", "000"), end="")
sys.exit(answer.get("exit", 0))
"""


class RemoteAccessCheckTests(unittest.TestCase):
    def run_check(self, answers: str) -> tuple[subprocess.CompletedProcess[str], str]:
        with tempfile.TemporaryDirectory(prefix="remote-access-") as directory:
            curl = Path(directory) / "curl"
            curl.write_text(f"#!{sys.executable}\n" + textwrap.dedent(FAKE_CURL))
            curl.chmod(0o755)
            result = subprocess.run(
                [str(ROOT / "scripts/check-remote-access.sh"), HOST],
                cwd=directory,
                env=os.environ
                | {
                    "PATH": directory + os.pathsep + os.environ["PATH"],
                    "ANSWERS": answers,
                },
                capture_output=True,
                text=True,
                timeout=15,
            )
            return result, (Path(directory) / "requests").read_text()

    def test_refusal_on_every_entry_point_passes(self):
        result, requests = self.run_check('{"*": {"code": "403"}}')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            requests.splitlines(),
            [
                f"https://{HOST}/",
                f"https://{HOST}/api/webhook/check",
                f"https://{HOST}/api/image_proxy/image.check",
                f"https://{HOST}:8443/",
                f"http://{HOST}/",
            ],
        )

    def test_one_open_entry_point_fails(self):
        for path in (
            "https://%s/",
            "https://%s/api/webhook/check",
            "https://%s:8443/",
            "http://%s/",
        ):
            for code in ("200", "302", "404", "530"):
                url = path % HOST
                with self.subTest(url=url, code=code):
                    result, _ = self.run_check(
                        '{"*": {"code": "403"}, "%s": {"code": "%s"}}' % (url, code)
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(f"::error::{url} answered {code}", result.stdout)

    def test_a_bot_challenge_is_not_a_refusal(self):
        result, _ = self.run_check(
            '{"*": {"code": "403", "header": "CF-Mitigated: challenge\\r\\n"}}'
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("challenge", result.stdout)

    def test_a_name_that_does_not_exist_passes_with_a_notice(self):
        for status in (0, 3):
            with self.subTest(status=status):
                answers = {
                    "*": {"exit": 6},
                    RESOLVER: {"code": json.dumps({"Status": status, "Authority": []})},
                }
                result, requests = self.run_check(json.dumps(answers))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("::notice::", result.stdout)
                self.assertEqual(requests.splitlines(), [f"https://{HOST}/", RESOLVER])

    def test_a_broken_resolver_is_not_a_missing_name(self):
        exists = json.dumps({"Status": 0, "Answer": [{"data": "192.0.2.1"}]})
        for resolver in ({"code": exists}, {"code": '{"Status": 2}'}, {"exit": 6}):
            with self.subTest(resolver=resolver):
                answers = {"*": {"exit": 6}, RESOLVER: resolver}
                result, _ = self.run_check(json.dumps(answers))
                self.assertEqual(result.returncode, 1)
                self.assertNotIn("::notice::", result.stdout)

    def test_only_extra_entry_points_may_refuse_the_connection(self):
        extra = (f"https://{HOST}:8443/", f"http://{HOST}/")
        for exits, expected in (((7, 35), 0), ((7, 28), 1)):
            with self.subTest(exits=exits):
                answers = {"*": {"code": "403"}} | {
                    url: {"exit": code} for url, code in zip(extra, exits, strict=True)
                }
                result, _ = self.run_check(json.dumps(answers))
                self.assertEqual(result.returncode, expected, result.stdout)
        result, _ = self.run_check('{"*": {"exit": 7}}')
        self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()
