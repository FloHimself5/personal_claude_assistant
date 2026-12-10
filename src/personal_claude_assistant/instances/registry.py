"""``<root>/instances.yaml``: the instance list (name, port, colour, enabled), single source of truth."""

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


def registry_path(root: Path | None = None) -> Path:
    return (root or jarvis_root()) / FILE_NAME


def load(root: Path | None = None) -> list[Instance]:
    path = registry_path(root)
    if not path.exists():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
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
            )
        )
    return out


def save(instances: list[Instance], root: Path | None = None) -> Path:
    path = registry_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "# Jarvis instances (jarvis-instances); one folder each under instances/<name>/\n"
    body += yaml.safe_dump({"instances": [asdict(i) for i in instances]}, sort_keys=False)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, path)
    return path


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
