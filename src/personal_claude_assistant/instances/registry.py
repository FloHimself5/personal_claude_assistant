"""``<root>/instances.yaml``: the instance list (name, port, colour, enabled, optional person), single
source of truth, and the ``shared:`` block (``{feature: [instance names]}``, see ``instances.shared``)."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from .home import jarvis_root, valid_name

FIRST_PORT = 8787
FILE_NAME = "instances.yaml"


@dataclass
class Instance:
    name: str
    port: int
    color: str = ""
    enabled: bool = True
    person: str = ""
    """Display name of the person this Jarvis belongs to (messages share point); empty: the name
    capitalised (see ``display_name``)."""

    @property
    def display_name(self) -> str:
        return self.person or self.name.capitalize()


def registry_path(root: Path | None = None) -> Path:
    return (root or jarvis_root()) / FILE_NAME


def _raw(root: Path | None) -> dict:
    path = registry_path(root)
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return raw if isinstance(raw, dict) else {}


def load(root: Path | None = None) -> list[Instance]:
    raw = _raw(root)
    out: list[Instance] = []
    for item in raw.get("instances") or []:
        if not isinstance(item, dict) or not valid_name(str(item.get("name", ""))):
            continue
        out.append(
            Instance(
                name=str(item["name"]),
                port=int(item.get("port") or FIRST_PORT),
                color=str(item.get("color") or ""),
                enabled=bool(item.get("enabled", True)),
                person=str(item.get("person") or "").strip(),
            )
        )
    return out


def load_shared(root: Path | None = None) -> dict[str, list[str]]:
    """``shared:`` block: feature -> member instance names (invalid entries dropped)."""
    block = _raw(root).get("shared") or {}
    if not isinstance(block, dict):
        return {}
    out: dict[str, list[str]] = {}
    for feature, names in block.items():
        if isinstance(names, list):
            out[str(feature)] = [str(n) for n in names if valid_name(str(n))]
    return out


def save(
    instances: list[Instance], root: Path | None = None, shared: dict[str, list[str]] | None = None
) -> Path:
    """Write the registry; ``shared=None`` keeps the existing ``shared:`` block."""
    if shared is None:
        shared = load_shared(root)
    path = registry_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict = {"instances": [_entry(i) for i in instances]}
    if shared:
        data["shared"] = {k: list(v) for k, v in shared.items() if v}
    body = "# Jarvis instances (jarvis-instances); one folder each under instances/<name>/\n"
    body += yaml.safe_dump(data, sort_keys=False)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, path)
    return path


def _entry(inst: Instance) -> dict:
    d = asdict(inst)
    if not d["person"]:
        del d["person"]  # optional; only written when set
    return d


def find(name: str, root: Path | None = None) -> Instance | None:
    return next((i for i in load(root) if i.name == name), None)


def next_free_port(instances: list[Instance], start: int = FIRST_PORT) -> int:
    used = {i.port for i in instances}
    port = start
    while port in used:
        port += 1
    return port


def upsert(inst: Instance, root: Path | None = None) -> list[Instance]:
    items = [i for i in load(root) if i.name != inst.name]
    items.append(inst)
    save(items, root)
    return items
