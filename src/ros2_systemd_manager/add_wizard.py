"""The ``add`` wizard: discover ROS 2 services interactively and write them.

Run via the CLI ``add`` action. Discovers packages, launch files, executables,
arguments and config files through :mod:`ros_introspect`, prompts the user via
:mod:`tui`, resolves overwrite conflicts, then writes the resulting service
entries into ``ros2_services.yaml`` (comment-preserving) and optionally chains
into ``update`` (``-u``).
"""
import os
import re
import shlex
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import resolve_workspace_keys, validate_config
from .makefile_gen import write_makefile
from .runtime import err, log


# --------------------------------------------------------------------------- #
# workspace setup-script resolution
# --------------------------------------------------------------------------- #
def _workspace_setup_scripts(workspace_cfg: Dict[str, Any], workspace_path: Path) -> List[Path]:
    """Resolve a workspace's setup_script(s) to absolute paths."""
    scripts: List[Path] = []
    setup_scripts = workspace_cfg.get("setup_scripts")
    setup_script = workspace_cfg.get("setup_script")
    if setup_scripts:
        for s in setup_scripts:
            p = Path(s)
            scripts.append(p if p.is_absolute() else workspace_path / p)
    elif setup_script:
        p = Path(setup_script)
        scripts.append(p if p.is_absolute() else workspace_path / setup_script)
    return scripts


# --------------------------------------------------------------------------- #
# main entry
# --------------------------------------------------------------------------- #
def run_add(args, config: Dict[str, Any], config_path) -> None:
    # Lazy imports keep CLI startup light for non-add actions.
    try:
        from . import config_edit, ros_introspect, tui
    except ImportError as exc:  # pragma: no cover - dependency guard
        err(
            "This installation is missing required dependencies "
            "(questionary / ruamel.yaml). Reinstall with: "
            "pip install --force-reinstall ros2-systemd-manager"
        )
        err(f"({exc})")
        sys.exit(1)

    config_path = Path(config_path).resolve()
    if not config_path.stat().st_mode & 0o222 or not (
        os.access(config_path, os.W_OK) and os.access(config_path.parent, os.W_OK)
    ):
        raise PermissionError(f"Config is read-only: {config_path}. Use a writable config to add services.")
    original = config_path.read_bytes()
    workspace_keys = resolve_workspace_keys(args.workspace_key, config)
    workspaces = {key: config["workspaces"][key] for key in workspace_keys}
    workspace_paths = {k: Path(v["path"]) for k, v in workspaces.items()}

    log("Discovering ROS 2 packages…")
    try:
        targets = _resolve_targets(args, workspaces, workspace_paths, ros_introspect, tui)
    except ros_introspect.RosIntrospectError as exc:
        raise ValueError(str(exc)) from exc
    if not targets:
        log("Nothing selected.")
        return

    decisions: Dict[str, bool] = {}  # sticky: "overwrite"->True / "skip"->False
    planned: Dict[str, Tuple[str, Dict[str, Any], bool]] = {}
    existing = {
        name: ws_key
        for ws_key in config["workspaces"]
        for name in _existing_unit_names(config, ws_key)
    }
    for pkg, ws_key in targets:
        svc = _build_service_for_package(
            pkg, ws_key, workspaces[ws_key], workspace_paths[ws_key],
            ros_introspect, tui,
        )
        if svc is None:
            continue
        name = svc["unit_name"]
        owner = planned[name][0] if name in planned else existing.get(name)
        if owner is not None and owner != ws_key:
            err(f"{name} already belongs to workspace {owner}. Choose a unique unit name.")
            continue
        if owner is not None and not _decide_overwrite(name, decisions, tui):
            log(f"Skipping {name} (already exists).")
            continue
        planned[name] = (ws_key, svc, name in existing)

    entries = list(planned.values())
    if not entries:
        log("No services to add.")
        return

    _preview(entries)
    if not tui.confirm("Write these entries to the config?", default=True):
        log("Aborted — no changes written.")
        return

    updated = _write_entries(config_path, entries, config_edit, original)
    log(f"Wrote {len(entries)} service entry(ies) to {config_path}.")

    try:
        write_makefile(updated, config_path)
    except OSError as exc:
        retry = ["ros2-systemd-manager", "makefile", "--config", str(config_path)]
        if isinstance(exc, PermissionError) and os.geteuid() != 0:
            retry.insert(0, "sudo")
        err(f"Configuration saved to {config_path}. Makefile refresh failed: {exc}")
        err(f"After fixing the error, run `{shlex.join(retry)}` to regenerate the Makefile.")
        if args.update:
            err("Service deployment was skipped.")
        raise SystemExit(1) from exc
    if args.update:
        _run_update_chain(args, config_path, updated, entries)


# --------------------------------------------------------------------------- #
# target resolution
# --------------------------------------------------------------------------- #
def _resolve_targets(args, workspaces, workspace_paths, ros_introspect, tui):
    def packages(ws_key):
        setup = _workspace_setup_scripts(workspaces[ws_key], workspace_paths[ws_key])
        return ros_introspect.list_workspace_packages(setup, workspace_paths[ws_key])

    scope = list(workspaces)
    if args.target:
        path = Path(args.target).expanduser()
        if "/" in args.target or path.exists():
            owner = ros_introspect.find_owning_workspace(workspace_paths, path)
            if args.all and owner and path.resolve() == workspace_paths[owner].resolve():
                scope = [owner]
            else:
                pkg, ws_key = ros_introspect.resolve_package_path(workspace_paths, path)
                return [(pkg, ws_key)]
        else:
            matches = []
            errors = []
            for ws_key in scope:
                try:
                    if args.target in packages(ws_key):
                        matches.append(ws_key)
                except ros_introspect.RosIntrospectError as exc:
                    errors.append(str(exc))
            if not matches:
                hint = f" {errors[0]}" if errors else " Use a service-level setup_script for a global package."
                raise ros_introspect.RosIntrospectError(
                    f"Package '{args.target}' is not installed in a selected workspace.{hint}"
                )
            ws_key = _choose_workspace(matches, tui)
            return [(args.target, ws_key)] if ws_key else []
    if args.all:
        targets = []
        for ws_key in scope:
            pkgs = packages(ws_key)
            log(f"Workspace {ws_key}: {len(pkgs)} package(s).")
            targets.extend((pkg, ws_key) for pkg in pkgs)
        return targets
    ws_key = _choose_workspace(scope, tui)
    if ws_key is None:
        return []
    pkgs = packages(ws_key)
    if not pkgs:
        log(f"No workspace-local packages found in {ws_key}.")
    return [(pkg, ws_key) for pkg in tui.multi_select(f"Select packages to add ({ws_key})", pkgs)]


def _choose_workspace(keys, tui) -> Optional[str]:
    if len(keys) == 1:
        return keys[0]
    return tui.single_select("Which workspace?", keys)


# --------------------------------------------------------------------------- #
# per-package service construction
# --------------------------------------------------------------------------- #
def _build_service_for_package(
    pkg, ws_key, wcfg, ws_path, ros_introspect, tui
) -> Optional[Dict[str, Any]]:
    setup = _workspace_setup_scripts(wcfg, ws_path)
    try:
        launch_files = ros_introspect.list_launch_files(setup, pkg)
        execs = ros_introspect.list_executables(setup, pkg)
    except ros_introspect.RosIntrospectError as exc:
        err(f"Could not introspect {pkg}: {exc}")
        return None

    choices: List[str] = []
    kind: Dict[str, Tuple[str, str]] = {}
    basename_counts = Counter(path.name for path in launch_files)
    for lf in launch_files:
        # ros2 launch can resolve a unique basename recursively. Use a full
        # path for duplicates so the selected file is unambiguous.
        name = lf.name if basename_counts[lf.name] == 1 else str(lf)
        label = f"launch: {name}"
        choices.append(label)
        kind[label] = ("launch", name)
    for ex in execs:
        label = f"run: {ex}"
        choices.append(label)
        kind[label] = ("run", ex)
    if not choices:
        err(f"Package {pkg} has no launch files or executables; skipping.")
        return None

    chosen = tui.single_select(f"[{pkg}] choose how to run it", choices, allow_skip=True)
    if not chosen:
        return None
    verb, name = kind[chosen]
    if verb == "launch":
        launch_command = _build_launch_command(setup, pkg, name, ros_introspect, tui)
        if launch_command is None:
            return None
        default_unit = f"ros2-{pkg}.service"
        default_desc = pkg
    else:
        exec_name = name
        launch_command = _build_run_command(setup, pkg, exec_name, ros_introspect, tui)
        default_unit = f"ros2-{pkg}-{exec_name}.service"
        default_desc = f"{pkg} ({exec_name})"

    unit_name = tui.text_with_default("unit_name", default=default_unit)
    while not re.fullmatch(r"[A-Za-z0-9_.@-]+\.service", unit_name) or unit_name.startswith("-"):
        err("Enter a unit name ending in .service using letters, digits, ., _, @ or -.")
        unit_name = tui.text_with_default("unit_name", default=default_unit)
    description = tui.text_with_default("description", default=default_desc)
    return {"unit_name": unit_name, "description": description, "launch_command": launch_command}


def _build_launch_command(setup, pkg, basename, ros_introspect, tui) -> Optional[str]:
    tokens = ["ros2", "launch", basename] if Path(basename).is_absolute() else [
        "ros2", "launch", pkg, basename,
    ]
    try:
        args_list = ros_introspect.launch_arguments(setup, pkg, basename)
    except ros_introspect.RosIntrospectError as exc:
        err(f"Could not read launch arguments for {basename}, skipping {pkg}. {exc}")
        return None
    for a in args_list:
        name = a["name"]
        default = a.get("default")
        required = a.get("required", False)
        desc = a.get("description", "")
        value = tui.text_with_default(name, default=default, required=required, description=desc)
        if value or default == "":
            tokens.append(f"{name}:={value}")
    return shlex.join(tokens)


def _build_run_command(setup, pkg, exec_name, ros_introspect, tui) -> str:
    params = tui.manual_params_input()
    config_file = _choose_config_file(setup, pkg, ros_introspect, tui)
    parts = ["ros2", "run", pkg, exec_name]
    ros_args: List[str] = []
    for p in params:
        ros_args.extend(("-p", p))
    if config_file:
        ros_args.extend(("--params-file", config_file))
    if ros_args:
        parts.extend(("--ros-args", *ros_args))
    return shlex.join(parts)


def _choose_config_file(setup, pkg, ros_introspect, tui) -> Optional[str]:
    try:
        files = ros_introspect.list_config_files(setup, pkg)
    except ros_introspect.RosIntrospectError:
        return None
    if not files:
        return None
    labels = [f.name for f in files]
    chosen = tui.single_select(
        f"[{pkg}] add a config file? (optional)", ["(none)", *labels]
    )
    if not chosen or chosen == "(none)":
        return None
    match = next((f for f in files if f.name == chosen), None)
    if match is None:
        return None
    return str(match)


# --------------------------------------------------------------------------- #
# conflict resolution
# --------------------------------------------------------------------------- #
def _existing_unit_names(config: Dict[str, Any], ws_key: str) -> set:
    services = config.get("workspaces", {}).get(ws_key, {}).get("services", []) or []
    return {s.get("unit_name") for s in services if isinstance(s, dict)}


def _decide_overwrite(unit_name, decisions: Dict[str, bool], tui) -> bool:
    if "mode" in decisions:
        return decisions["mode"]
    choice = tui.single_select(
        f"'{unit_name}' already exists. What now?",
        ["Overwrite this", "Always overwrite", "Skip this", "Always skip"],
    )
    if choice == "Overwrite this":
        return True
    if choice == "Always overwrite":
        decisions["mode"] = True
        return True
    if choice == "Always skip":
        decisions["mode"] = False
        return False
    return False  # Skip this


# --------------------------------------------------------------------------- #
# preview / write / update chain
# --------------------------------------------------------------------------- #
def _preview(entries) -> None:
    print("\nPlanned services:")
    for ws_key, svc, _ in entries:
        print(f"  [{ws_key}] {svc['unit_name']}")
        print(f"      description: {svc.get('description', '')}")
        print(f"      launch_command: {svc['launch_command']}")


def _write_entries(config_path: Path, entries, config_edit, original: bytes):
    data = config_edit.load_rt(config_path)
    by_ws: Dict[str, List[Tuple[dict, bool]]] = {}
    for ws_key, svc, overwrite in entries:
        by_ws.setdefault(ws_key, []).append((svc, overwrite))
    for ws_key, svcs in by_ws.items():
        config_edit.apply_services(data, ws_key, svcs)
    validate_config(data)
    config_edit.dump_rt(config_path, data, original)
    return data


def _run_update_chain(args, config_path: Path, config, entries) -> None:
    from .systemd_ops import sync_update

    config_id = str(config_path.resolve())
    affected = list(dict.fromkeys(ws_key for ws_key, _, _ in entries))
    log(f"--update: syncing workspaces {', '.join(affected)}")
    sync_update(config, affected, config_id, force=args.force, cleanup_stale=False)
