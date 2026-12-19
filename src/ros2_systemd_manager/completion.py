import os
import stat
import sys
import tempfile
from importlib.resources import files
from pathlib import Path

import yaml

from .runtime import log


_MANAGED_HEADER = b"# Managed by ros2-systemd-manager set --completion\n"


def bash_completion() -> str:
    """Read the Bash completion script bundled with the CLI."""
    return files(__package__).joinpath("ros2-systemd-manager.bash").read_text(encoding="utf-8")


def print_workspace_keys(config_path: Path) -> None:
    """Print NUL-delimited keys for Bash without running config-dependent actions."""
    from .config import resolve_workspace_keys

    try:
        if not config_path.is_file():
            return
        with config_path.open(encoding="utf-8") as config_file:
            config = yaml.safe_load(config_file)
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        return
    if not isinstance(config, dict) or not isinstance(config.get("workspaces"), dict):
        return
    for key in resolve_workspace_keys(None, config):
        if isinstance(key, str) and key and "\0" not in key:
            sys.stdout.buffer.write(os.fsencode(key) + b"\0")


def set_bash_completion(*, enabled: bool, dry_run: bool = False) -> None:
    """Manage the completion file loaded on demand by bash-completion."""
    if os.geteuid() == 0 and os.environ.get("SUDO_USER"):
        raise ValueError("Run 'set --completion' without sudo to configure your own Bash completion.")

    user_dir = os.environ.get("BASH_COMPLETION_USER_DIR")
    if user_dir:
        completion_dir = Path(user_dir)
    else:
        data_home = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
        completion_dir = Path(data_home) / "bash-completion"
    path = completion_dir / "completions" / "ros2-systemd-manager.bash"

    if dry_run:
        log(f"Would {'install' if enabled else 'remove'} Bash completion at {path}")
        return

    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        installed = False
    else:
        if not stat.S_ISREG(mode):
            raise ValueError(f"Expected a regular completion file at {path}")
        with path.open("rb") as existing:
            if existing.readline(len(_MANAGED_HEADER)) != _MANAGED_HEADER:
                raise ValueError(f"The completion file at {path} is managed separately")
        installed = True

    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as directory:
            temporary = Path(directory) / path.name
            temporary.write_bytes(_MANAGED_HEADER + bash_completion().encode("utf-8"))
            temporary.replace(path)
        log(f"Installed Bash completion at {path}")
    elif installed:
        path.unlink(missing_ok=True)
        log(f"Removed Bash completion from {path}. Open a new Bash session to clear loaded completions.")
    else:
        log(f"Bash completion is already off at {path}")
