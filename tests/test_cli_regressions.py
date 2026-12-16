import errno
import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ros2_systemd_manager import add_wizard, cli, config, config_edit, ros_introspect, systemd_ops, tui


class CliRegressionTests(unittest.TestCase):
    def test_add_options_before_and_after_target(self):
        for arguments in (
            ["add", "-u", "-c", "config.yaml", "pkg"],
            ["add", "pkg", "-u", "-c", "config.yaml"],
        ):
            with patch.object(sys, "argv", ["ros2-systemd-manager", *arguments]):
                args = cli.parse_args()
            self.assertEqual((args.action, args.target, args.config), ("add", "pkg", "config.yaml"))
            self.assertTrue(args.update)

    def test_init_in_digit_prefixed_directory_preserves_custom_makefile(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve() / "26 中文 ws"
            workspace.mkdir()
            makefile = workspace / "Makefile"
            original = "custom:\n\t@echo custom"
            makefile.write_text(original, encoding="utf-8")
            subprocess.run(
                [sys.executable, "-I", "-B", "-m", "ros2_systemd_manager", "init"],
                cwd=workspace, capture_output=True, text=True, check=True,
            )
            data = config.load_yaml_config(workspace / "ros2_services.yaml")
            self.assertEqual(data["workspaces"][workspace.name]["path"], str(workspace))
            self.assertEqual(
                makefile.read_text(encoding="utf-8"),
                original + "\ninclude ros2-systemd-manager.mk\n",
            )

    def test_launch_arguments_keep_list_and_parentheses(self):
        output = """Arguments (pass arguments as '<name>:=<value>'):

    'label':
        Text to log

    'values':
        A list
        (default: '[1, 2]')

    'note':
        Optional text
        (default: 'a(b)')
"""
        label, values, note = ros_introspect.parse_show_args(output)
        self.assertEqual(label, {
            "name": "label", "description": "Text to log", "required": True, "default": None,
        })
        self.assertEqual(values["default"], "[1, 2]")
        self.assertEqual(values["description"], "A list")
        self.assertEqual(note["default"], "a(b)")

    def test_failed_launch_arguments_report_the_skipped_package(self):
        output = io.StringIO()
        error = ros_introspect.RosIntrospectError("--show-args failed")
        with patch.object(ros_introspect, "launch_arguments", side_effect=error):
            with redirect_stderr(output):
                command = add_wizard._build_launch_command(
                    [], "demo_pkg", "broken.launch.py", ros_introspect, tui,
                )
        self.assertIsNone(command)
        self.assertIn("skipping demo_pkg", output.getvalue())
        self.assertIn("--show-args failed", output.getvalue())

    def test_add_reports_saved_config_on_makefile_permission_error(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            config_path = workspace / "custom config.yaml"
            config_path.write_text(
                f"systemd: {{}}\nruntime: {{}}\nworkspaces:\n  local:\n    path: {workspace}\n",
                encoding="utf-8",
            )
            service = {"unit_name": "demo.service", "launch_command": "/bin/true"}
            error = PermissionError(errno.EACCES, "Permission denied", workspace / "Makefile")
            argv = ["ros2-systemd-manager", "add", "-u", "-c", str(config_path), "demo"]
            with ExitStack() as stack:
                output = stack.enter_context(redirect_stderr(io.StringIO()))
                stack.enter_context(redirect_stdout(io.StringIO()))
                stack.enter_context(patch.object(sys, "argv", argv))
                stack.enter_context(patch.object(cli, "require_root"))
                stack.enter_context(patch.object(add_wizard.os, "geteuid", return_value=1000))
                stack.enter_context(patch.object(add_wizard, "_resolve_targets", return_value=[("demo", "local")]))
                stack.enter_context(patch.object(add_wizard, "_build_service_for_package", return_value=service))
                stack.enter_context(patch.object(tui, "confirm", return_value=True))
                stack.enter_context(patch.object(add_wizard, "write_makefile", side_effect=error))
                deploy = stack.enter_context(patch.object(add_wizard, "_run_update_chain"))
                with self.assertRaises(SystemExit) as exit_code:
                    cli.entrypoint()

            self.assertEqual(exit_code.exception.code, 1)
            saved = config.load_yaml_config(config_path)
            self.assertEqual(saved["workspaces"]["local"]["services"], [service])
            self.assertIn(f"Configuration saved to {config_path}", output.getvalue())
            self.assertIn("Makefile refresh failed: [Errno 13]", output.getvalue())
            self.assertIn(f"sudo ros2-systemd-manager makefile --config '{config_path}'", output.getvalue())
            self.assertIn("Service deployment was skipped.", output.getvalue())
            deploy.assert_not_called()

    def test_package_index_uses_path_boundaries_and_overlay_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "ws"
            local_prefix = workspace / "install"
            sibling_prefix = root / "ws2" / "install"
            link = root / "link"
            for prefix, packages in (
                (local_prefix, ["local", "shadowed"]),
                (sibling_prefix, ["sibling", "shadowed"]),
            ):
                index = prefix / "share/ament_index/resource_index/packages"
                index.mkdir(parents=True)
                for package in packages:
                    (index / package).touch()
            link.symlink_to(workspace, target_is_directory=True)

            with patch.object(ros_introspect, "run_ros", return_value=f"{sibling_prefix}:{local_prefix}"):
                self.assertEqual(ros_introspect.list_workspace_packages([], link), ["local"])
            self.assertEqual(ros_introspect.find_owning_workspace({"ws": link}, workspace), "ws")

    def test_yaml_overwrite_preserves_service_settings_and_footer(self):
        description = "long " + "x" * 110
        original = f"""workspaces:
  local:
    services:
      - unit_name: original.service
        explicit_stop: true # leave running
        description: "{description}" # preserve long line
        launch_command: old # user note

  # Add another workspace here.
"""
        data = config_edit._yaml().load(original)
        config_edit.apply_services(data, "local", [
            ({"unit_name": "original.service", "launch_command": "updated"}, True),
            ({"unit_name": "new.service", "launch_command": "new"}, False),
        ])
        output = io.StringIO()
        config_edit._yaml().dump(data, output)
        expected = original.replace("old # user", "updated # user").replace(
            "\n  # Add another", "      - unit_name: new.service\n        launch_command: new\n\n  # Add another",
        )
        self.assertEqual(output.getvalue(), expected)

    def test_yaml_writer_preserves_an_edit_made_during_the_wizard(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ros2_services.yaml"
            path.write_text("# edited while wizard was open\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "changed while"):
                config_edit.dump_rt(path, {"workspaces": {}}, b"# original\n")
            self.assertEqual(path.read_text(encoding="utf-8"), "# edited while wizard was open\n")
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_partial_update_keeps_unready_and_other_workspace_units(self):
        with tempfile.TemporaryDirectory() as directory:
            config = {
                "systemd": {},
                "workspaces": {
                    "selected": {
                        "path": directory,
                        "services": [
                            {"unit_name": "ready.service"},
                            {"unit_name": "unready.service", "setup_script": "missing.bash"},
                        ],
                    },
                },
            }
            previous = ["ready.service", "unready.service", "other-workspace.service"]
            with ExitStack() as stack:
                output = stack.enter_context(redirect_stdout(io.StringIO()))
                stack.enter_context(patch.object(systemd_ops, "tracked_units_for_config", return_value=previous))
                stack.enter_context(patch.object(systemd_ops, "install_start_enable"))
                remove_units = stack.enter_context(patch.object(systemd_ops, "remove_units"))
                run = stack.enter_context(patch.object(systemd_ops.subprocess, "run"))
                systemd_ops.sync_update(config, ["selected"], cleanup_stale=False)
            run.assert_called_once_with(["systemctl", "stop", "ready.service"], check=False)
            remove_units.assert_not_called()
            self.assertIn("Scoped update: stale-unit cleanup is deferred to a full update.", output.getvalue())
            self.assertNotIn("No stale units detected", output.getvalue())


if __name__ == "__main__":
    unittest.main()
