import os
import stat
import tempfile
from pathlib import Path

from .runtime import log


_ACTIONS = (
    "init", "install", "apply", "update", "uninstall", "makefile", "list",
    "add", "upgrade", "set", "completion",
)
_MANAGED_HEADER = b"# Managed by ros2-systemd-manager set --completion\n"


def bash_completion() -> str:
    """Generate a Bash completion function that runs no external commands."""
    return _BASH.replace("@ACTIONS@", " ".join(_ACTIONS)).replace("@PATTERNS@", "|".join(_ACTIONS))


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


_BASH = r"""# Bash completion for ros2-systemd-manager
_ros2_systemd_manager() {
    local cur="${COMP_WORDS[COMP_CWORD]}" prev="${COMP_WORDS[COMP_CWORD-1]}"
    local action="" word options i
    COMPREPLY=()
    for ((i=1; i<COMP_CWORD; i++)); do
        word=${COMP_WORDS[i]}
        case "$word" in
            -c|--config|-w|--workspace-key) ((i+=1)) ;;
            @PATTERNS@)
                action=$word
                break ;;
        esac
    done
    case "$prev" in
        -c|--config)
            compopt -o filenames 2>/dev/null
            mapfile -t COMPREPLY < <(compgen -f -- "$cur")
            return ;;
        -l|--localhost-only) options="0 1" ;;
        -r|--rmw) options="cyclonedds fastrtps" ;;
        --completion) options="on off" ;;
        -d|--domain-id|-w|--workspace-key) return ;;
        *)
            if [[ $cur == -* ]]; then
                options="-h --help -v --version"
                case "$action" in
                    init) options+=" -c --config -f --force" ;;
                    install|apply|update|uninstall)
                        options+=" -c --config -w --workspace-key -g --global -a --all -f --force" ;;
                    makefile) options+=" -c --config" ;;
                    list) options+=" -c --config -w --workspace-key -g --global" ;;
                    add) options+=" -c --config -w --workspace-key -a --all -u --update -f --force" ;;
                    set) options+=" -d --domain-id -r --rmw -l --localhost-only -n --dry-run -f --force --completion" ;;
                esac
            else
                case "$action" in
                    "") options="@ACTIONS@" ;;
                    completion) options="bash" ;;
                    add)
                        compopt -o filenames 2>/dev/null
                        mapfile -t COMPREPLY < <(compgen -d -- "$cur")
                        return ;;
                esac
            fi ;;
    esac
    mapfile -t COMPREPLY < <(compgen -W "$options" -- "$cur")
}
complete -F _ros2_systemd_manager ros2-systemd-manager
"""
