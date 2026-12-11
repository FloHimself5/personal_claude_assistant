"""W01 "Set home here": weather location, DWD warnings area and the transit home stop.

Saved in `data/home.json`; `apply_home_override` lets it win over config.yaml at load time and live."""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

FILE = "home.json"
NearestStop = Callable[[float, float], Awaitable[tuple[str, str] | None]]
"""(lat, lon) -> (stop id, stop name) or None."""


def parse_home(data: dict[str, Any]) -> tuple[float, float, str]:
    try:
        lat, lon = float(data["lat"]), float(data["lon"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("lat and lon must be numbers") from None
    if isinstance(data["lat"], bool) or isinstance(data["lon"], bool):
        raise ValueError("lat and lon must be numbers")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("lat/lon out of range")
    return lat, lon, str(data.get("label") or "").strip()[:80]


def load_home(data_dir: Path) -> dict[str, Any] | None:
    try:
        v = json.loads((data_dir / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) and "lat" in v and "lon" in v else None


def apply_home_override(settings: Any) -> bool:
    """Copy data/home.json into the weather, warnings and transit settings. True when applied."""
    home = load_home(settings.data_dir)
    if home is None:
        return False
    lat, lon, label = float(home["lat"]), float(home["lon"]), str(home.get("label") or "")
    w = settings.routines.weather
    w.lat, w.lon = lat, lon
    if label:
        w.city = label
    settings.warnings.lat, settings.warnings.lon = lat, lon
    if home.get("stop_id"):
        settings.transit.home_stop_id = str(home["stop_id"])
    return True


async def set_home(data: dict[str, Any], settings: Any, nearest_stop: NearestStop | None) -> dict[str, Any]:
    lat, lon, label = parse_home(data)
    stop: tuple[str, str] | None = None
    if nearest_stop is not None:
        try:
            stop = await nearest_stop(lat, lon)
        except Exception as e:  # noqa: BLE001 - a transit outage must not block saving the home
            log.warning("home: nearest stop lookup failed (%s)", type(e).__name__)
    home: dict[str, Any] = {"lat": lat, "lon": lon, "label": label, "set_at": time.time()}
    if stop is not None:
        home["stop_id"], home["stop_name"] = stop
    path = settings.data_dir / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(home, f)
    os.replace(tmp, path)
    apply_home_override(settings)
    return {
        "ok": True,
        "home": {"lat": lat, "lon": lon, "label": label},
        "weather": True,
        "warnings": True,
        "transit_stop": {"id": stop[0], "name": stop[1]} if stop else None,
    }


def clear_home(data_dir: Path) -> bool:
    try:
        (data_dir / FILE).unlink()
        return True
    except OSError:
        return False
