"""Room pictures for the kiosk's lights panel and the app's Home section.

Files: `<data_dir>/kiosk_rooms/<room>/room.json` + pictures.

Optional and private: the folder lives in the instance's data, never in the repo. One base picture by day,
one by night, and one picture per lamp that holds only that lamp's light (transparent elsewhere); the page
adds the pictures of the lamps that are on. The manifest names each lamp's light or plug as Jarvis knows it;
switching goes through the ordinary light and plug routes, nothing here can switch anything.

Files are looked up by the names the manifest lists, never by a path from the request."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

log = logging.getLogger(__name__)

FOLDER = "kiosk_rooms"
MANIFEST = "room.json"
MAX_MANIFEST = 64_000
MAX_PICTURE = 6_000_000
MAX_ROOMS = 12
MEDIA = {".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
ROOM_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_PICTURE = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.(webp|png|jpg|jpeg)$"
Picture = Annotated[str, Field(pattern=_PICTURE)]
Name = Annotated[str, Field(min_length=1, max_length=60)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Layer(_Strict):
    """A light that is part of the picture and has no switch (always drawn)."""

    image: Picture
    day_opacity: float = Field(default=0.4, ge=0, le=1)


class Lamp(Layer):
    """A switchable layer: exactly one of `light` (Hue room, group, alias or lamp) and `plug`, by name."""

    light: Name | None = None
    plug: Name | None = None
    standby_w: float | None = Field(
        default=None, gt=0, le=1000
    )  # plug only: below this power the device is off
    name: Name | None = None  # label on the switch; default: the light's or plug's own name

    @model_validator(mode="after")
    def _one_target(self) -> Lamp:
        if (self.light is None) == (self.plug is None):
            raise ValueError("a lamp needs exactly one of light and plug")
        if self.standby_w is not None and self.plug is None:
            raise ValueError("standby_w is for a plug")
        return self


class Room(_Strict):
    name: Name
    width: int = Field(default=1500, ge=100, le=6000)
    height: int = Field(default=1240, ge=100, le=6000)
    dusk: Picture
    day: Picture | None = None  # none: the dusk picture all day
    always: list[Layer] = Field(default_factory=list, max_length=12)
    lamps: list[Lamp] = Field(default_factory=list, max_length=12)

    def pictures(self) -> set[str]:
        return {x for x in (self.day, self.dusk) if x} | {x.image for x in (*self.always, *self.lamps)}

    def view(self, room_id: str) -> dict[str, Any]:
        """What the page gets: the manifest plus the id and each lamp's kind and target."""
        return {
            "id": room_id,
            "name": self.name,
            "width": self.width,
            "height": self.height,
            "day": self.day,
            "dusk": self.dusk,
            "always": [x.model_dump() for x in self.always],
            "lamps": [
                {
                    "image": x.image,
                    "day_opacity": x.day_opacity,
                    "kind": "plug" if x.plug else "light",
                    "target": x.plug or x.light,
                    "name": x.name or x.plug or x.light,
                    "standby_w": x.standby_w,
                }
                for x in self.lamps
            ],
        }


def _version(file: Path) -> str:
    st = file.stat()
    return hashlib.sha256(f"{st.st_mtime_ns}-{st.st_size}".encode()).hexdigest()[:16]


class RoomStore:
    """Reads the folder on every call, so adding or changing a room needs no restart."""

    def __init__(self, data_dir: Path) -> None:
        self.root = Path(data_dir) / FOLDER

    def _load(self, folder: Path) -> Room | None:
        file = folder / MANIFEST
        try:
            if file.is_symlink() or file.stat().st_size > MAX_MANIFEST:
                raise ValueError("not a plain file, or too large")
            room = Room.model_validate(json.loads(file.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            log.warning("kiosk room %r ignored: %s", folder.name, str(e).splitlines()[0])
            return None
        missing = sorted(p for p in room.pictures() if self._file(folder, p) is None)
        if missing:
            log.warning("kiosk room %r ignored: missing or unusable picture %s", folder.name, missing[0])
            return None
        return room

    @staticmethod
    def _file(folder: Path, picture: str) -> Path | None:
        f = folder / picture
        try:
            ok = not f.is_symlink() and f.is_file() and f.stat().st_size <= MAX_PICTURE
        except OSError:
            return None
        return f if ok else None

    def _folder(self, room_id: str) -> Path | None:
        if not ROOM_ID.fullmatch(room_id):
            return None
        d = self.root / room_id
        return d if d.is_dir() and not d.is_symlink() else None

    def rooms(self) -> list[dict[str, Any]]:
        try:
            names = sorted(p.name for p in self.root.iterdir())
        except OSError:
            return []
        out = []
        for name in names:
            folder = self._folder(name)
            room = self._load(folder) if folder else None
            if room:
                out.append(room.view(name))
        return out[:MAX_ROOMS]

    def rooms_with_versions(self) -> list[dict[str, Any]]:
        """`rooms()` plus `versions` {picture: tag}; a tag changes with its file (the app keeps pictures)."""
        out = []
        for room in self.rooms():
            folder = self.root / room["id"]
            names = [room["dusk"], room["day"], *(x["image"] for x in (*room["always"], *room["lamps"]))]
            try:
                versions = {n: _version(folder / n) for n in names if n}
            except OSError:  # a picture was just taken away
                continue
            out.append({**room, "versions": versions})
        return out

    def picture(self, room_id: str, picture: str) -> tuple[bytes, str] | None:
        """(bytes, media type) of a picture the room's manifest lists, else None."""
        folder = self._folder(room_id)
        room = self._load(folder) if folder else None
        if folder is None or room is None or picture not in room.pictures():
            return None
        f = self._file(folder, picture)
        if f is None:
            return None
        try:
            return f.read_bytes(), MEDIA[f.suffix.lower()]
        except OSError:
            return None
