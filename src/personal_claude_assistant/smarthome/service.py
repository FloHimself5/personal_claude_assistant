"""Home control on top of HueClient: fuzzy targets (German names fine), colors, scenes, short replies."""

from __future__ import annotations

import difflib
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .hue import HueClient, HueError
from .model import MIREK_MAX, MIREK_MIN, Group, Home, Light, Scene, build_home, home_json

if TYPE_CHECKING:
    from .glide import ColourGlide

log = logging.getLogger(__name__)

ALL_WORDS = {"all", "alle", "alles", "everything", "ueberall", "everywhere", "home", "haus", "wohnung"}

# name -> (r, g, b) or ("ct", mirek)
_COLORS: dict[str, tuple[int, int, int] | tuple[str, int]] = {
    "red": (255, 0, 0),
    "rot": (255, 0, 0),
    "green": (0, 255, 0),
    "gruen": (0, 255, 0),
    "blue": (0, 0, 255),
    "blau": (0, 0, 255),
    "yellow": (255, 220, 0),
    "gelb": (255, 220, 0),
    "orange": (255, 120, 0),
    "purple": (140, 0, 255),
    "lila": (140, 0, 255),
    "violett": (140, 0, 255),
    "violet": (140, 0, 255),
    "pink": (255, 60, 160),
    "rosa": (255, 120, 180),
    "magenta": (255, 0, 255),
    "cyan": (0, 255, 255),
    "tuerkis": (0, 220, 200),
    "turquoise": (0, 220, 200),
    "white": ("ct", 250),
    "weiss": ("ct", 250),
    "warm": ("ct", 454),
    "warmweiss": ("ct", 454),
    "warm white": ("ct", 454),
    "neutral": ("ct", 250),
    "cold": ("ct", 175),
    "cool": ("ct", 175),
    "kalt": ("ct", 175),
    "kaltweiss": ("ct", 175),
    "daylight": ("ct", 175),
    "tageslicht": ("ct", 175),
}


def norm(s: str) -> str:
    s = s.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def rgb_to_xy(r: int, g: int, b: int) -> tuple[float, float]:
    """sRGB -> CIE xy (Philips' recommended conversion, wide gamut)."""

    def lin(c: float) -> float:
        c /= 255
        return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92

    rl, gl, bl = lin(r), lin(g), lin(b)
    x = rl * 0.649926 + gl * 0.103455 + bl * 0.197109
    y = rl * 0.234327 + gl * 0.743075 + bl * 0.022598
    z = rl * 0.0 + gl * 0.053077 + bl * 1.035763
    total = x + y + z
    if total == 0:
        return 0.3227, 0.329  # white point
    return round(x / total, 4), round(y / total, 4)


def parse_color(value: str) -> tuple[tuple[float, float] | None, int | None]:
    """Name (German/English) or #rrggbb -> (xy, mirek); raises ValueError."""
    v = value.strip()
    if m := re.fullmatch(r"#?([0-9a-fA-F]{6})", v):
        h = m.group(1)
        return rgb_to_xy(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)), None
    spec = _COLORS.get(norm(v)) or _COLORS.get(norm(v).replace(" ", ""))
    if spec is None:
        raise ValueError(f"Unknown color '{value}' (try a name like red/rot, warm, or #ff8800)")
    if spec[0] == "ct":
        return None, int(spec[1])
    r, g, b = spec  # type: ignore[misc]
    return rgb_to_xy(int(r), int(g), int(b)), None


def parse_ct(value: Any) -> int:
    """Kelvin (>= 1000), mirek (153–500) or warm/neutral/cold -> mirek; raises ValueError."""
    if isinstance(value, str) and not re.fullmatch(r"\s*\d+(\.\d+)?\s*k?\s*", value, re.I):
        xy, mirek = parse_color(value)
        if mirek is None:
            raise ValueError(f"'{value}' is not a color temperature")
        return mirek
    try:
        n = float(str(value).lower().rstrip("k ").strip())
    except ValueError:
        raise ValueError(f"Invalid color temperature '{value}'") from None
    mirek = 1_000_000 / n if n >= 1000 else n
    return int(min(MIREK_MAX, max(MIREK_MIN, round(mirek))))


def _score(query: str, name: str) -> float:
    q, n = norm(query), norm(name)
    if not q or not n:
        return 0.0
    if q == n:
        return 3.0
    if q.replace(" ", "") == n.replace(" ", ""):
        return 2.9
    if n.startswith(q) or q.startswith(n):
        return 2.5
    if q in n or n in q:
        return 2.0
    ratio = difflib.SequenceMatcher(None, q, n).ratio()
    return ratio if ratio >= 0.72 else 0.0


@dataclass
class Target:
    kind: str
    """light | group"""
    name: str
    rtype: str
    """Hue resource type to PUT: light | grouped_light"""
    rid: str
    light: Light | None = None
    group: Group | None = None
    members: list[Target] = field(default_factory=list)
    """alias: the lights/rooms it controls together"""


def target_ids(t: Target) -> list[str]:
    """The lights behind a target, each once."""
    ids = [
        i for m in t.members or [t] for i in ([m.light.id] if m.light else m.group.lights if m.group else [])
    ]
    return list(dict.fromkeys(ids))


class Automatic:
    """The lights as an automation switches them (`HomeService.automatic`), e.g. "TV on -> lamps on"."""

    def __init__(self, home: HomeService) -> None:
        self.home = home

    async def set(self, target: str, on: bool | None = None) -> str:
        return await self.home.set(target, on=on, automatic=True)


_FILLER = {
    "the", "das", "die", "der", "den",
    "light", "lights", "lamp", "lamps", "licht", "lichter", "lampe", "lampen",
}  # fmt: skip


def _core(name: str) -> str:
    """Normalised name without article and "light(s)" words ("TV-Licht" and "the TV lights" -> "tv")."""
    n = norm(name)
    return " ".join(w for w in n.split() if w not in _FILLER) or n


def alias_id(name: str) -> str:
    return "alias:" + norm(name).replace(" ", "-")


def alias_members(home: Home, members: list[str]) -> list[Target]:
    """The lights/rooms behind an alias (names that match nothing are skipped), each once."""
    out: list[Target] = []
    for m in members:
        t = resolve(home, m)
        if t is not None and all((t.rtype, t.rid) != (o.rtype, o.rid) for o in out):
            out.append(t)
    return out


def alias_lights(home: Home, members: list[str]) -> list[Light]:
    found: dict[str, Light] = {}
    for t in alias_members(home, members):
        if t.light is not None:
            found[t.light.id] = t.light
        elif t.group is not None:
            found.update({i: home.lights[i] for i in t.group.lights if i in home.lights})
    return list(found.values())


def shadowed_groups(home: Home, aliases: dict[str, list[str]] | None) -> set[str]:
    """Rooms/zones with exactly an alias's lights: the alias replaces them in lists (name still works)."""
    sets = [frozenset(lt.id for lt in alias_lights(home, m)) for m in (aliases or {}).values()]
    sets = [x for x in sets if x]
    return {g.id for g in home.groups if g.kind != "all" and g.lights and frozenset(g.lights) in sets}


def alias_rooms(home: Home, members: list[str]) -> list[Group]:
    """Rooms/zones whose scenes belong to an alias: the rooms its lights are in (or the named groups)."""
    out: list[Group] = []
    for t in alias_members(home, members):
        gs: list[Group] = []
        if t.light is not None and t.light.room:
            gs = [g for g in [home.group(t.light.room)] if g]
        elif t.group is not None and t.group.kind != "all":
            gs = [t.group]
        out += [g for g in gs if g not in out]
    return out


def find_alias(aliases: dict[str, list[str]] | None, query: str) -> tuple[float, str] | None:
    best: tuple[float, str] | None = None
    q = _core(query)
    for name in aliases or {}:
        sc = _score(q, _core(name))
        if sc and (best is None or sc > best[0]):
            best = (sc, name)
    return best


def resolve(home: Home, query: str, aliases: dict[str, list[str]] | None = None) -> Target | None:
    """Best light/room/zone/alias (or "all") for a free-text name; ties: alias, then room, then light."""
    if norm(query) in ALL_WORDS or not norm(query):
        g = home.all
        return Target("group", "all lights", "grouped_light", g.grouped_light, group=g) if g else None
    best: tuple[float, int, Target] | None = None
    if (a := find_alias(aliases, query)) is not None:
        ms = alias_members(home, (aliases or {})[a[1]])
        if ms:
            best = (a[0], 2, Target("alias", a[1], "alias", alias_id(a[1]), members=ms))
    for g in home.groups:
        s = _score(query, g.name)
        if s and g.grouped_light and (best is None or (s, 1) > best[:2]):
            best = (s, 1, Target("group", g.name, "grouped_light", g.grouped_light, group=g))
    for lt in home.lights.values():
        s = _score(query, lt.name)
        if s and (best is None or (s, 0) > best[:2]):
            best = (s, 0, Target("light", lt.name, "light", lt.id, light=lt))
    return best[2] if best else None


def action_body(
    on: bool | None = None,
    brightness: float | None = None,
    xy: tuple[float, float] | None = None,
    mirek: int | None = None,
    mirek_range: tuple[int, int] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if on is not None:
        body["on"] = {"on": on}
    if brightness is not None:
        b = max(0.0, min(100.0, float(brightness)))
        if b <= 0:
            body["on"] = {"on": False}
        else:
            body["dimming"] = {"brightness": round(b, 1)}
            body.setdefault("on", {"on": True})
    if xy is not None:
        body["color"] = {"xy": {"x": xy[0], "y": xy[1]}}
    if mirek is not None:
        lo, hi = mirek_range or (MIREK_MIN, MIREK_MAX)
        body["color_temperature"] = {"mirek": int(min(hi, max(lo, mirek)))}
    if (xy is not None or mirek is not None) and "on" not in body:
        body["on"] = {"on": True}
    return body


def _light_line(lt: Light) -> str:
    state = f"on {lt.brightness}%" if lt.on and lt.brightness is not None else ("on" if lt.on else "off")
    return f"{lt.name}: {state}"


def alias_line(home: Home, name: str, members: list[str]) -> str:
    lts = alias_lights(home, members)
    on = [lt for lt in lts if lt.on]
    lit = [lt.brightness for lt in on if lt.brightness is not None]
    state = ("on" + (f" {round(sum(lit) / len(lit))}%" if lit else "")) if on else "off"
    return f"{name} (group): {state}" + (" — " + ", ".join(_light_line(lt) for lt in lts) if lts else "")


def status_text(home: Home, aliases: dict[str, list[str]] | None = None) -> str:
    if not home.lights:
        return "No Hue lights found."
    lines = [alias_line(home, n, m) for n, m in (aliases or {}).items()]
    hidden = shadowed_groups(home, aliases)
    for g in home.groups:
        if g.id in hidden:
            continue
        state = "off"
        if g.on:
            state = f"on {g.brightness}%" if g.brightness is not None else "on"
        lights = ", ".join(_light_line(home.lights[x]) for x in g.lights if x in home.lights)
        scene = next((s.name for s in home.scenes_of(g.id) if s.active), "")
        extra = f" · scene {scene}" if scene else ""
        lines.append(f"{g.name} ({g.kind}): {state}{extra}" + (f" — {lights}" if lights else ""))
    for lt in home.loose_lights():
        lines.append(_light_line(lt))
    return "\n".join(lines)


def plugs_phrase(done: list[str], failed: list[str], lang: str = "en") -> tuple[str, str]:
    """(", including X" suffix for the confirmation sentence, " X could not be switched." sentence)."""
    de = lang == "de"
    inc = ""
    if done:
        sep = " und " if de else " and "
        joined = ", ".join(done[:-1]) + sep + done[-1] if len(done) > 1 else done[0]
        inc = f", auch {joined}" if de else f", including {joined}"
    bad = ""
    if failed:
        bad = (
            f" {', '.join(failed)} konnte nicht geschaltet werden."
            if de
            else (f" {', '.join(failed)} could not be switched.")
        )
    return inc, bad


class HomeService:
    def __init__(self, client: HueClient, aliases: dict[str, list[str]] | None = None) -> None:
        self.client = client
        self.light_plugs: Any = None
        """Set by the plugs feature: smart plugs flagged `light: true` (switch(on), states())."""
        self.glide: ColourGlide | None = None
        """The light mode "Colour glide" (set by its feature). Every command here goes past it first."""
        self.aliases: dict[str, list[str]] = dict(aliases or {})
        """Group aliases (smarthome.aliases): name -> light/room names, always switched together."""

    @property
    def automatic(self) -> Automatic:
        return Automatic(self)

    def set_alias(self, name: str, members: list[str]) -> None:
        self.remove_alias(name)
        self.aliases[name] = members

    def remove_alias(self, name: str) -> None:
        for old in [k for k in self.aliases if norm(k) == norm(name)]:
            del self.aliases[old]

    async def home(self, force: bool = False) -> Home:
        return build_home(await self.client.resources(force))

    async def status_text(self) -> str:
        """Always a fresh read: lights can change outside (Hue app, switch, motion) within the cache TTL."""
        try:
            home = await self.home(force=True)
        except HueError as e:
            return str(e)
        text = status_text(home, self.aliases)
        if self.glide is not None and (view := self.glide.view()):
            from .glide import in_words

            text += "\n" + in_words(view, home)
        return text

    async def status_json(self, force: bool = False) -> dict[str, Any]:
        out = home_json(await self.home(force), self.aliases)
        if self.light_plugs is not None and (extra := await self.light_plugs.states()):
            out["extra_lights"] = extra
        if self.glide is not None:
            from .glide_talk import add_to_json

            add_to_json(out, self.glide.view())
        return out

    async def switch_light_plugs(self, on: bool) -> tuple[list[str], list[str]]:
        """Plugs flagged as lights, for "all lights on/off": (switched, failed) names."""
        if self.light_plugs is None:
            return [], []
        return await self.light_plugs.switch(on)

    def names(self) -> list[tuple[str, str]]:
        """(value, label) from the last snapshot, for autocomplete (no network)."""
        res = self.client.cached()
        if not res:
            return []
        home = build_home(res)
        out = [(a, f"{a} (group)") for a in self.aliases]
        out += [(g.name, f"{g.name} ({g.kind})") for g in home.groups]
        out += [(lt.name, f"{lt.name} (light)") for lt in home.lights.values()]
        out += [(s.name, f"{s.name} (scene)") for s in home.scenes]
        return out

    async def set(
        self,
        target: str,
        on: bool | None = None,
        brightness: float | None = None,
        color: str | None = None,
        ct: Any = None,
        *,
        automatic: bool = False,
    ) -> str:
        """Free-text target; returns a short confirmation or an error sentence. automatic: a rule asks, not a
        person: its "on" also ends a colour glide."""
        try:
            toggle = on is None and brightness is None and not color and ct in (None, "")
            home = await self.home(force=toggle)  # a toggle must see the real state, not a cached one
            t = resolve(home, target or "all", self.aliases)
            if t is None:
                return f"No light, room or zone matches '{target}'."
            msg = await self._apply(t, on, brightness, color, ct, automatic)
        except (HueError, ValueError) as e:
            return str(e)
        if on is not None and brightness is None and not color and ct in (None, "") and self._is_all(target):
            done, failed = await self.switch_light_plugs(on)
            inc, bad = plugs_phrase(done, failed)
            msg = msg.rstrip(".") + inc + "." + bad
        return msg

    @staticmethod
    def _is_all(target: str) -> bool:
        return not norm(target or "") or norm(target) in ALL_WORDS

    async def set_by_id(
        self,
        rtype: str,
        rid: str,
        on: bool | None = None,
        brightness: float | None = None,
        color: str | None = None,
        ct: Any = None,
    ) -> str:
        """For the app API: rtype light | grouped_light. Raises HueError/ValueError/LookupError."""
        home = await self.home(force=on is None and brightness is None and not color and ct in (None, ""))
        return await self._apply(self._by_id(home, rtype, rid), on, brightness, color, ct)

    def _by_id(self, home: Home, rtype: str, rid: str) -> Target:
        """Raises ValueError/LookupError."""
        if rtype == "light":
            lt = home.lights.get(rid)
            if lt is None:
                raise LookupError("no such light")
            t = Target("light", lt.name, "light", lt.id, light=lt)
        elif rtype == "alias" or (rtype == "grouped_light" and rid.startswith("alias:")):
            name = next((a for a in self.aliases if alias_id(a) == rid or norm(a) == norm(rid)), None)
            t = resolve(home, name, self.aliases) if name else None
            if t is None or t.kind != "alias":
                raise LookupError("no such group")
        elif rtype == "grouped_light":
            groups = [*home.groups, *([home.all] if home.all else [])]
            g = next((g for g in groups if g.grouped_light == rid), None)
            if g is None:
                raise LookupError("no such room or zone")
            t = Target("group", "all lights" if g.kind == "all" else g.name, "grouped_light", rid, group=g)
        else:
            raise ValueError("type must be light or grouped_light")
        return t

    # -- the light mode "Colour glide" -------------------------------------------------------------
    async def glide_by_id(
        self,
        targets: list[tuple[str, str]],
        on: bool,
        palette: str | None = None,
        speed: str | None = None,
    ) -> str:
        """For the app API: start or change it (on) or end it, for all (type, id) as one.
        Raises HueError/ValueError/LookupError."""
        if self.glide is None:
            raise LookupError("the colour glide is off (smarthome.glide.enabled)")
        home = await self.home(force=True)
        ts = [self._by_id(home, *t) for t in targets]
        ids = [i for t in ts for i in target_ids(t)]
        name = ", ".join(t.name for t in ts)
        if not on:
            await self.glide.finish(ids)
            return f"{name}: colour glide off."
        if not await self.glide.start(home, ids, palette, speed):
            raise ValueError(f"{name} can't show colors.")
        return f"{name}: colour glide."

    async def _past_glide(self, t: Target, body: dict[str, Any], automatic: bool = False) -> None:
        """Before a command: off and another colour end the glide of these lamps, brightness does not."""
        if self.glide is None:
            return
        if body.get("on") == {"on": False} or "color" in body or "color_temperature" in body:
            await self.glide.release(target_ids(t))
        elif automatic:
            await self.glide.finish(target_ids(t), on=True)
        elif "dimming" in body:
            await self.glide.touch(target_ids(t))

    async def _apply(
        self,
        t: Target,
        on: bool | None,
        brightness: float | None,
        color: str | None,
        ct: Any,
        automatic: bool = False,
    ) -> str:
        xy, mirek = parse_color(color) if color else (None, None)
        if ct is not None and ct != "":
            mirek = parse_ct(ct)
        if t.members:
            return await self._apply_alias(t, on, brightness, xy, mirek, color, automatic)
        lt = t.light
        if lt is not None:
            if xy is not None and not lt.color:
                return f"{lt.name} can't show colors."
            if mirek is not None and lt.mirek_range is None:
                return f"{lt.name} has no adjustable white."
        rng = lt.mirek_range if lt else None
        body = action_body(on, brightness, xy, mirek, rng)
        if not body:
            body = {"on": {"on": not self._is_on(t)}}  # nothing given: toggle
        await self._past_glide(t, body, automatic)
        await self.client.put(t.rtype, t.rid, body)
        return self._confirm(t, body, color, mirek)

    async def _apply_alias(
        self,
        t: Target,
        on: bool | None,
        brightness: float | None,
        xy: tuple[float, float] | None,
        mirek: int | None,
        color: str | None,
        automatic: bool = False,
    ) -> str:
        """One command, same state for every member (a light that can't do the colour/white just skips it)."""
        if on is None and brightness is None and xy is None and mirek is None:
            on = not self._is_on(t)  # nothing given: toggle the whole group
        for m in t.members:
            lt = m.light
            plain = lt is not None and (
                (xy is not None and not lt.color) or (mirek is not None and lt.mirek_range is None)
            )
            rng = lt.mirek_range if lt else None
            if plain:
                body = action_body(True if on is None and brightness is None else on, brightness)
            else:
                body = action_body(on, brightness, xy, mirek, rng)
            await self._past_glide(m, body, automatic)
            await self.client.put(m.rtype, m.rid, body)
        return self._confirm(t, action_body(on, brightness, xy, mirek), color, mirek)

    @staticmethod
    def _is_on(t: Target) -> bool:
        if t.members:
            return any(HomeService._is_on(m) for m in t.members)
        return bool(t.light.on if t.light else t.group.on if t.group else False)

    @staticmethod
    def _confirm(t: Target, body: dict[str, Any], color: str | None, mirek: int | None) -> str:
        if body.get("on") == {"on": False}:
            return f"{t.name}: off."
        parts = ["on"]
        if "dimming" in body:
            parts.append(f"{round(body['dimming']['brightness'])}%")
        if color:
            parts.append(color)
        elif mirek is not None:
            parts.append(f"{round(1_000_000 / mirek / 100) * 100} K")
        return f"{t.name}: {' '.join(parts)}."

    def find_scenes(self, home: Home, name: str, room: str | None = None) -> list[Scene]:
        scenes = home.scenes
        if room:
            g = resolve(home, room, self.aliases)
            if g is not None and g.kind == "alias":
                scenes = [sc for r in alias_rooms(home, self.aliases[g.name]) for sc in home.scenes_of(r.id)]
            elif g is None or g.group is None:
                return []
            else:
                scenes = home.scenes_of(g.group.id) if g.group.kind != "all" else scenes
        scored = [(_score(name, s.name), s) for s in scenes]
        top = max((sc for sc, _ in scored), default=0.0)
        return [s for sc, s in scored if sc and sc == top]

    async def scene(self, name: str, room: str | None = None) -> str:
        try:
            home = await self.home()
            found = self.find_scenes(home, name, room)
            if not found:
                where = f" in {room}" if room else ""
                return f"No scene '{name}'{where}."
            if len(found) > 1:
                rooms = ", ".join(sorted({(home.group(s.group) or Group("", "", "?")).name for s in found}))
                return f"Scene '{found[0].name}' exists in several rooms ({rooms}) — which one?"
            return await self._recall(home, found[0])
        except HueError as e:
            return str(e)

    async def scene_by_id(self, sid: str) -> str:
        home = await self.home()
        s = next((s for s in home.scenes if s.id == sid), None)
        if s is None:
            raise LookupError("no such scene")
        return await self._recall(home, s)

    # -- for automations: remember and restore light state ---------------------------------------
    async def light_state(self, rooms: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """{light id: {"on", "brightness"}} of the named rooms/zones/lights (every light when none given),
        from a fresh read. Colour is not kept: an undo restores on/off and brightness."""
        home = await self.home(force=True)
        ids: set[str] = set()
        for q in rooms or []:
            t = resolve(home, q, self.aliases)
            if t is None:
                continue
            for u in t.members or [t]:
                if u.light is not None:
                    ids.add(u.light.id)
                elif u.group is not None:
                    ids.update(u.group.lights)
        if not rooms:
            ids = set(home.lights)
        return {i: {"on": home.lights[i].on, "brightness": home.lights[i].brightness} for i in sorted(ids)}

    async def restore_lights(self, state: dict[str, dict[str, Any]]) -> None:
        if self.glide is not None:
            await self.glide.release(state)
        for lid, s in state.items():
            body: dict[str, Any] = {"on": {"on": bool(s.get("on"))}}
            if s.get("on") and s.get("brightness"):
                body["dimming"] = {"brightness": float(s["brightness"])}
            await self.client.put("light", lid, body)

    async def _recall(self, home: Home, s: Scene) -> str:
        g = home.group(s.group)
        if self.glide is not None and g is not None:
            await self.glide.release(g.lights)
        await self.client.put("scene", s.id, {"recall": {"action": "active"}})
        return f"Scene {s.name}" + (f" in {g.name}" if g else "") + " on."
