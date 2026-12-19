# Bash completion for ros2-systemd-manager
_ros2_systemd_manager_unquote_path() {
    local path=$1
    case "$path" in
        \'*\'|\"*\") path=${path#?}; path=${path%?} ;;
        \'*|\"*) path=${path:1} ;;
    esac
    printf '%s' "${path//\\ / }"
}

_ros2_systemd_manager() {
    local readline_word=${2-} raw gap remaining word i last
    local action="" target="" config="" value_option="" options=""
    local cur assignment="" replacement_prefix="" candidate mode="" source=""
    local config_given=0 dds_given=0 completion_given=0 options_ended=0
    local -a words=("${COMP_WORDS[0]}") config_args=(completion _workspace-keys) candidates
    COMPREPLY=()

    # Readline normally splits option=value around "=". Rejoin adjacent pieces
    # for parsing and remember the fragment Readline will actually replace.
    remaining=${COMP_LINE#*"${words[0]}"}
    for ((i=1; i<=COMP_CWORD; i++)); do
        raw=${COMP_WORDS[i]-}
        if (( i == COMP_CWORD )) && [[ $raw != = ]]; then
            raw=$readline_word
        fi
        last=$((${#words[@]} - 1))
        gap=${remaining%%"$raw"*}
        if [[ -n $raw && -z $gap && ( $raw == = || ${words[last]} == *= ) ]]; then
            words[last]+=$raw
        else
            words+=("$raw")
        fi
        remaining=${remaining#*"$raw"}
    done
    last=$((${#words[@]} - 1))
    cur=${words[last]}
    replacement_prefix=${cur%"$readline_word"}

    for ((i=1; i<last; i++)); do
        word=${words[i]}
        if [[ -n $value_option ]]; then
            case "$value_option" in
                -c|--config) config=$word; config_given=1 ;;
            esac
            value_option=""
            if [[ $word != -* || $word == -[0-9]* ]]; then
                continue
            fi
        fi
        if (( ! options_ended )); then
            case "$word" in
                --) options_ended=1; continue ;;
                -c|--config|-w|--workspace-key) value_option=$word; continue ;;
                -c=*|--config=*) config=${word#*=}; config_given=1; continue ;;
                -d|--domain-id|-r|--rmw|-l|--localhost-only)
                    value_option=$word; dds_given=1; continue ;;
                -d=*|--domain-id=*|-r=*|--rmw=*|-l=*|--localhost-only=*)
                    dds_given=1; continue ;;
                --completion) value_option=$word; completion_given=1; continue ;;
                --completion=*) completion_given=1; continue ;;
                -*) continue ;;
            esac
        fi
        if [[ -z $action ]]; then
            action=$word
        else
            target=$word
        fi
    done

    if [[ $action == completion ]]; then
        if [[ $cur != -* && -z $target && -z $value_option ]]; then
            options="bash"
        fi
    elif (( ! options_ended )); then
        if [[ -z $value_option ]]; then
            case "$cur" in
                -c=*|--config=*|-w=*|--workspace-key=*|-r=*|--rmw=*|\
                -l=*|--localhost-only=*|-d=*|--domain-id=*|--completion=*)
                    value_option=${cur%%=*}
                    assignment=$value_option=
                    cur=${cur#*=} ;;
            esac
        fi
        case "$value_option" in
            -c|--config) mode=yaml ;;
            -w|--workspace-key) mode=workspaces ;;
            -l|--localhost-only) options="0 1" ;;
            -r|--rmw) options="cyclonedds fastrtps" ;;
            --completion)
                if [[ $action == set ]] && (( ! dds_given )); then
                    options="on off"
                fi ;;
            "")
                if [[ $cur == -* ]]; then
                    options="-h --help -v --version"
                    case "$action" in
                        init) options+=" -c --config -f --force" ;;
                        install|apply|update|uninstall)
                            options+=" -c --config -w --workspace-key -g --global -a --all -f --force" ;;
                        makefile) options+=" -c --config" ;;
                        list) options+=" -c --config -w --workspace-key -g --global" ;;
                        add) options+=" -c --config -w --workspace-key -a --all -u --update -f --force" ;;
                        set)
                            options+=" -n --dry-run -f --force"
                            if (( ! completion_given )); then
                                options+=" -d --domain-id -r --rmw -l --localhost-only"
                            fi
                            if (( ! dds_given )); then
                                options+=" --completion"
                            fi ;;
                    esac
                elif [[ -z $action ]]; then
                    options="init install apply update uninstall makefile list add upgrade set completion"
                fi ;;
        esac
    fi
    if [[ -z $value_option && $action == add && -z $target ]] &&
       { [[ $cur != -* ]] || (( options_ended )); }; then
        mode=directories
    fi

    case "$mode" in
        yaml|directories)
            compopt -o filenames 2>/dev/null || :
            cur=$(_ros2_systemd_manager_unquote_path "$cur")
            if [[ $mode == directories ]]; then
                [[ $cur != . ]] || cur=./
                source=-d
            else
                source=-f
            fi
            while IFS= read -r candidate; do
                case "${candidate##*/}" in
                    .|..) continue ;;
                esac
                if [[ -d $candidate || $candidate == "~/"* && -d $HOME/${candidate:2} ]]; then
                    # Readline adds "/" itself for a bare directory candidate.
                    if [[ -n $assignment && -z $replacement_prefix ]]; then
                        candidate+=/
                        compopt -o nospace 2>/dev/null || :
                    fi
                elif [[ $mode == yaml && $candidate != *.yaml && $candidate != *.yml ]]; then
                    continue
                fi
                candidate=$assignment$candidate
                COMPREPLY+=("${candidate#"$replacement_prefix"}")
            done < <(compgen "$source" -- "$cur")
            ;;
        workspaces)
            if (( config_given )); then
                config=$(_ros2_systemd_manager_unquote_path "$config")
                config_args+=("--config=$config")
            fi
            cur=$(_ros2_systemd_manager_unquote_path "$cur")
            while IFS= read -r -d '' candidate; do
                if [[ $candidate == "$cur"* ]]; then
                    candidate=$assignment$candidate
                    printf -v candidate '%q' "${candidate#"$replacement_prefix"}"
                    COMPREPLY+=("$candidate")
                fi
            done < <(command "${words[0]}" "${config_args[@]}" 2>/dev/null)
            ;;
        *)
            if [[ -n $options ]]; then
                IFS=' ' read -r -a candidates <<< "$options"
                for candidate in "${candidates[@]}"; do
                    if [[ $candidate == "$cur"* ]]; then
                        candidate=$assignment$candidate
                        COMPREPLY+=("${candidate#"$replacement_prefix"}")
                    fi
                done
            fi ;;
    esac
    return 0
}
complete -F _ros2_systemd_manager ros2-systemd-manager
