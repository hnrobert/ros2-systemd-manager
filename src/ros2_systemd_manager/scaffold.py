from __future__ import annotations

import grp
import json
import os
import pwd
import re
from importlib import resources
from pathlib import Path

import yaml

from .makefile_gen import write_makefile
from .runtime import err, log
from .domain import detect_domain_id


def _load_example_template_text() -> str:
    """Load YAML template text from packaged data, with repo fallback."""
    packaged_template = resources.files("ros2_systemd_manager").joinpath(
        "ros2_services.example.yaml"
    )
    if packaged_template.is_file():
        return packaged_template.read_text(encoding="utf-8")

    repo_candidate = Path(__file__).resolve(
    ).parents[2] / "ros2_services.example.yaml"
    if repo_candidate.exists():
        return repo_candidate.read_text(encoding="utf-8")

    err(
        "Example template not found in package data or repository root. "
        "Expected ros2_services.example.yaml to be bundled."
    )
    raise SystemExit(1)


def _replace_first_yaml_line_value(template_text: str, key: str, value: str) -> str:
    pattern = rf"^([ \t]*{re.escape(key)}:[ \t]*).*$"
    return re.sub(
        pattern, lambda match: match[1] + json.dumps(value, ensure_ascii=False),
        template_text, count=1, flags=re.MULTILINE,
    )


def init_defaults(config_path: Path, force: bool = False) -> None:
    """Create default YAML + Makefile bootstrap files for packaged CLI usage."""
    config_path = config_path.resolve()
    config_path.parent.mkdir(parents=True, exist_ok=True)

    new_config = not config_path.exists()
    if not new_config and not force:
        err(f"Config already exists: {config_path}. Use --force to overwrite.")
        raise SystemExit(1)

    yaml_text = _load_example_template_text()
    account = pwd.getpwuid(os.getuid())
    if os.geteuid() == 0 and os.environ.get("SUDO_USER"):
        account = pwd.getpwnam(os.environ["SUDO_USER"])
    yaml_text = _replace_first_yaml_line_value(yaml_text, "user", account.pw_name)
    yaml_text = _replace_first_yaml_line_value(yaml_text, "group", grp.getgrgid(account.pw_gid).gr_name)
    yaml_text = _replace_first_yaml_line_value(yaml_text, "home", account.pw_dir)

    current_dir = Path.cwd()
    workspace_key = json.dumps(current_dir.name or "root", ensure_ascii=False)
    yaml_text = yaml_text.replace("  default_ws:", f"  {workspace_key}:", 1)
    yaml_text = _replace_first_yaml_line_value(yaml_text, "path", str(current_dir))

    # Auto-detect ROS_DOMAIN_ID from shell rc/profile files
    detected_domain = detect_domain_id()
    if detected_domain is not None:
        yaml_text = yaml_text.replace(
            "    # ros_domain_id: 0 # Optional:",
            f"    ros_domain_id: {detected_domain} #",
            1,
        )
        log(f"Auto-detected ROS_DOMAIN_ID={detected_domain} from shell config.")

    config = yaml.safe_load(yaml_text)
    config_path.write_text(yaml_text, encoding="utf-8")
    if new_config and os.geteuid() == 0:
        os.chown(config_path, account.pw_uid, account.pw_gid)
    log(f"Default config generated: {config_path}")

    write_makefile(config, config_path)
    log("Default Makefile generated.")
