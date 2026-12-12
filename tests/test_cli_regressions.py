import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ros2_systemd_manager import cli, config_edit, domain, ros_introspect, systemd_ops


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

    def test_set_dry_run_reports_invalid_values_without_tracebacks(self):
        for option, value, error in (
            ("-r", "foo", "Unknown RMW value"),
            ("-d", "-1", "Invalid ROS_DOMAIN_ID"),
            ("-d", "999", "Invalid ROS_DOMAIN_ID"),
        ):
            with patch.object(sys, "argv", ["manager", "set", option, value, "--dry-run"]):
                with patch("sys.stderr", new_callable=io.StringIO) as stderr:
                    self.assertEqual(cli.entrypoint(), 1)
            self.assertIn(error, stderr.getvalue())

    def test_pam_env_normalizes_legacy_export_at_same_value(self):
        text = "export ROS_DOMAIN_ID=42  # old\n"
        result, changes = domain._compute_changes(
            text, {"ROS_DOMAIN_ID": "42"}, "# test", export=False,
        )
        self.assertEqual(result, "ROS_DOMAIN_ID=42  # test\n")
        self.assertEqual(len(changes), 1)

    def test_set_does_not_create_a_login_file_that_would_mask_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / ".profile").touch()
            (home / ".bash_login").touch()
            with patch.object(domain, "_candidate_homes", return_value=[home]):
                self.assertIn(home / ".bash_login", domain._rc_files())
                self.assertNotIn(home / ".bash_profile", domain._rc_files())
                self.assertIn(home / ".profile", domain._rc_files())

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
            with patch.object(systemd_ops, "tracked_units_for_config", return_value=previous):
                with patch.object(systemd_ops, "install_start_enable"):
                    with patch.object(systemd_ops.subprocess, "run") as run:
                        systemd_ops.sync_update(config, ["selected"], cleanup_stale=False)
            run.assert_called_once_with(["systemctl", "stop", "ready.service"], check=False)

    def test_service_domain_is_reapplied_after_login_and_setup(self):
        argument = systemd_ops._systemd_shell_argument(
            [Path("/opt/ros/jazzy/setup.bash")], "/usr/bin/sleep infinity", 7,
        )
        self.assertEqual(
            argument,
            """'source "/opt/ros/jazzy/setup.bash" && export ROS_DOMAIN_ID=7 && exec /usr/bin/sleep infinity'""",
        )


if __name__ == "__main__":
    unittest.main()
