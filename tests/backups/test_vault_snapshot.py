import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import yaml
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from .support import ROOT, PvcBackupTestCase

FAKE_VAULT = """#!/bin/sh
echo "$*" >> "$CALLS"
case "$*" in
  "write -field=token"*) step=login ;;
  *"snapshot save"*) step=save; printf snapshot > "$5" ;;
  *"snapshot inspect"*) step=inspect; echo "mount statistics" ;;
esac
[ "$step" != "$FAIL" ] || exit 2
[ "$step" != login ] || echo issued-token
[ "$step" = login ] || [ "$VAULT_TOKEN" = issued-token ]
"""

FAKE_KUBECTL = f"""#!{sys.executable}
import os, subprocess, sys
with open(os.environ["CALLS"], "a") as calls:
    calls.write(repr(sys.argv[1:]) + "\\n")
if "--raw" in sys.argv:
    print(open(os.environ["JWKS"]).read())
else:
    received = sys.stdin.read()
    open(os.environ["RECEIVED"], "w").write(received)
    sys.exit(subprocess.run(["sh", "-c", sys.argv[-1]], input=received, text=True).returncode)
"""

FAKE_VAULT_SERVER = """#!/bin/sh
echo "$*" >> "$CALLS"
[ "$VAULT_TOKEN" = administrator-fixture ] || exit 2
case "$*" in
  "auth list"*) if [ -e "$MOUNT" ]; then echo '{"kubernetes-backup/": {}}'; else echo '{}'; fi ;;
  "auth enable"*) [ ! -e "$MOUNT" ] || exit 2; touch "$MOUNT" ;;
  *" -") cat >/dev/null ;;
esac
"""


def jwk_number(value: int) -> str:
    data = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class VaultSnapshotTests(PvcBackupTestCase):
    def command(self, name: str, content: str) -> Path:
        directory = self.root / "bin"
        directory.mkdir(exist_ok=True)
        (directory / name).write_text(content)
        (directory / name).chmod(0o755)
        return directory

    def run_preparation(
        self, staging: Path, fail: str = ""
    ) -> subprocess.CompletedProcess[str]:
        staging.mkdir(exist_ok=True)
        commands = self.command("vault", FAKE_VAULT)
        init = self.prebackups["vault-backup"]["spec"]["pod"]["spec"]["initContainers"][
            0
        ]
        return subprocess.run(
            ["sh", "-ec", init["args"][0].replace("/staging", str(staging))],
            env={
                "PATH": f"{commands}{os.pathsep}{os.environ['PATH']}",
                "CALLS": str(self.root / "calls"),
                "FAIL": fail,
            },
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_preparation_publishes_only_an_inspected_snapshot(self):
        staging = self.root / "staging"
        result = self.run_preparation(staging)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual([item.name for item in staging.iterdir()], ["vault.snap"])
        self.assertEqual(
            self.archive_path("vault-backup", staging).read_text(),
            "snapshot",
        )

    def test_failed_preparation_leaves_nothing_to_back_up(self):
        for step in ("login", "save", "inspect"):
            with self.subTest(step=step):
                staging = self.root / step
                staging.mkdir()
                (staging / "vault.snap").write_text("earlier attempt")
                result = self.run_preparation(staging, fail=step)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.archive_path("vault-backup", staging).exists())

    def test_pod_uses_the_server_image_and_only_a_vault_token(self):
        spec = self.prebackups["vault-backup"]["spec"]["pod"]["spec"]
        self.assertFalse(spec["automountServiceAccountToken"])
        self.assertEqual(spec["serviceAccountName"], "backup-reader")
        init = spec["initContainers"][0]
        server = yaml.safe_load((ROOT / "system/vault/values.yaml").read_text())
        tag = server["vault"]["server"]["image"]["tag"]
        self.assertEqual(init["image"], f"hashicorp/vault:{tag}")
        volumes = {volume["name"]: volume for volume in spec["volumes"]}
        self.assertEqual(set(volumes), {"identity", "staging"})
        self.assertEqual(
            volumes["identity"]["projected"]["sources"],
            [
                {
                    "serviceAccountToken": {
                        "audience": "vault",
                        "expirationSeconds": 600,
                        "path": "token",
                    }
                }
            ],
        )
        self.assertEqual(
            [mount["name"] for mount in spec["containers"][0]["volumeMounts"]],
            ["staging"],
        )

    def test_network_allows_only_dns_and_vault(self):
        policy = next(
            item["spec"]
            for item in self.resources
            if item["kind"] == "NetworkPolicy"
            and item["metadata"]["namespace"] == "vault-backup"
        )
        self.assertEqual(policy["ingress"], [])
        self.assertEqual(policy["policyTypes"], ["Ingress", "Egress"])
        dns, vault = policy["egress"]
        self.assertEqual({port["port"] for port in dns["ports"]}, {53})
        self.assertEqual(
            dns["to"][0]["podSelector"]["matchLabels"], {"k8s-app": "kube-dns"}
        )
        server = {"app.kubernetes.io/name": "vault", "component": "server"}
        name = "kubernetes.io/metadata.name"
        self.assertEqual(
            vault["to"],
            [
                {
                    "namespaceSelector": {"matchLabels": {name: "vault"}},
                    "podSelector": {"matchLabels": server},
                }
            ],
        )
        self.assertEqual(vault["ports"], [{"protocol": "TCP", "port": 8200}])

        policies = list(
            yaml.safe_load_all(
                (ROOT / "system/network-policies/vault.yaml").read_text()
            )
        )
        self.assertIn(
            {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]},
            [
                item["spec"]
                for item in policies
                if item["metadata"]["namespace"] == "vault-backup"
            ],
        )
        ingress = next(
            item["spec"]
            for item in policies
            if item["metadata"]["name"] == "allow-backup"
        )
        self.assertEqual(ingress["podSelector"]["matchLabels"], server)
        self.assertEqual(
            ingress["ingress"],
            [
                {
                    "from": [
                        {
                            "namespaceSelector": {
                                "matchLabels": {name: "vault-backup"}
                            },
                            "podSelector": policy["podSelector"],
                        }
                    ],
                    "ports": [{"protocol": "TCP", "port": 8200}],
                }
            ],
        )

    def test_access_script_passes_the_token_only_on_standard_input(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwks = self.root / "jwks.json"
        numbers = key.public_key().public_numbers()
        jwk = {"kty": "RSA", "e": jwk_number(numbers.e), "n": jwk_number(numbers.n)}
        jwks.write_text(json.dumps({"keys": [jwk]}))
        commands = self.command("kubectl", FAKE_KUBECTL)
        self.command("vault", FAKE_VAULT_SERVER)
        calls, received = self.root / "calls", self.root / "received"
        # The second run stands for a later signing key change.
        for _ in range(2):
            result = subprocess.run(
                [str(ROOT / "scripts/vault-backup-access.sh")],
                input="administrator-fixture\n",
                env=os.environ
                | {
                    "PATH": f"{commands}{os.pathsep}{os.environ['PATH']}",
                    "CALLS": str(calls),
                    "JWKS": str(jwks),
                    "MOUNT": str(self.root / "mount"),
                    "RECEIVED": str(received),
                },
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(
                "administrator-fixture",
                calls.read_text() + result.stdout + result.stderr,
            )
        account = self.prebackups["vault-backup"]
        subject = ":".join(
            (
                "system:serviceaccount",
                account["metadata"]["namespace"],
                account["spec"]["pod"]["spec"]["serviceAccountName"],
            )
        )
        self.assertIn(f"bound_subject={subject}", calls.read_text())
        token, config = received.read_text().splitlines()
        self.assertEqual(token, "administrator-fixture")
        (public_key,) = json.loads(config)["jwt_validation_pubkeys"]
        self.assertEqual(
            load_pem_public_key(public_key.encode()),
            key.public_key(),
        )
