"""Comment-preserving edits to ``ros2_services.yaml`` via ruamel.yaml.

Plain config loading uses PyYAML; this module uses ``ruamel.yaml`` so the
``add`` wizard can append/replace service entries without destroying the
user's comments and formatting.
"""
import os
import stat
from copy import copy
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, List, Tuple

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import YAMLError
from ruamel.yaml.tokens import CommentToken


def _yaml() -> YAML:
    y = YAML(typ="rt")  # round-trip: preserves comments and ordering
    y.preserve_quotes = True
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 2**31 - 1
    return y


def load_rt(path: Path) -> CommentedMap:
    y = _yaml()
    try:
        with path.open("r", encoding="utf-8") as f:
            data = y.load(f)
    except YAMLError as exc:
        raise ValueError(f"Invalid YAML in {path}: {exc}") from exc
    if data is None:
        data = CommentedMap()
    return data


def dump_rt(path: Path, data: CommentedMap, original: bytes) -> None:
    """Replace the original only once the new YAML has been written successfully."""
    original_stat = path.stat()
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp_path = Path(stream.name)
        try:
            temp_stat = os.fstat(stream.fileno())
            if (temp_stat.st_uid, temp_stat.st_gid) != (original_stat.st_uid, original_stat.st_gid):
                os.fchown(stream.fileno(), original_stat.st_uid, original_stat.st_gid)
            os.fchmod(stream.fileno(), stat.S_IMODE(original_stat.st_mode))
            _yaml().dump(data, stream)
            stream.close()
            if path.read_bytes() != original:
                raise ValueError(f"{path} changed while the wizard was open. Run add again.")
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def _to_commented(d: dict) -> CommentedMap:
    cm = CommentedMap()
    for k, v in d.items():
        cm[k] = v
    return cm


def _services_list(data: CommentedMap, workspace_key: str) -> CommentedSeq:
    """Return (creating if absent) the ``services`` list for a workspace."""
    workspaces = data.setdefault("workspaces", CommentedMap())
    ws = workspaces.get(workspace_key)
    if ws is None:
        ws = CommentedMap()
        workspaces[workspace_key] = ws
    services = ws.get("services")
    if services is None:
        services = CommentedSeq()
        ws["services"] = services
    return services


def _find_index(services: CommentedSeq, unit_name: str) -> int:
    for i, svc in enumerate(services):
        if isinstance(svc, dict) and svc.get("unit_name") == unit_name:
            return i
    return -1


def _detach_workspace_footer(node, indent: int):
    """Detach comments below the last service that belong to an outer block."""
    if not node or not isinstance(node, (CommentedMap, CommentedSeq)):
        return None
    key = next(reversed(node)) if isinstance(node, CommentedMap) else len(node) - 1
    nested = _detach_workspace_footer(node[key], indent)
    if nested:
        return nested
    comments = node.ca.items.get(key, [])
    for index, comment in enumerate(comments):
        if not isinstance(comment, CommentToken):
            continue
        lines = comment.value.splitlines(keepends=True)
        for position, line in enumerate(lines[1:], start=1):
            if line.lstrip().startswith("#") and len(line) - len(line.lstrip()) < indent:
                while position > 1 and not lines[position - 1].strip():
                    position -= 1
                footer = copy(comment)
                footer.value = "\n" + "".join(lines[position:])
                prefix = "".join(lines[:position])
                if prefix.strip():
                    comment.value = prefix
                else:
                    comments[index] = None
                return footer
    return None


def apply_services(
    data: CommentedMap,
    workspace_key: str,
    entries: List[Tuple[dict, bool]],
) -> int:
    """Append/replace service entries.

    ``entries`` is a list of ``(service_dict, overwrite)``. When a service with
    the same ``unit_name`` already exists, update its wizard fields if ``overwrite``
    is true. Returns the number of entries written.
    """
    services = _services_list(data, workspace_key)
    written = 0
    footer = None
    appended = False
    for svc_dict, overwrite in entries:
        idx = _find_index(services, svc_dict["unit_name"])
        if idx >= 0:
            if not overwrite:
                continue
            services[idx].update(svc_dict)
        else:
            if not appended and services and isinstance(services[-1], CommentedMap):
                last = services[-1]
                if last and last.lc.data:
                    indent = last.lc.key(next(iter(last)))[1]
                    footer = _detach_workspace_footer(last, indent)
            services.append(_to_commented(svc_dict))
            appended = True
        written += 1
    if footer:
        last = services[-1]
        last.ca.items[next(reversed(last))] = [None, None, footer, None]
    return written
