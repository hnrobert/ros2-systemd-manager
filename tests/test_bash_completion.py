import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ros2_systemd_manager.completion import bash_completion


class BashCompletionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bash = shutil.which("bash")
        if cls.bash is None or subprocess.run(
            [cls.bash, "--noprofile", "--norc", "-c", "(( BASH_VERSINFO[0] >= 4 ))"],
            check=False,
        ).returncode:
            raise unittest.SkipTest("Bash completion requires Bash 4 or newer")

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.script = self.root / "completion.bash"
        self.script.write_text(bash_completion(), encoding="utf-8")
        wrapper = self.root / "ros2-systemd-manager"
        wrapper.write_text(
            f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -m ros2_systemd_manager "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)

    def complete(self, command_line, words, current):
        env = dict(os.environ, PATH=os.pathsep.join((str(self.root), os.defpath)))
        env.pop("BASH_ENV", None)
        result = subprocess.run(
            [
                self.bash, "--noprofile", "--norc", "-u", "-c",
                """
                source "$1"
                COMP_LINE=$2
                COMP_POINT=${#COMP_LINE}
                current=$3
                shift 3
                COMP_WORDS=(ros2-systemd-manager "$@")
                COMP_CWORD=$#
                _ros2_systemd_manager ros2-systemd-manager "$current"
                if [[ ${COMPREPLY[0]+set} ]]; then
                    printf '%s\\n' "${COMPREPLY[@]}"
                fi
                """,
                "test", str(self.script), "ros2-systemd-manager " + command_line, current, *words,
            ],
            cwd=self.root, env=env, capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stderr, "")
        return result.stdout.splitlines()

    def test_add_dot_offers_relative_subdirectories(self):
        (self.root / "src").mkdir()
        (self.root / "build").mkdir()
        matches = self.complete("add -a .", ["add", "-a", "."], ".")
        self.assertCountEqual(matches, ["./src", "./build"])

    def test_yaml_paths_with_equals_and_separate_option(self):
        (self.root / "config-dir").mkdir()
        for path in ("actual.yaml", "alt.yml", "notes.txt"):
            (self.root / path).touch()
        for command, words in (
            ("apply -c=", ["apply", "-c", "="]),
            ("apply --config ", ["apply", "--config", ""]),
        ):
            with self.subTest(command=command):
                matches = self.complete(command, words, "")
                self.assertCountEqual(matches, ["actual.yaml", "alt.yml", "config-dir"])

    def test_workspace_keys_from_default_and_explicit_yaml(self):
        (self.root / "ros2_services.yaml").write_text("workspaces: {local: {}}", encoding="utf-8")
        (self.root / "other config.yml").write_text("workspaces: {regional: {}}", encoding="utf-8")
        self.assertEqual(self.complete("list -w lo", ["list", "-w", "lo"], "lo"), ["local"])
        self.assertEqual(
            self.complete(
                'list --config="other config.yml" -w=r',
                ["list", "--config", "=", '"other config.yml"', "-w", "=", "r"], "r",
            ),
            ["regional"],
        )
        self.assertEqual(
            self.complete("list -c=missing.yml -w=", ["list", "-c", "=", "missing.yml", "-w", "="], ""),
            [],
        )

    def test_flags_and_workspace_values_do_not_set_the_action(self):
        self.assertEqual(self.complete("-f update ", ["-f", "update", ""], ""), [])
        self.assertEqual(
            self.complete("-w=update completion b", ["-w", "=", "update", "completion", "b"], "b"),
            ["bash"],
        )

    def test_completion_option_is_scoped_to_set(self):
        self.assertEqual(self.complete("completion -", ["completion", "-"], "-"), [])
        self.assertEqual(self.complete("apply --completion ", ["apply", "--completion", ""], ""), [])
        self.assertEqual(
            self.complete("set --completion=of", ["set", "--completion", "=", "of"], "of"), ["off"],
        )
