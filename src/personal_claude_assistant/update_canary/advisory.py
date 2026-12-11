"""Known vulnerabilities in the locked dependencies (OSV database), pure + one injectable fetch.

Only package names and versions from uv.lock go out (public data, nothing personal). A finding counts only
when the advisory names a fixed version, so there is something to update to."""

from __future__ import annotations

import tomllib
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from typing import Any

OSV_BATCH = "https://api.osv.dev/v1/querybatch"
Fetch = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
"""POST body -> decoded JSON answer of the OSV batch endpoint (records inlined)."""
_SEVERITY_ORDER = {"critical": 4, "high": 3, "moderate": 2, "medium": 2, "low": 1}


@dataclass(frozen=True)
class Vuln:
    package: str
    version: str
    id: str
    severity: str
    fixed: str

    def line(self) -> str:
        return f"{self.package} {self.version} ({self.severity}, {self.id}): fixed in {self.fixed}"


def locked(lock_text: str) -> dict[str, str]:
    """name -> version of the registry packages in a uv.lock (the project itself is skipped)."""
    try:
        data = tomllib.loads(lock_text)
    except tomllib.TOMLDecodeError:
        return {}
    return {
        str(p["name"]): str(p["version"])
        for p in data.get("package", [])
        if p.get("name") and p.get("version") and "registry" in (p.get("source") or {})
    }


def _fixed(v: dict[str, Any], package: str) -> str:
    for a in v.get("affected", []):
        if str(a.get("package", {}).get("name", "")).lower() != package.lower():
            continue
        for r in a.get("ranges", []):
            for ev in r.get("events", []):
                if ev.get("fixed"):
                    return str(ev["fixed"])
    return ""


def _severity(v: dict[str, Any]) -> str:
    sev = str(v.get("database_specific", {}).get("severity", "")).lower()
    return sev if sev in _SEVERITY_ORDER else "unknown"


async def find(lock_text: str, fetch: Fetch) -> list[Vuln]:
    """Vulnerabilities with a known fix for the locked versions, worst first."""
    pkgs = locked(lock_text)
    names = sorted(pkgs)
    if not names:
        return []
    body = {"queries": [{"package": {"name": n, "ecosystem": "PyPI"}, "version": pkgs[n]} for n in names]}
    answer = await fetch(body)
    out: list[Vuln] = []
    for name, res in zip(names, answer.get("results", []), strict=False):
        for v in res.get("vulns", []) or []:
            if fixed := _fixed(v, name):
                out.append(Vuln(name, pkgs[name], str(v.get("id", "?")), _severity(v), fixed))
    out.sort(key=lambda x: -_SEVERITY_ORDER.get(x.severity, 0))
    return out


async def osv_fetch(body: dict[str, Any]) -> dict[str, Any]:
    """Real fetch: the batch call lists ids; each id's record is read for severity and fixed version."""
    import httpx

    async with httpx.AsyncClient(timeout=20) as c:
        r = (await c.post(OSV_BATCH, json=body)).json()
        cache: dict[str, dict[str, Any]] = {}
        for res in r.get("results", []):
            full = []
            for v in res.get("vulns", []) or []:
                vid = str(v.get("id", ""))
                if vid and vid not in cache:
                    cache[vid] = (await c.get(f"https://api.osv.dev/v1/vulns/{vid}")).json()
                full.append(cache.get(vid, v))
            res["vulns"] = full
        return r


def to_payload(vulns: list[Vuln]) -> list[dict[str, str]]:
    return [asdict(v) for v in vulns]
