"""Bootstrap commands must name their cluster instead of using the current context."""

import subprocess
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CLUSTER_MODULES = {
    "kubernetes.core.helm",
    "kubernetes.core.k8s",
    "kubernetes.core.k8s_info",
}
LOCAL_MODULES = {"kubernetes.core.helm_repository"}


class BootstrapContextTest(unittest.TestCase):
    def commands(self, target: str, *args: str) -> list[str]:
        result = subprocess.run(
            ["make", "-n", "-C", str(ROOT / "system"), target, *args],
            check=True,
            capture_output=True,
            text=True,
        )
        lines = result.stdout.replace("\\\n", " ").splitlines()
        return [
            line.strip()
            for line in lines
            if line.strip().startswith(("kubectl ", "helm ", "ansible-playbook "))
            and not line.strip().startswith("helm dependency ")
        ]

    def test_make_targets_name_the_context(self):
        for target in ("bootstrap", "bootstrap-cilium", "force-clean"):
            for args, context in (((), "homelab-prod"), (("KUBE_CONTEXT=x",), "x")):
                with self.subTest(target=target, context=context):
                    commands = self.commands(target, *args)
                    self.assertTrue(commands)
                    for command in commands:
                        self.assertRegex(
                            command,
                            rf"(--context|--kube-context|kube_context=) ?{context}( |$)",
                        )

    def test_playbook_passes_the_context_to_every_cluster_module(self):
        play = yaml.safe_load((ROOT / "system/bootstrap.yaml").read_text())[0]
        used = {
            key
            for task in play["tasks"]
            for key in task
            if key.startswith("kubernetes.core.")
        }
        self.assertLessEqual(used, CLUSTER_MODULES | LOCAL_MODULES)
        for module in used & CLUSTER_MODULES:
            self.assertEqual(
                play["module_defaults"][module], {"context": "{{ kube_context }}"}
            )
        self.assertEqual(play["vars"]["kube_context"], "homelab-prod")
        for task in play["tasks"]:
            command = task.get("command", "")
            if command.startswith("kubectl"):
                self.assertEqual(command, "kubectl version --client")


if __name__ == "__main__":
    unittest.main()
