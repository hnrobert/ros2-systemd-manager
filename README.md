# ROS2 Systemd Manager

[![PyPI version](https://img.shields.io/pypi/v/ros2-systemd-manager)](https://pypi.org/project/ros2-systemd-manager/)
[![Python](https://img.shields.io/pypi/pyversions/ros2-systemd-manager)](https://pypi.org/project/ros2-systemd-manager/)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](./LICENSE)
[![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20systemd-blue)](#installation)

> Turn scattered `ros2 launch ...` commands into reliable, boot-safe systemd services — described in one YAML file.

If you've ever lost a robot stack to a reboot, juggled a dozen terminal tabs, or hand-written `systemctl` unit files only to watch them drift out of sync with reality, this is for you. **ROS2 Systemd Manager** takes a single declarative `ros2_services.yaml` and turns it into real systemd services that:

- **Start on boot** and **restart on crash** — no babysitting required.
- **Track dependencies** (`depends_on`) so your bringup ordering is correct every time.
- **Stay in sync** with your config — `update` reconciles reality with your YAML, and cleans up only what *this* project owns.
- **Give you a `Makefile`** of shortcuts — `make logs`, `make status`, `make restart` …
- Optionally **stamp the ROS DDS environment** (`ROS_DOMAIN_ID` / `RMW_IMPLEMENTATION` / `ROS_LOCALHOST_ONLY`) into your shell profiles.

---

## Highlights

- **One YAML, many services** — workspaces, dependencies, capabilities, CPU affinity, per-service users, all declarative.
- **Easy to use** — `init` creates a config and Makefile, `apply` deploys the services, and the Makefile gives you `make <op>-<service>` for each service and `make <op>-global` for every tracked config.
- **Reconcile, don't replace** — `update` stops old units, removes stale ones, and brings the current set online — scoped to the current directory so you never nuke a *different* project's services.
- **Multi-project friendly** — keep a separate `ros2_services.yaml` per project directory and use `--global` to reach every tracked project.
- **Safe by default** — MD5-tracked unit files, manual-edit detection with diffing + archiving, and a confirmation prompt before overwriting anything you touched by hand.
- **Zero magic** — it writes ordinary systemd unit files you can read, `systemctl status`, and debug like any other service.

## Table of contents

- [ROS2 Systemd Manager](#ros2-systemd-manager)
  - [Highlights](#highlights)
  - [Table of contents](#table-of-contents)
  - [Quick start](#quick-start)
  - [Installation](#installation)
  - [CLI](#cli)
    - [Action reference](#action-reference)
    - [Scoping: current directory vs. `--global`](#scoping-current-directory-vs---global)
  - [Adding services interactively (`add`)](#adding-services-interactively-add)
    - [Bash completion](#bash-completion)
  - [ROS DDS Environment (`set`)](#ros-dds-environment-set)
    - [When to use it](#when-to-use-it)
    - [What gets written](#what-gets-written)
    - [Files touched \& safety](#files-touched--safety)
  - [Init](#init)
  - [YAML reference](#yaml-reference)
    - [`systemd` — unit placement](#systemd--unit-placement)
    - [`runtime` — defaults shared by all services (unless overridden per service)](#runtime--defaults-shared-by-all-services-unless-overridden-per-service)
    - [`workspaces` — a mapping of workspace keys (selectable via `--workspace-key`)](#workspaces--a-mapping-of-workspace-keys-selectable-via---workspace-key)
    - [Service entries (`workspaces.<key>.services[]`)](#service-entries-workspaceskeyservices)
      - [On-demand \& keep-running services](#on-demand--keep-running-services)
    - [`makefile`](#makefile)
    - [Example YAML configuration](#example-yaml-configuration)
    - [Generated unit structure](#generated-unit-structure)
  - [Generated Makefile](#generated-makefile)
  - [File tracking \& safety](#file-tracking--safety)
    - [General safety](#general-safety)
  - [FAQ](#faq)
    - [Foxglove shows topics, but `ros2 topic list` doesn't](#foxglove-shows-topics-but-ros2-topic-list-doesnt)
    - [I ran `set`, but `ros2 topic list` is still empty](#i-ran-set-but-ros2-topic-list-is-still-empty)
    - [Does `update` or `uninstall` touch my *other* projects?](#does-update-or-uninstall-touch-my-other-projects)
    - [How do I run an action across every project at once?](#how-do-i-run-an-action-across-every-project-at-once)
    - [How do I keep a service running when I stop the rest?](#how-do-i-keep-a-service-running-when-i-stop-the-rest)
    - [Where does the tool store its data?](#where-does-the-tool-store-its-data)
    - [A root-owned rc/profile file appeared in my home after a `sudo` run](#a-root-owned-rcprofile-file-appeared-in-my-home-after-a-sudo-run)
  - [Contributing](#contributing)

## Quick start

Install the CLI as shown below, then run these commands in your built ROS 2 workspace.

```bash
ros2-systemd-manager init

# Replace the sample services with yours, or set services: [] and run
# ros2-systemd-manager add to choose packages from the workspace.
make apply SCRIPT="$(command -v ros2-systemd-manager)"

make status
make logs
```

That's it. Your launch tasks now survive reboots and restart themselves on failure.

## Installation

The CLI requires Linux with systemd and Python 3.9 or later. On Ubuntu 24.04,
install into a virtual environment to keep the system Python unchanged.
Install `python3-venv` first if needed.

```bash
python3 -m venv "$HOME/.venvs/ros2-systemd-manager"
"$HOME/.venvs/ros2-systemd-manager/bin/python" -m pip install ros2-systemd-manager
export PATH="$HOME/.venvs/ros2-systemd-manager/bin:$PATH"
ros2-systemd-manager --version
```

For direct root actions from a virtual environment, pass the full executable
path, e.g. `sudo "$(command -v ros2-systemd-manager)" apply`.

## CLI

```bash
ros2-systemd-manager [options] action [target]
```

| Option | Description |
| --- | --- |
| `-v`, `--version` | Show the program's version number and exit. |
| `-c`, `--config PATH` | Path to the YAML config (default: `./ros2_services.yaml`). |
| `-w`, `--workspace-key KEY` | Operate on a single workspace key (default: all workspaces in the config). |
| `-f`, `--force` | **Skip all confirmation prompts** (assume yes): the manual-modification archive prompt, the `set` defaults-confirmation, and `init` overwrite. |
| `-a`, `--all` | Include services marked `explicit_start`/`explicit_stop` in the operation (override the per-service guards). Applies to `install`/`apply`/`update`/`uninstall`. **For `add`: add every package in the workspace** (skip the package picker). |
| `-g`, `--global` | Operate across **all** tracked configs (every directory ever installed), not just the current one. Applies to `install`/`apply`/`update`/`uninstall`/`list`. |
| `-n`, `--dry-run` | With `set`: list the rc/profile files that would change (and the exact lines that would be written) **without modifying anything**. Does not require root. |
| `-u`, `--update` | With `add`: update the affected workspaces after writing the config. Requires root before the wizard starts. |
| `target` (positional) | With `add`: a package path (relative/absolute) or package name to add; omitted → interactive discovery. |
| `-d`, `--domain-id [N]` | `ROS_DOMAIN_ID` for `set` (0–232, default `0`). Bare `-d` applies the default after confirmation. |
| `-r`, `--rmw [NAME]` | RMW for `set`: `cyclonedds` \| `fastrtps` (default `cyclonedds`). Bare `-r` applies the default after confirmation. |
| `-l`, `--localhost-only [0\|1]` | `ROS_LOCALHOST_ONLY` for `set` (default `1`). Bare `-l` applies the default after confirmation. |

These three flags are **orthogonal and compose freely**, e.g. `apply -g -a -f` = every config, every service (including explicit ones), no prompts.

**Actions:** `init` · `install` · `apply` · `uninstall` · `update` · `makefile` · `list` · `add` · `set` · `upgrade` · `completion bash`

### Action reference

- **`init`** — Scaffold a default `ros2_services.yaml` and Makefile in the current directory. Auto-fills `user`/`group`/`home`, sets the workspace key/path to the current directory, and even auto-detects an existing `ROS_DOMAIN_ID` from your shell profiles. Use `--force` to overwrite, or `--config PATH` to write elsewhere.
- **`install`** — Write unit files + `daemon-reload`, **without** starting or enabling (deliberate: stage the files, inspect with `systemctl cat`, then bring them up with `apply`/`update`). A service whose effective setup scripts are missing is **skipped with a warning**, not an error — other services still install. Typical fixes: the service runs a globally installed package → give it its own `setup_script: /opt/ros/<distro>/setup.bash` (or `setup_scripts: []` to source nothing); the workspace just isn't built yet → `colcon build` and re-run. **Requires root.** Current config only (`-g` = every tracked config).
- **`apply`** — Install, then start and enable on boot (`enable: false` services start but won't auto-start; `explicit_start` services aren't started unless `-a`; unchanged `explicit_stop` services are left as-is but still **enabled for boot** when `enable: true` — symlink only, the running process is never touched). **Requires root.** Current config only (`-g` = every tracked config).
- **`update`** — Reconcile systemd with your YAML: stop this config's previously tracked units (skipping `explicit_stop` ones unless `-a`), remove stale ones (tracked for **this** config but no longer defined in it), then bring the current set online and refresh the Makefile. Stale cleanup is **scoped per directory** — updating one project never touches another's units. **Requires root.** `-g` updates every tracked config.
- **`uninstall`** — Stop, disable, remove unit files, `daemon-reload`, `reset-failed`. `explicit_stop` services are left running unless `-a`. **Requires root.** Current config only; `-g` repeats across every tracked config.
- **`makefile`** — Regenerate the Makefile helper only; no systemd changes.
- **`list`** — Print this config's unit names (one per line). `list --global` prints every tracked unit across all configs. Handy on its own and used by the Makefile `-global` targets.
- **`add`** — Interactively discover ROS 2 packages, launch files, executables, arguments, and config files, then write them as services (`ros2_services.yaml`). Optional `target` (path or package name); `-a` adds all packages; `-u` runs `update` afterwards. No root needed unless `-u`. See [Adding services interactively](#adding-services-interactively-add).
- **`set`** — Write selected ROS DDS env vars into shell rc/profile files (only the keys you pass). See [ROS DDS Environment](#ros-dds-environment-set). **Requires root.**
- **`upgrade`** — Self-upgrade via `pip install --upgrade` (adds `--user` automatically when not in a venv and not root).

### Scoping: current directory vs. `--global`

Keep a **separate `ros2_services.yaml` in each project directory**, and every action defaults to the **current directory only**. The tool remembers which config installed each unit (an `.origin` sidecar in its tracking store), so:

- no flag → only the current directory's config.
- **`-g` / `--global`** → every config the tool has ever installed (every directory you've `apply`-ed from).

```bash
sudo ros2-systemd-manager update           # only this project
sudo ros2-systemd-manager update -g        # every tracked project
sudo ros2-systemd-manager uninstall -g     # every tracked project
sudo "$(command -v ros2-systemd-manager)" list --global
```

> **Migration:** units tracked before this feature have no recorded origin. They're left untouched by default `update`/`uninstall` (safe) and still swept by `--global`. Origins attach the next time you `apply`/`update` each config.

## Adding services interactively (`add`)

Instead of hand-writing service entries, run the wizard — it introspects your built ROS 2 workspace via `ros2` and writes the entries for you (comments preserved):

```bash
ros2-systemd-manager add            # pick packages interactively
ros2-systemd-manager add my_pkg     # add one package (path or name)
ros2-systemd-manager add -a         # add every package in the workspace
ros2-systemd-manager add -a .       # add every package in this workspace directory
sudo "$(command -v ros2-systemd-manager)" add -u my_pkg
```

The flow:

1. **Choose packages** — type to filter workspace-local packages, then use Space to select them and Enter to continue. A package name or path selects a single package. Use `-a` to skip the package picker.
2. **Choose how to run each package** — single-select one of its launch files (`share/<pkg>/launch/*`) or `ros2 run` executables (`ros2 pkg executables`).
3. **Parameters**:
   - **Launch file** — `ros2 launch <pkg> <file> --show-args` is parsed for declared arguments; you're prompted for each (default pre-filled, required enforced) and they become `arg:=value` tokens.
   - **Executable** — enter `key:=value` params manually (ROS 2 doesn't expose exec params statically). If the package ships a `config/` directory, you can pick a file to append as `--params-file`.
4. **Name & describe** — confirm/edit the generated `unit_name` (`ros2-<pkg>.service` for launch, `ros2-<pkg>-<exec>.service` for executables) and `description`.
5. **Conflicts** — if a `unit_name` already exists you choose per service: **Overwrite this / Always overwrite / Skip this / Always skip**.
6. **Preview & write** — confirm to save the entries and refresh the Makefile fragment. Overwriting updates the wizard fields and preserves other service settings. With `-u`, the affected workspaces are then deployed.

Example generated entry:

```yaml
- unit_name: ros2-foxglove-bridge.service
  description: foxglove_bridge
  launch_command: ros2 launch foxglove_bridge foxglove_bridge_launch.xml port:=8765
```

Build the workspace with `colcon build` before running the wizard. To deploy a package installed outside the configured workspaces, define a service with its own `setup_script`.

### Bash completion

Run this in Bash, or add it to `~/.bashrc` to enable completion in new sessions.

```bash
source <(ros2-systemd-manager completion bash)
```

Tab completes actions, action-specific flags, config paths and package
directory paths. The Makefile continues to provide service targets such as
`make start-<service>` for Make completion.

## ROS DDS Environment (`set`)

A focused helper that writes (or updates) the ROS DDS variables into **all** relevant shell rc/profile files:

- `ROS_DOMAIN_ID`
- `RMW_IMPLEMENTATION` (resolved from `-r`: `cyclonedds` → `rmw_cyclonedds_cpp`, `fastrtps` → `rmw_fastrtps_cpp`; full `rmw_*_cpp` names pass through)
- `ROS_LOCALHOST_ONLY`

### When to use it

`set` solves the classic "Foxglove shows topics but `ros2 topic list` doesn't" mismatch by aligning your interactive shell's DDS environment with your services'. See the [FAQ](#faq) for the full explanation and one-command fix.

### What gets written

Only the keys you actually request are touched — the rest are left alone.

| Invocation | Behavior |
| --- | --- |
| `set` (no flags) | Prompts to confirm, then writes **all three** defaults. Declining aborts with no changes. |
| `set -d 42 -r fastrtps` | Writes **only** the keys you passed; `ROS_LOCALHOST_ONLY` untouched. No prompt. |
| `set -d` (bare) | Prompts to confirm, then writes **only** that key's default. |
| `set -d 42 -r` | `ROS_DOMAIN_ID=42` (explicit, no prompt) + prompt to confirm the `RMW` default. |

In short: **no flags** → confirm all defaults; **any flag** → only those keys; **bare flag** → confirm that key's default; **explicit value** → applied directly.

```bash
sudo ros2-systemd-manager set                          # confirm, then write all defaults
sudo ros2-systemd-manager set -d 42                    # write only ROS_DOMAIN_ID=42
sudo ros2-systemd-manager set -d 42 -r fastrtps        # domain 42 + Fast DDS only
sudo ros2-systemd-manager set -d 7 -l 0                # domain 7, allow multicast/remote
ros2-systemd-manager set -d 42 --dry-run               # preview which files/lines change, write nothing
```

`--dry-run` (`-n`) is a safe preview: it reports each rc/profile file that would be created or updated and the exact effective line (with annotation) it would receive — without touching the filesystem, and without needing `sudo`. Example output:

```text
[INFO] Dry run — no files will be changed.
  [update ] /home/alice/.bashrc
           update: export ROS_DOMAIN_ID=42  # modified by alice on 2026-07-03 10:00:00 using ros2-systemd-manager
  [create ] /home/alice/.zshrc
           append: export ROS_DOMAIN_ID=42  # modified by alice on 2026-07-03 10:00:00 using ros2-systemd-manager
```

### Files touched & safety

The tool updates `.bashrc`, `.zshrc`, `.profile` and the existing Bash login file
(`.bash_profile` or `.bash_login`) for the invoking user, the effective user
and `/root`. It also updates `/etc/profile` and `/etc/environment`.

- **New files are created and owned by the right user.** rc/profile files that don't yet exist are created, then `chown`ed to match their parent (home) directory's owner — so a `sudo` run never leaves a root-owned file in your home you can't read or edit. (`/etc/` files stay root-owned, correctly.)
- **Ownership follows the home directory** — whether created or updated, every file stays readable/writable by its user.
- **Existing settings update in place** — values change on the original line (never duplicated); re-running with the same values is a no-op.
- Shell profiles use `export KEY=value`. `/etc/environment` uses `KEY=value`. Each effective line records who changed it and when.

  ```bash
  export ROS_DOMAIN_ID=0  # modified by alice on 2026-06-30 12:34:56 using ros2-systemd-manager
  ```

> **Note:** `set` only affects the interactive shell environment. The per-service `ros_domain_id` workspace option is injected directly into each unit's `Environment=` instead.

## Init

Run in your desired config directory (e.g. your ROS 2 workspace root):

```bash
ros2-systemd-manager init
```

Generates:

- `./ros2_services.yaml` — default configuration
- `./ros2-systemd-manager.mk` — generated makefile targets fragment
- `./Makefile` — entrypoint that includes the `.mk` fragment

> **Note:** Targets live in `ros2-systemd-manager.mk` to keep your root `Makefile` clean; the root `Makefile` auto-includes the fragment.

## YAML reference

**Required top-level sections:** `systemd`, `runtime`, `workspaces`.
The optional `makefile` section configures the generated fragment. Pass a CLI action explicitly.

### `systemd` — unit placement

| Key | Default | Description |
| --- | --- | --- |
| `unit_dir` | `/etc/systemd/system` | Directory where unit files are written. |
| `wanted_by` | `multi-user.target` | `[Install] WantedBy=` target (auto-start on boot). |

### `runtime` — defaults shared by all services (unless overridden per service)

| Key | Default | Description |
| --- | --- | --- |
| `user` | `user` | User the service runs as (ignored for `use_root: true` services). |
| `group` | `user` | Group the service runs as. |
| `home` | `/home/user` | Used for `Environment=HOME=`. |
| `shell` | `/bin/bash` | Shell used for `ExecStart` (`-lc`). |
| `restart` | `on-failure` | systemd `Restart=` policy. |
| `restart_sec` | `3` | systemd `RestartSec=` (seconds). |

### `workspaces` — a mapping of workspace keys (selectable via `--workspace-key`)

| Key | Required | Description |
| --- | --- | --- |
| `path` | yes | Absolute path to the ROS 2 workspace (used as `WorkingDirectory`). |
| `setup_script` | no | Relative/absolute script sourced before launch (e.g. `install/setup.bash`). Applies to every service in the workspace unless the service overrides it. |
| `setup_scripts` | no | List of scripts sourced in order (alternative to `setup_script` for multi-source). |
| `ros_domain_id` | no | Integer injected as `Environment=ROS_DOMAIN_ID=` for this workspace's services. |
| `services` | no | List of service entries (see below). |

### Service entries (`workspaces.<key>.services[]`)

| Key | Required | Default | Description |
| --- | --- | --- | --- |
| `unit_name` | yes | — | systemd unit file name (e.g. `ros2-foo.service`). |
| `launch_command` | yes | — | Command run after sourcing setup scripts (e.g. `ros2 launch ...`). |
| `description` | no | `unit_name` | `[Unit] Description=`. |
| `depends_on` | no | `[]` | Unit names; emits `Requires=` + `After=`. Must exist in the same workspace. |
| `service_options` | no | `[]` | Raw `[Service]` lines (e.g. `CapabilityBoundingSet=`, `CPUAffinity=`). |
| `use_root` | no | `false` | When `true`, force this service to run as `root` with `HOME=/root`. |
| `setup_script` | no | workspace's | Service-level override of the workspace's setup script (relative to the workspace path, or absolute). Point it at `/opt/ros/<distro>/setup.bash` for a **globally installed package** (e.g. apt-installed `foxglove_bridge`) so the service doesn't depend on the workspace being built. |
| `setup_scripts` | no | workspace's | List variant of `setup_script`, sourced in order. An explicit empty list (`setup_scripts: []`) sources nothing. |
| `enable` | no | `true` | When `false`, the service starts but isn't enabled on boot. |
| `explicit_start` | no | `false` | When `true`, the service is **installed** but **not** auto-started/enabled by `apply`, `make start`/`enable`/`restart`. Start it on demand (`make start-<svc>`) or include it with `-a`/`--all`. |
| `explicit_stop` | no | `false` | Guards a long-running service: excluded from `make stop`/`disable`, `uninstall`, and `update`'s stop-previous, and during `apply`/`update` left running **unless its config changed** — then you're prompted to reinstall/restart it (default yes). With `enable: true` it's still enabled for boot (symlink only; the process is never touched). `-f` skips the prompt; `-a` forces inclusion. |

#### On-demand & keep-running services

Two independent guards let a service opt out of the default group lifecycle:

- **`explicit_start: true`** — "start this on demand." The unit is still installed (so `make start-<svc>` / `systemctl start` work), but `apply` and `make start`/`enable`/`restart` skip it. Bring it up with `make start-ros2-foxglove-bridge`, or include it via `-a`/`--all`.
- **`explicit_stop: true`** — "keep this running." `make stop`/`disable`, `uninstall`, and `update`'s stop-previous skip it. During `apply`/`update`, it's left running **unless its config changed** — in which case you're asked to confirm the reinstall/restart (default yes; `-f` skips the prompt; `-a` forces it). With `enable: true`, `apply`/`update` still **enable it for boot** (a symlink-only `systemctl enable` that can't disturb the running process — same set `make enable` already acts on); it just never gets started or restarted by the group commands.

Both are overridden by `-a`/`--all`, and they compose with `enable` and `-g`/`--global` (e.g. `apply -g -a` starts on-demand services across every project).

### `makefile`

| Key | Default | Description |
| --- | --- | --- |
| `output_path` | `ros2-systemd-manager.mk` | Output path for the generated fragment (relative to the config file). |
| `command` | `ros2-systemd-manager` | CLI command the Makefile invokes. |

### Example YAML configuration

See the [bundled example](src/ros2_systemd_manager/ros2_services.example.yaml)
for the same template used by `init`.

### Generated unit structure

For each service, a unit file is generated roughly like:

```ini
[Unit]
Description=<description>
Requires=<depends_on ...>          # only when depends_on is set
After=network-online.target <depends_on ...>
Wants=network-online.target

[Service]
Type=simple
User=<user|root>
Group=<group|root>
WorkingDirectory=<workspace path>
Environment=HOME=<home>
Environment=ROS_DOMAIN_ID=<id>     # only when ros_domain_id is set
ExecStart=<shell> -lc 'source "<setup>" && ... && exec <launch_command>'
<service_options ...>              # only when service_options is set
Restart=<restart>
RestartSec=<restart_sec>

[Install]
WantedBy=<wanted_by>
```

## Generated Makefile

Run `ros2-systemd-manager makefile` when upgrading from a fragment with
`*-all` targets. Current fragments use `*-global` for every tracked config
and `ALL=1` to include guarded services.

Every project gets an intuitive Makefile of `systemctl` shortcuts, derived from its `workspaces`:

```bash
# This project only:
make apply                    # install + start + enable
make install                  # install unit files only
make start / stop / restart   # control configured units (respects explicit_start/explicit_stop)
make status                   # systemctl status all configured units
make status-long              # status with 100 log lines
make enable / disable
make logs                     # follow logs for all configured units
make logs-recent              # last 200 log lines
make <op>-<service>           # op in start/stop/restart/status/enable/disable/logs (always works, even for explicit services)
make <op>-<service>-<sfx>     # e.g. logs-<svc>-recent, status-<svc>-long
make update                   # reconcile + refresh generated mk
make uninstall                # remove configured units (skips explicit_stop)
make upgrade                  # self-upgrade via pip
make makefile                 # refresh generated mk only
make list                     # print this config's unit names
```

Per-target flags (set on the command line):

```bash
make start ALL=1              # also start explicit_start services
make apply ALL=1 FORCE=1      # include explicit services + skip prompts
```

`-global` targets reach across **every tracked config** (every directory you've `apply`-ed from), via `list --global`:

```bash
make start-global / stop-global / restart-global / status-global / status-global-long
make enable-global / disable-global
make logs-global / logs-recent-global
make install-global / apply-global / update-global / uninstall-global
make list-global              # print every tracked unit
```

**Config discovery:** no hardcoded path — it looks for `./ros2_services.yaml` in the current directory. Override with `CONFIG=` or `--config`:

```bash
make apply CONFIG=./my_services.yaml      # or:
ros2-systemd-manager apply --config ./my_services.yaml
sudo ros2-systemd-manager apply --workspace-key default_ws   # single workspace
```

## File tracking & safety

- **Automatic backups** — whenever unit files in `/etc/systemd/system/` change (`update`/`install`/`uninstall`), the exact deployed file plus its MD5 hash (and a global `total.md5`) is stored under `~/.config/ros2-systemd-manager/previous-update/`, tagged with the originating config.
- **Modification detection** — during `update`/`uninstall`, the tool uses `filecmp` + `diff` to detect manual edits. If found, it shows the diff and asks whether to archive your changes to `~/.config/ros2-systemd-manager/archive/` before proceeding. Choices: archive + proceed (`Y`), proceed without archiving (`u`), or cancel (`c`).
- **Stale-unit cleanup** — `update` removes units no longer defined in the config, **scoped to the current config** so other projects are never affected.

### General safety

- Use trusted launch commands only.
- Validate workspace paths and setup scripts before `apply`/`update`.
- Prefer `install` first for brand-new services.

## FAQ

### Foxglove shows topics, but `ros2 topic list` doesn't

A classic ROS 2 symptom, and the main reason `set` exists. It's almost always a **DDS environment mismatch**:

- Your systemd services run with a specific `ROS_DOMAIN_ID` / `RMW_IMPLEMENTATION` / `ROS_LOCALHOST_ONLY`.
- **Foxglove Studio** reaches the data *through the Foxglove Bridge service*, so it sees whatever the bridge sees — regardless of your terminal's settings.
- Your **interactive shell** uses its *own* DDS settings. If those differ from the services', your `ros2` CLI ends up on a different DDS domain/participant than your stack, so topics look missing even though they're plainly visible in Foxglove.

`set` aligns your shell with your services in one shot:

```bash
sudo ros2-systemd-manager set -d 42     # match the domain your services use
ros2 topic list                         # ← run this in a NEW terminal afterwards
```

Use the same `ROS_DOMAIN_ID` as your workspace's `ros_domain_id`, the RMW your stack was built against, and a `ROS_LOCALHOST_ONLY` consistent with your discovery needs.

### I ran `set`, but `ros2 topic list` is still empty

`set` writes to rc/profile files, which only affects **new** shells. Open a fresh terminal or run `source ~/.bashrc` (and `source ~/.profile` for login shells) so the new DDS variables are loaded. Preview first with `set --dry-run` to confirm which files were touched.

### Does `update` or `uninstall` touch my *other* projects?

No — by default every action is scoped to the **current directory's** `ros2_services.yaml`. The tool records which config installed each unit (an `.origin` sidecar), so `update` only removes stale units that *this* config owned. Other directories' units are never touched unless you explicitly pass `-g`/`--global`.

### How do I run an action across every project at once?

Add `-g`/`--global` — it operates on every config the tool has ever installed:

```bash
sudo ros2-systemd-manager apply -g       # apply every tracked project
sudo ros2-systemd-manager update -g      # reconcile every tracked project
sudo ros2-systemd-manager uninstall -g   # uninstall every tracked project
sudo "$(command -v ros2-systemd-manager)" list --global
```

The generated Makefile offers the same as `make apply-global`, `make update-global`, `make uninstall-global`, etc. Add `-a` to also include `explicit_start`/`explicit_stop` services, and `-f` to skip prompts.

### How do I keep a service running when I stop the rest?

Set `explicit_stop: true` on it. Then `make stop`/`disable`, `uninstall`, and `update`'s stop-previous all skip it, so it survives stopping or restarting the rest of the stack. During `apply`/`update`, it's also left running **unless its config changed** — if it did, you'll be asked to confirm the reinstall/restart (default yes; `-f` skips the prompt; `-a` forces it). To stop it anyway, target it directly (`make stop-<svc>`) or pass `-a`/`--all`. (The mirror option `explicit_start: true` does the same for starting — useful for on-demand services like Foxglove.)

### Where does the tool store its data?

- **Unit files**: `/etc/systemd/system/<unit_name>` (configurable via `systemd.unit_dir`).
- **Tracking store**: `~/.config/ros2-systemd-manager/previous-update/` — a copy of each deployed unit, its MD5, and the `.origin` config tag.
- **Archived manual edits**: `~/.config/ros2-systemd-manager/archive/`.

### A root-owned rc/profile file appeared in my home after a `sudo` run

That shouldn't happen anymore — after writing, each rc/profile file is `chown`ed to match its parent (home) directory's owner, so a `sudo` run never leaves a file you can't read or edit. If you have a leftover root-owned file from an older version, re-running `set` will fix its ownership.

## Contributing

Licensed under the **Apache License 2.0** — see [LICENSE](./LICENSE).

Contributions are welcome! Please open issues or submit pull requests for bug fixes, improvements, or new features.
