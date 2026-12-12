import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .runtime import err, log, run_cmd, warn
from .version_control import (check_and_prompt_for_modifications,
                              record_uninstall, record_update,
                              tracked_units_for_config)


def _resolve_script_list(workspace_path: Path, script_list: List[str]) -> List[Path]:
    """Resolve script paths (absolute, or relative to the workspace) in order."""
    resolved = []
    for s in script_list:
        p = Path(s)
        if not p.is_absolute():
            p = workspace_path / p
        resolved.append(p)
    return resolved


def _resolve_setup_scripts(
    workspace_path: Path,
    setup_script_rel: Optional[str],
    setup_scripts: Optional[List[str]],
) -> List[Path]:
    """Resolve setup script paths, returning absolute paths in source order."""
    if setup_scripts:
        return _resolve_script_list(workspace_path, setup_scripts)
    if setup_script_rel:
        return _resolve_script_list(workspace_path, [setup_script_rel])
    return []


def _effective_setup_scripts(
    workspace_path: Path,
    setup_script_rel: Optional[str],
    setup_scripts: Optional[List[str]],
    service_setup_script: Optional[str],
    service_setup_scripts: Optional[List[str]],
) -> List[Path]:
    """Resolve the setup scripts a service actually sources.

    Service-level ``setup_script``/``setup_scripts`` override the workspace
    level ones — a service that runs a globally installed package (e.g. an
    apt-installed foxglove_bridge under /opt/ros/<distro>) can point at
    ``/opt/ros/<distro>/setup.bash``, or declare ``setup_scripts: []`` to
    source nothing, independent of whether the workspace itself is built.
    """
    # `is not None` so an explicit empty list means "source nothing".
    if service_setup_scripts is not None:
        return _resolve_script_list(workspace_path, service_setup_scripts)
    if service_setup_script:
        return _resolve_script_list(workspace_path, [service_setup_script])
    return _resolve_setup_scripts(workspace_path, setup_script_rel, setup_scripts)


def _missing_setup_scripts(workspace_path: Path, workspace: dict, service: dict) -> List[Path]:
    scripts = _effective_setup_scripts(
        workspace_path, workspace.get("setup_script"), workspace.get("setup_scripts"),
        service.get("setup_script"), service.get("setup_scripts"),
    )
    return [script for script in scripts if not script.is_file()]


def _systemd_shell_argument(scripts: List[Path], command: str, ros_domain_id: Optional[int]) -> str:
    command = f"exec {command}"
    if ros_domain_id is not None:
        # The login shell can read a different value from /etc/profile.
        command = f"export ROS_DOMAIN_ID={ros_domain_id} && {command}"
    # Keep legacy units byte-for-byte for commands and paths the old quoting
    # already handles, so explicit_stop services can stay up across upgrades.
    if not any(char in command for char in "'\\$%\t\r\n") and not any(
        any(char in str(script) for char in "'\"\\$%\t\r\n") for script in scripts
    ):
        return "'" + "".join(f'source "{script}" && ' for script in scripts) + command + "'"
    shell_command = "".join(f"source {shlex.quote(str(script))} && " for script in scripts)
    # systemd parses and expands ExecStart before Bash sees the command.
    escaped = (shell_command + command).translate(str.maketrans({
        "\\": r"\\", '"': r'\"', "\n": r"\n", "\r": r"\r", "\t": r"\t",
        "$": "$$", "%": "%%",
    }))
    return f'"{escaped}"'


def build_unit_content(
    *,
    description: str,
    workspace_path: Path,
    setup_script_rel: Optional[str],
    setup_scripts: Optional[List[str]],
    launch_command: str,
    depends_on: List[str],
    service_options: List[str],
    use_root: bool,
    runtime: Dict[str, Any],
    wanted_by: str,
    ros_domain_id: Optional[int] = None,
    service_setup_script: Optional[str] = None,
    service_setup_scripts: Optional[List[str]] = None,
) -> str:
    """Build systemd unit file content for one service."""
    shell = runtime.get("shell", "/bin/bash")
    if use_root:
        user = "root"
        group = "root"
        home = "/root"
    else:
        user = str(runtime.get("user", "root"))
        group = str(runtime.get("group", "root"))
        home = str(runtime.get("home", "/root"))

    restart = runtime.get("restart", "on-failure")
    restart_sec = runtime.get("restart_sec", 3)

    scripts = _effective_setup_scripts(
        workspace_path, setup_script_rel, setup_scripts,
        service_setup_script, service_setup_scripts,
    )
    shell_command = _systemd_shell_argument(scripts, launch_command, ros_domain_id)

    after_targets = ["network-online.target", *depends_on]
    after_line = " ".join(after_targets)
    requires_line = f"Requires={' '.join(depends_on)}\n" if depends_on else ""
    service_options_lines = "\n".join(service_options)
    service_options_block = f"{service_options_lines}\n" if service_options_lines else ""
    domain_env = f"Environment=ROS_DOMAIN_ID={ros_domain_id}\n" if ros_domain_id is not None else ""

    return f"""[Unit]
Description={description}
{requires_line}After={after_line}
Wants=network-online.target

[Service]
Type=simple
User={user}
Group={group}
WorkingDirectory={workspace_path}
Environment=HOME={home}
{domain_env}ExecStart={shell} -lc {shell_command}
{service_options_block}Restart={restart}
RestartSec={restart_sec}

[Install]
WantedBy={wanted_by}
"""


def validate_workspace_for_install(workspace_path: Path) -> None:
    """Validate the workspace path before install actions (fatal on typo)."""
    if not workspace_path.is_dir():
        err(f"Workspace path does not exist: {workspace_path}")
        sys.exit(1)


def _should_reinstall_explicit_stop(unit_file: Path, new_content: str, unit_name: str, force: bool) -> bool:
    """For explicit_stop services: decide whether to (re)install during apply/update.

    - Not deployed yet           -> install (no prompt; nothing is running to disrupt).
    - Deployed == new config     -> unchanged; leave it as-is (return False).
    - Deployed differs (changed) -> prompt before reinstalling/restarting (default yes);
      ``force`` skips the prompt (return True).
    """
    if not unit_file.is_file():
        return True
    try:
        if unit_file.read_text(encoding="utf-8") == new_content:
            log(f"{unit_name} (explicit_stop) unchanged — left as-is.")
            return False
    except OSError:
        pass
    if force:
        log(f"{unit_name} (explicit_stop) config changed — reinstalling (--force).")
        return True
    print(f"\n[explicit_stop] {unit_name}: config has changed.")
    while True:
        choice = input("Reinstall/restart this service? [Y/n] ").strip().lower()
        if choice in ("", "y", "yes"):
            return True
        if choice in ("n", "no"):
            log(f"{unit_name} (explicit_stop) left as-is (declined).")
            return False


def install_only(config: Dict[str, Any], workspace_keys: List[str], config_path: str = "", include_explicit: bool = False, force: bool = False, announce: bool = True) -> Dict[str, List[str]]:
    """Install unit files only, without starting or enabling them.

    A unit file is written for every service, except services skipped for
    missing setup scripts (their own, or the workspace's when the service
    doesn't override). A service is added to the start/enable sets only when
    `include_explicit` is set or the service is not explicit_start.

    ``announce`` controls the trailing "Install finished (not started, not
    enabled)" line — the apply/update path passes False and prints its own,
    accurate summary instead.

    Returns a dict of unit-name lists:
      units          — every service installed or left-as-is in this run
                       (services of skipped workspaces are NOT included)
      enable_now     — to `systemctl enable --now` (normal enable: true services)
      start_only     — to `systemctl start` only (enable: false services)
      restart        — explicit_stop services reinstalled because config changed
      enable_only    — explicit_stop services left as-is but enable: true
                       (symlink-only enable; matches what `make enable` does)
      deferred_start — explicit_start services (not started unless -a/--all)
      skipped        — services skipped because setup scripts were missing
    """
    systemd_cfg = config["systemd"]
    runtime_cfg = config["runtime"]
    unit_names: List[str] = []
    enabled_unit_names: List[str] = []
    start_only_names: List[str] = []
    deferred_start: List[str] = []
    restart_names: List[str] = []  # explicit_stop services reinstalled because their config changed
    enable_only_names: List[str] = []  # explicit_stop left as-is, enable: true -> enable (no start)
    skipped_names: List[str] = []  # services skipped because setup scripts are missing

    unit_dir = Path(systemd_cfg.get("unit_dir", "/etc/systemd/system"))
    wanted_by = systemd_cfg.get("wanted_by", "multi-user.target")

    log(f"Writing unit files to: {unit_dir}")

    for ws_key in workspace_keys:
        workspace_cfg = config["workspaces"][ws_key]
        workspace_path = Path(workspace_cfg["path"])
        setup_script_rel = workspace_cfg.get("setup_script")
        setup_scripts = workspace_cfg.get("setup_scripts")
        ros_domain_id = workspace_cfg.get("ros_domain_id")
        services = workspace_cfg.get("services", [])

        if not services:
            log(f"Workspace {ws_key} has no services.")
            continue

        validate_workspace_for_install(workspace_path)
        defined_unit_names = {svc["unit_name"] for svc in services}

        for svc in services:
            unit_name = svc["unit_name"]
            description = svc.get("description", unit_name)
            launch_command = svc["launch_command"]
            depends_on = svc.get("depends_on", [])
            service_options = svc.get("service_options", [])
            use_root = bool(svc.get("use_root", False))
            enable = bool(svc.get("enable", True))
            explicit_start = bool(svc.get("explicit_start", False))
            explicit_stop = bool(svc.get("explicit_stop", False))
            service_setup_script = svc.get("setup_script")
            service_setup_scripts = svc.get("setup_scripts")

            # Only the scripts this service actually sources are checked:
            # a service-level override (typical for globally installed
            # packages, e.g. /opt/ros/<distro>/setup.bash) must not depend
            # on this workspace being built.
            missing_scripts = _missing_setup_scripts(workspace_path, workspace_cfg, svc)
            if missing_scripts:
                for s in missing_scripts:
                    warn(f"Setup script not found: {s}")
                warn(
                    f"Skipping {unit_name}. If it runs a globally installed "
                    "package, give the service its own setup_script (e.g. "
                    "`setup_script: /opt/ros/<distro>/setup.bash`, or "
                    "`setup_scripts: []` to source nothing); if it needs this "
                    "workspace, build it first (colcon build)."
                )
                skipped_names.append(unit_name)
                continue

            if not isinstance(depends_on, list):
                err(f"Service {unit_name} has invalid depends_on: expected a list.")
                sys.exit(1)

            for dep_unit in depends_on:
                if dep_unit == unit_name:
                    err(f"Service {unit_name} cannot depend on itself in depends_on.")
                    sys.exit(1)
                if dep_unit not in defined_unit_names:
                    err(
                        f"Service {unit_name} depends on undefined service: {dep_unit}. "
                        f"Ensure it exists in the same workspace.services list."
                    )
                    sys.exit(1)

            unit_content = build_unit_content(
                description=description,
                workspace_path=workspace_path,
                setup_script_rel=setup_script_rel,
                setup_scripts=setup_scripts,
                launch_command=launch_command,
                depends_on=depends_on,
                service_options=service_options,
                use_root=use_root,
                runtime=runtime_cfg,
                wanted_by=wanted_by,
                ros_domain_id=ros_domain_id,
                service_setup_script=service_setup_script,
                service_setup_scripts=service_setup_scripts,
            )

            unit_file = unit_dir / unit_name

            # explicit_stop services: leave them running unless their config actually
            # changed; if it did, prompt before reinstalling/restarting (-f skips, -a bypasses).
            changed_explicit_stop = False
            if explicit_stop and not include_explicit:
                if not _should_reinstall_explicit_stop(unit_file, unit_content, unit_name, force):
                    unit_names.append(unit_name)  # still listed for status/logs
                    if enable:
                        # Enable is a symlink-only operation: it cannot disturb the
                        # running process, and `make enable` already includes
                        # explicit_stop services — so apply/update align with it.
                        enable_only_names.append(unit_name)
                    continue
                changed_explicit_stop = True

            if not check_and_prompt_for_modifications(unit_file, unit_name, force=force):
                err(f"Operation cancelled during processing of {unit_name}.")
                sys.exit(1)

            unit_file.write_text(unit_content, encoding="utf-8")
            os.chmod(unit_file, 0o644)

            record_update(unit_name, unit_content, config_path)

            unit_names.append(unit_name)
            if include_explicit or not explicit_start:
                if enable:
                    enabled_unit_names.append(unit_name)
                else:
                    start_only_names.append(unit_name)
                log(f"Written: {unit_file} (enable={enable})")
            else:
                deferred_start.append(unit_name)
                log(f"Written: {unit_file} (explicit_start: not started)")

            if changed_explicit_stop:
                # Reinstalled because its config changed -> restart so the change takes effect.
                restart_names.append(unit_name)

    run_cmd(["systemctl", "daemon-reload"])
    log("systemd daemon-reload completed.")
    if announce:
        log("Install finished (not started, not enabled).")
        log("Run 'apply' or 'update' to start and enable services.")
    if deferred_start:
        log(
            "explicit_start services installed but not started "
            f"(use -a/--all to start them): {', '.join(deferred_start)}"
        )
    if skipped_names:
        warn(
            f"Skipped (setup script missing): {', '.join(skipped_names)} "
            "(see warnings above)."
        )
    return {
        "units": unit_names,
        "enable_now": enabled_unit_names,
        "start_only": start_only_names,
        "restart": restart_names,
        "enable_only": enable_only_names,
        "deferred_start": deferred_start,
        "skipped": skipped_names,
    }


def install_start_enable(config: Dict[str, Any], workspace_keys: List[str], config_path: str = "", include_explicit: bool = False, force: bool = False) -> None:
    """Install services, then start and enable them (respecting explicit_start + enable)."""
    result = install_only(
        config, workspace_keys, config_path,
        include_explicit=include_explicit, force=force, announce=False,
    )
    unit_names = result["units"]
    enable_now_names = result["enable_now"]
    start_only_names = result["start_only"]
    restart_names = result["restart"]
    enable_only_names = result["enable_only"]

    if enable_now_names:
        log("Enabling and starting services...")
        run_cmd(["systemctl", "enable", "--now", *enable_now_names])

    if enable_only_names:
        # explicit_stop left as-is: enable for boot only (symlink, no start),
        # matching what `make enable` does for explicit_stop services.
        log(
            "Enabling without starting (explicit_stop left as-is): "
            f"{', '.join(enable_only_names)}"
        )
        run_cmd(["systemctl", "enable", *enable_only_names])

    if start_only_names:
        log(f"Starting without enable: {', '.join(start_only_names)}")
        run_cmd(["systemctl", "start", *start_only_names])

    if restart_names:
        # explicit_stop services whose config changed (and were confirmed/forced) -> apply the change.
        log(f"Restarting changed explicit_stop services: {', '.join(restart_names)}")
        run_cmd(["systemctl", "restart", *restart_names])

    started = set(enable_now_names) | set(start_only_names) | set(restart_names)
    if started:
        log("Completed: services are started.")
    else:
        log("Completed: no services were started (see notes below).")
    if start_only_names:
        log(f"Note: {', '.join(start_only_names)} will NOT auto-start on boot (enable=false).")
    if enable_only_names:
        log(
            f"Note: {', '.join(enable_only_names)} enabled for boot but NOT started "
            "(explicit_stop left as-is; start it on demand if needed)."
        )
    deferred_start = result["deferred_start"]
    if deferred_start:
        log(
            f"Note: {', '.join(deferred_start)} NOT started (explicit_start; "
            "start on demand or use -a/--all)."
        )
    skipped_names = result["skipped"]
    if skipped_names:
        log(
            f"Note: {', '.join(skipped_names)} NOT installed (setup script "
            "missing — see warnings above)."
        )
    other_not_started = [
        u for u in unit_names
        if u not in started and u not in enable_only_names
        and u not in deferred_start
    ]
    if other_not_started:
        log(f"Note: {', '.join(other_not_started)} NOT started.")
    if unit_names:
        log(f"Check status with: systemctl status {' '.join(unit_names)}")


def get_workspace_unit_names(config: Dict[str, Any], workspace_keys: List[str]) -> List[str]:
    """Get configured unit names for the selected workspace."""
    unit_names = []
    for ws_key in workspace_keys:
        workspace_cfg = config["workspaces"][ws_key]
        services = workspace_cfg.get("services", [])
        unit_names.extend(svc["unit_name"] for svc in services)
    return unit_names


def _service_flags(config: Dict[str, Any], workspace_keys: List[str]):
    """Yield (unit_name, explicit_start, explicit_stop) for each selected service."""
    for ws_key in workspace_keys:
        services = config.get("workspaces", {}).get(ws_key, {}).get("services", [])
        for svc in services:
            yield (
                svc["unit_name"],
                bool(svc.get("explicit_start", False)),
                bool(svc.get("explicit_stop", False)),
            )


def _explicit_stop_units(config: Dict[str, Any], workspace_keys: List[str]) -> set:
    """Set of currently-defined unit names marked explicit_stop."""
    return {name for name, _start, stop in _service_flags(config, workspace_keys) if stop}


def _select_for_stop(config: Dict[str, Any], workspace_keys: List[str], include_explicit: bool):
    """Partition selected services into (all, to_remove, skipped) by explicit_stop."""
    all_names: List[str] = []
    to_remove: List[str] = []
    skipped: List[str] = []
    for name, _start, stop in _service_flags(config, workspace_keys):
        all_names.append(name)
        if (not stop) or include_explicit:
            to_remove.append(name)
        else:
            skipped.append(name)
    return all_names, to_remove, skipped


def parse_units_from_makefile(makefile_path: Path) -> List[str]:
    """Parse the UNITS variable from an existing Makefile."""
    if not makefile_path.exists():
        return []

    for raw_line in makefile_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line.startswith("UNITS :="):
            units_text = line.split(":=", 1)[1].strip()
            return [item for item in units_text.split() if item]

    return []


def _confirm_unit_file_changes(unit_dir: Path, unit_names: List[str], force: bool) -> None:
    for unit_name in unit_names:
        if not check_and_prompt_for_modifications(unit_dir / unit_name, unit_name, force=force):
            err(f"Operation cancelled during processing of {unit_name}.")
            sys.exit(1)


def remove_units(unit_dir: Path, unit_names: List[str], force: bool = False) -> None:
    """Disable/stop and remove specified unit files if they exist."""
    if not unit_names:
        return

    _confirm_unit_file_changes(unit_dir, unit_names, force)
    log(f"Disabling and stopping removed units: {' '.join(unit_names)}")
    subprocess.run(["systemctl", "disable", "--now", *unit_names], check=False)

    for unit_name in unit_names:
        unit_file = unit_dir / unit_name

        if unit_file.exists():
            unit_file.unlink()
            log(f"Removed stale unit file: {unit_file}")

        record_uninstall(unit_name)

    run_cmd(["systemctl", "daemon-reload"])
    subprocess.run(["systemctl", "reset-failed"], check=False)


def sync_update(
    config: Dict[str, Any], workspace_keys: List[str], config_path: str = "",
    include_explicit: bool = False, force: bool = False, *, cleanup_stale: bool = True,
) -> None:
    """Stop old units, remove stale units, then install/start/enable current units.

    Stale cleanup is scoped to units previously installed by THIS config (matched
    via the .origin sidecar), so updating one ros2_services.yaml never removes
    units that belong to another directory's config. explicit_stop services
    currently defined are left running during the stop-previous step unless
    `include_explicit` is set.
    """
    systemd_cfg = config["systemd"]
    unit_dir = Path(systemd_cfg.get("unit_dir", "/etc/systemd/system"))

    current_units = set(get_workspace_unit_names(config, workspace_keys))
    previous_units = tracked_units_for_config(config_path)

    ready = set()
    for key in workspace_keys:
        workspace = config["workspaces"][key]
        services = workspace.get("services", [])
        if not services:
            continue
        path = Path(workspace["path"])
        validate_workspace_for_install(path)
        for service in services:
            if not _missing_setup_scripts(path, workspace, service):
                ready.add(service["unit_name"])

    guarded = set() if include_explicit else _explicit_stop_units(config, workspace_keys)
    stop_previous = [unit for unit in previous_units if unit in ready - guarded]

    if stop_previous:
        log(f"Stopping previous units before update: {' '.join(stop_previous)}")
        subprocess.run(["systemctl", "stop", *stop_previous], check=False)

    stale_units = sorted(set(previous_units) - current_units) if cleanup_stale else []
    if stale_units:
        remove_units(unit_dir, stale_units, force=force)
    else:
        log("No stale units detected for this config.")

    install_start_enable(
        config, workspace_keys, config_path,
        include_explicit=include_explicit, force=force,
    )


def uninstall(config: Dict[str, Any], workspace_keys: List[str], include_explicit: bool = False, force: bool = False) -> None:
    """Uninstall services for the selected workspaces.

    Services marked explicit_stop are left running/installed unless `include_explicit`.
    """
    systemd_cfg = config["systemd"]
    unit_dir = Path(systemd_cfg.get("unit_dir", "/etc/systemd/system"))

    all_names, to_remove, skipped = _select_for_stop(
        config, workspace_keys, include_explicit
    )

    if not all_names:
        log("No services to uninstall.")
        return
    if not to_remove:
        log(
            "Nothing to uninstall (all services are explicit_stop; use -a/--all): "
            f"{', '.join(all_names)}"
        )
        return
    if skipped:
        log(f"Keeping explicit_stop services (use -a/--all to remove): {', '.join(skipped)}")

    _confirm_unit_file_changes(unit_dir, to_remove, force)
    log("Stopping and disabling services (if present)...")
    subprocess.run(["systemctl", "disable", "--now", *to_remove], check=False)

    log("Removing unit files...")
    for unit_name in to_remove:
        unit_file = unit_dir / unit_name

        if unit_file.exists():
            unit_file.unlink()
            log(f"Removed: {unit_file}")

        record_uninstall(unit_name)

    run_cmd(["systemctl", "daemon-reload"])
    subprocess.run(["systemctl", "reset-failed"], check=False)
    log("Uninstall completed.")
