_ACTIONS = (
    "init", "install", "apply", "update", "uninstall", "makefile", "list",
    "add", "upgrade", "set", "completion",
)


def bash_completion() -> str:
    """Generate a Bash completion function that runs no external commands."""
    return _BASH.replace("@ACTIONS@", " ".join(_ACTIONS)).replace("@PATTERNS@", "|".join(_ACTIONS))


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
                    set) options+=" -d --domain-id -r --rmw -l --localhost-only -n --dry-run -f --force" ;;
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
