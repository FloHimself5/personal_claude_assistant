"""Plain view of the Hue resources: lights, groups (rooms, zones, "all") and scenes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MIREK_MIN, MIREK_MAX = 153, 500


@dataclass
class Light:
    id: str
    name: str
    on: bool
    brightness: int | None
    """0–100 (None: not dimmable)."""
    color: bool = False
    mirek_range: tuple[int, int] | None = None
    """None: no color temperature."""
    room: str = ""
    """Room id ("" = not in a room)."""


@dataclass
class Group:
    id: str
    """Room/zone id (or the bridge_home id for kind "all")."""
    kind: str
    """room | zone | all"""
    name: str
    grouped_light: str = ""
    lights: list[str] = field(default_factory=list)
    on: bool = False
    brightness: int | None = None


@dataclass
class Scene:
    id: str
    name: str
    group: str
    """Room/zone id the scene belongs to."""
    active: bool = False


@dataclass
class Home:
    lights: dict[str, Light] = field(default_factory=dict)
    groups: list[Group] = field(default_factory=list)
    scenes: list[Scene] = field(default_factory=list)
    all: Group | None = None

    def group(self, gid: str) -> Group | None:
        return next((g for g in self.groups if g.id == gid), None)

    def rooms(self) -> list[Group]:
        return [g for g in self.groups if g.kind == "room"]

    def zones(self) -> list[Group]:
        return [g for g in self.groups if g.kind == "zone"]

    def scenes_of(self, gid: str) -> list[Scene]:
        return [s for s in self.scenes if s.group == gid]

    def loose_lights(self) -> list[Light]:
        return [lt for lt in self.lights.values() if not lt.room]


def _pct(v: Any) -> int | None:
    return round(float(v)) if isinstance(v, int | float) else None


def _light(d: dict[str, Any]) -> Light:
    dim = d.get("dimming") or {}
    ct = d.get("color_temperature") or {}
    schema = ct.get("mirek_schema") or {}
    rng = None
    if "mirek_valid" in ct or schema:
        rng = (int(schema.get("mirek_minimum", MIREK_MIN)), int(schema.get("mirek_maximum", MIREK_MAX)))
    return Light(
        id=d["id"],
        name=(d.get("metadata") or {}).get("name") or "Light",
        on=bool((d.get("on") or {}).get("on")),
        brightness=_pct(dim.get("brightness")) if dim else None,
        color=bool((d.get("color") or {}).get("xy")),
        mirek_range=rng,
    )


def build_home(res: dict[str, list[dict[str, Any]]]) -> Home:
    home = Home()
    for d in res.get("light", []):
        if isinstance(d, dict) and d.get("id"):
            lt = _light(d)
            home.lights[lt.id] = lt
    device_lights: dict[str, list[str]] = {}
    for d in res.get("device", []):
        rids = [s["rid"] for s in d.get("services", []) if s.get("rtype") == "light" and s.get("rid")]
        device_lights[d.get("id", "")] = rids
    grouped = {g.get("id"): g for g in res.get("grouped_light", []) if isinstance(g, dict)}
    by_owner = {(g.get("owner") or {}).get("rid"): g for g in grouped.values()}

    for kind in ("room", "zone"):
        for d in res.get(kind, []):
            if not isinstance(d, dict) or not d.get("id"):
                continue
            lights: list[str] = []
            for c in d.get("children", []):
                if c.get("rtype") == "light":
                    lights.append(c.get("rid", ""))
                elif c.get("rtype") == "device":
                    lights += device_lights.get(c.get("rid", ""), [])
            lights = [x for x in lights if x in home.lights]
            gl = next((s["rid"] for s in d.get("services", []) if s.get("rtype") == "grouped_light"), "")
            g = Group(d["id"], kind, (d.get("metadata") or {}).get("name") or kind.title(), gl, lights)
            _apply_grouped(g, grouped.get(gl), home)
            home.groups.append(g)
            if kind == "room":
                for lid in lights:
                    home.lights[lid].room = g.id
    for owner, gl in by_owner.items():
        if (gl.get("owner") or {}).get("rtype") == "bridge_home":
            home.all = Group(owner or "", "all", "All", gl.get("id", ""), list(home.lights))
            _apply_grouped(home.all, gl, home)
    for d in res.get("scene", []):
        if isinstance(d, dict) and d.get("id"):
            status = (d.get("status") or {}).get("active", "inactive")
            home.scenes.append(
                Scene(
                    d["id"],
                    (d.get("metadata") or {}).get("name") or "Scene",
                    (d.get("group") or {}).get("rid", ""),
                    active=status not in ("inactive", None),
                )
            )
    home.groups.sort(key=lambda g: (g.kind != "room", g.name.lower()))
    home.scenes.sort(key=lambda s: s.name.lower())
    return home


def _apply_grouped(g: Group, gl: dict[str, Any] | None, home: Home) -> None:
    members = [home.lights[x] for x in g.lights if x in home.lights]
    if gl:
        g.on = bool((gl.get("on") or {}).get("on"))
        g.brightness = _pct((gl.get("dimming") or {}).get("brightness"))
    else:
        g.on = any(m.on for m in members)
    if g.brightness is None:
        lit = [m.brightness for m in members if m.on and m.brightness is not None]
        g.brightness = round(sum(lit) / len(lit)) if lit else None


def home_json(home: Home, aliases: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """Shape of ``GET /api/v1/home`` (see docs/app-api.md)."""

    def light(lt: Light) -> dict[str, Any]:
        return {
            "id": lt.id,
            "name": lt.name,
            "on": lt.on,
            "brightness": lt.brightness,
            "dimmable": lt.brightness is not None,
            "color": lt.color,
            "color_temperature": lt.mirek_range is not None,
        }

    def group(g: Group) -> dict[str, Any]:
        return {
            "id": g.id,
            "kind": g.kind,
            "name": g.name,
            "grouped_light": g.grouped_light,
            "on": g.on,
            "brightness": g.brightness,
            "lights": [light(home.lights[x]) for x in g.lights if x in home.lights],
            "scenes": [{"id": s.id, "name": s.name, "active": s.active} for s in home.scenes_of(g.id)],
        }

    def alias(name: str, members: list[str]) -> dict[str, Any]:
        """One entry (kind "alias"), member lights folded in; POST /home takes its ``grouped_light``."""
        from .service import alias_id, alias_lights, alias_rooms

        lts = alias_lights(home, members)
        lit = [lt.brightness for lt in lts if lt.on and lt.brightness is not None]
        return {
            "id": alias_id(name),
            "kind": "alias",
            "name": name,
            "grouped_light": alias_id(name),
            "on": any(lt.on for lt in lts),
            "brightness": round(sum(lit) / len(lit)) if lit else None,
            "lights": [light(lt) for lt in lts],
            "scenes": [
                {"id": s.id, "name": s.name, "active": s.active}
                for r in alias_rooms(home, members)
                for s in home.scenes_of(r.id)
            ],
        }

    from .service import shadowed_groups

    folded = [a for a in (alias(n, m) for n, m in (aliases or {}).items()) if a["lights"]]
    hidden = shadowed_groups(home, aliases)
    return {
        "groups": [group(g) for g in home.groups if g.id not in hidden] + folded,
        "other_lights": [light(lt) for lt in home.loose_lights()],
        "all": {"grouped_light": home.all.grouped_light, "on": home.all.on} if home.all else None,
        "any_on": any(lt.on for lt in home.lights.values()),
    }
