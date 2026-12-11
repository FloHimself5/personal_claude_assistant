"""Unofficial Zepp (Amazfit/Huami) cloud client: email+password login, daily summaries, extras.

Shapes follow community reverse-engineering (no official API for personal use):
- login (current): huami-token (argrento) — AES-CBC encrypted form to api-user-us2.zepp.com
  `v2/registrations/tokens` → 303 Location with `access` → `v2/client/login` → `token_info`.
- login (legacy fallback) + `v1/data/band_data.json?query_type=summary`: micw/hacking-mifit-api.
- workouts `v1/sport/run/history.json`: rolandsz/Mi-Fit-and-Zepp-workout-exporter.
- `users/{uid}/events` (PAI, stress, SpO2): UNVERIFIED guesses, best-effort, failures ignored.
Only accounts with a Zepp email/password work (not Google/Apple/Xiaomi sign-in).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import time
import urllib.parse
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

import httpx

from .models import DaySummary, Workout

log = logging.getLogger(__name__)

# --- current Zepp login (huami-token, 2025) ---------------------------------------------------------
TOKENS_URL = "https://api-user-us2.zepp.com/v2/registrations/tokens"
LOGIN_URL = "https://api-mifit-us2.zepp.com/v2/client/login"
_KEY = b"xeNtBVqzDc6tuNTh"  # public constants from huami-token (the app's payload encryption)
_IV = b"MAAAYAAAAAAAAABg"
_APP_VER = "9.12.5"
_TOKENS_FORM = {
    "state": "REDIRECTION",
    "client_id": "HuaMi",
    "redirect_uri": "https://s3-us-west-2.amazonaws.com/hm-registration/successsignin.html",
    "region": "us-west-2",
    "token": ["access", "refresh"],
    "country_code": "US",
}
_TOKENS_HEADERS = {
    "app_name": "com.huami.midong",
    "appname": "com.huami.midong",
    "cv": f"151689_{_APP_VER}",
    "v": "2.0",
    "appplatform": "android_phone",
    "vn": _APP_VER,
    "user-agent": f"Zepp/{_APP_VER} (Pixel 4; Android 12; Density/2.75)",
    "x-hm-ekv": "1",
    "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
}
_LOGIN_FORM = {
    "device_model": "android_phone",
    "app_version": _APP_VER,
    "dn": "api-mifit.zepp.com,api-user.zepp.com,api-watch.zepp.com,auth.zepp.com",
    "third_name": "huami",
    "source": f"com.huami.watch.hmwatchmanager:{_APP_VER}:151689",
    "app_name": "com.huami.midong",
    "grant_type": "access_token",
    "allow_registration": "false",
    "lang": "en",
}
_LOGIN_HEADERS = {
    "app_name": "com.huami.webapp",
    "appname": "com.huami.webapp",
    "origin": "https://user.zepp.com",
    "referer": "https://user.zepp.com/",
    "accept": "application/json, text/plain, */*",
}
# --- legacy Mi Fit login (hacking-mifit-api) ------------------------------------------------------
LEGACY_TOKENS_URL = "https://api-user.huami.com/registrations/{email}/tokens"
LEGACY_LOGIN_URL = "https://account.huami.com/v2/client/login"
_LEGACY_DN = "account.huami.com,api-user.huami.com,api-watch.huami.com,api-mifit.huami.com"

DEFAULT_HOST = "api-mifit.huami.com"
SLEEP_MODES = {4: "light", 5: "deep", 7: "awake", 8: "rem"}  # 4/5 documented; 7/8 UNVERIFIED
WORKOUT_TYPES = {1: "run", 6: "walk", 8: "treadmill", 9: "cycling", 10: "indoor cycling", 14: "swim"}
LOGIN_BACKOFF_S = 1800


class ZeppError(RuntimeError):
    pass


class ZeppAuthError(ZeppError):
    pass


@dataclass
class ZeppToken:
    app_token: str
    user_id: str
    host: str
    account: str
    """sha256 of the lower-cased email: a cache for another account is ignored."""
    saved_at: float


def _account(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


def encrypt_form(form: dict[str, Any]) -> bytes:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    data = urllib.parse.urlencode(form, doseq=True).encode()
    padder = padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    enc = Cipher(algorithms.AES(_KEY), modes.CBC(_IV)).encryptor()
    return enc.update(padded) + enc.finalize()


def redirect_params(resp: httpx.Response) -> dict[str, str]:
    """`access`, `country_code`, … from the 303 Location of the tokens call."""
    loc = resp.headers.get("location")
    if resp.status_code not in (301, 302, 303) or not loc:
        raise ZeppAuthError(f"token request failed (HTTP {resp.status_code})")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
    out = {k: v[0] for k, v in q.items() if v}
    if "access" not in out:
        raise ZeppAuthError(f"login rejected ({out.get('error', 'no access code')})")
    return out


def host_from_login(data: dict[str, Any]) -> str | None:
    """Regional data host from the login response (e.g. api-mifit-de2.huami.com). Shape UNVERIFIED:
    looks for an `api-mifit*` host in `domains` ([{host}] or [{cnames: [...]}])."""
    for d in data.get("domains") or []:
        hosts = [d] if isinstance(d, str) else [d.get("host"), *(d.get("cnames") or [])]
        for h in hosts:
            if isinstance(h, str) and h.startswith("api-mifit"):
                return h
    return None


def token_from_login(data: dict[str, Any], account: str, host: str | None) -> ZeppToken:
    info = data.get("token_info") or {}
    if not info.get("app_token") or not info.get("user_id"):
        raise ZeppAuthError(f"login failed ({data.get('error_code') or data.get('result') or 'no token'})")
    return ZeppToken(
        str(info["app_token"]),
        str(info["user_id"]),
        host or host_from_login(data) or DEFAULT_HOST,
        account,
        time.time(),
    )


# --- payload parsing --------------------------------------------------------------------------------


def _int(v: Any) -> int | None:
    try:
        return round(float(v))
    except (TypeError, ValueError):
        return None


def _stage_minutes(stages: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for s in stages:
        start, stop = _int(s.get("start")), _int(s.get("stop", s.get("end")))
        if start is None or stop is None:
            continue
        mins = (stop - start) % 1440  # minutes since midnight, may wrap past midnight
        name = SLEEP_MODES.get(_int(s.get("mode")) or 0, "other")
        out[name] = out.get(name, 0) + mins
    return out


def parse_summary(day: str, b64: str) -> DaySummary:
    """One band_data.json `summary` (base64 JSON with `stp` steps and `slp` sleep)."""
    raw = json.loads(base64.b64decode(b64))
    stp, slp = raw.get("stp") or {}, raw.get("slp") or {}
    d = DaySummary(date=day, steps=_int(stp.get("ttl")), distance_m=_int(stp.get("dis")))
    d.kcal = _int(stp.get("cal"))
    st, ed = _int(slp.get("st")), _int(slp.get("ed"))
    if st and ed and ed > st:
        stages = _stage_minutes(slp.get("stage") or [])
        # dp/lt are documented; REM/awake only via stage modes (UNVERIFIED; assumes lt excludes REM)
        deep = _int(slp.get("dp")) if slp.get("dp") is not None else stages.get("deep", 0)
        light = _int(slp.get("lt")) if slp.get("lt") is not None else stages.get("light", 0)
        deep, light, rem = deep or 0, light or 0, stages.get("rem")
        awake = stages.get("awake", _int(slp.get("wk")))  # `wk` = awake minutes: UNVERIFIED
        total = deep + light + (rem or 0)
        if total:
            d.sleep_min, d.deep_min, d.light_min, d.rem_min, d.awake_min = total, deep, light, rem, awake
            d.bed_ts, d.wake_ts = st, ed
    rhr = _int(slp.get("rhr"))  # resting HR in slp: seen in exports, not documented
    d.resting_hr = rhr if rhr and 25 < rhr < 150 else None
    return d


def parse_workouts(items: list[dict[str, Any]], tz: tzinfo | None) -> dict[str, list[Workout]]:
    out: dict[str, list[Workout]] = {}
    for w in items:
        start = _int(w.get("trackid"))
        if not start:
            continue
        kind = WORKOUT_TYPES.get(_int(w.get("type")) or 0, f"type {w.get('type')}")
        wo = Workout(
            start_ts=start,
            kind=kind,
            minutes=round((_int(w.get("run_time")) or 0) / 60),
            distance_m=_int(w.get("dis")) or None,
            kcal=_int(w.get("calorie")) or None,
            avg_hr=_int(w.get("avg_heart_rate")) or None,
        )
        day = datetime.fromtimestamp(start, tz).date().isoformat()
        out.setdefault(day, []).append(wo)
    return out


def _ms_day(ts: Any, tz: tzinfo | None) -> str | None:
    t = _int(ts)
    if not t:
        return None
    return datetime.fromtimestamp(t / 1000 if t > 10**11 else t, tz).date().isoformat()


def parse_events(kind: str, items: list[dict[str, Any]], tz: tzinfo | None) -> dict[str, int]:
    """Per-day value from `events` items. All field names UNVERIFIED (best guesses)."""
    keys = {
        "pai": ("totalPai", "pai"),
        "stress": ("avgStress", "stress"),
        "spo2": ("spo2", "avgSpo2", "value"),
    }[kind]
    out: dict[str, int] = {}
    for it in items:
        day = _ms_day(it.get("timestamp") or it.get("time"), tz)
        val = next((_int(it[k]) for k in keys if it.get(k) is not None), None)
        if day and val is not None:
            out[day] = val  # last one of the day wins (PAI total is cumulative)
    return out


EVENT_TYPES = {"pai": "PaiHealthInfo", "stress": "all_day_stress", "spo2": "blood_oxygen"}


# --- client -----------------------------------------------------------------------------------------


class ZeppClient:
    def __init__(
        self,
        email: str,
        password: str,
        token_path: Path,
        *,
        host: str | None = None,
        tz: tzinfo | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 15,
    ) -> None:
        self._email = email.strip()
        self._password = password
        self.token_path = token_path
        self.host_override = host
        self.tz = tz
        self._transport = transport
        self._timeout = timeout
        self._token: ZeppToken | None = None
        self._lock = asyncio.Lock()
        self._login_failed_at = 0.0
        self._workouts_cache: tuple[date, dict[str, list[Workout]]] | None = None

    def __repr__(self) -> str:  # never show credentials
        return f"ZeppClient(token_path={self.token_path})"

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self._timeout, transport=self._transport)

    # token cache
    def _load(self) -> ZeppToken | None:
        try:
            tok = ZeppToken(**json.loads(self.token_path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return None
        return tok if tok.account == _account(self._email) else None

    def _save(self, tok: ZeppToken) -> None:
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.token_path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(tok), f)
        os.chmod(tmp, 0o600)
        tmp.replace(self.token_path)

    async def login(self) -> ZeppToken:
        """Fresh login (current flow, then the legacy Mi Fit flow); caches the token."""
        if time.time() - self._login_failed_at < LOGIN_BACKOFF_S:
            raise ZeppAuthError("login failed recently; retrying later")
        errors = []
        for flow in (self._login_zepp, self._login_legacy):
            try:
                tok = await flow()
            except (ZeppError, httpx.HTTPError, ValueError) as e:
                errors.append(f"{flow.__name__.removeprefix('_login_')}: {e}")
                continue
            self._token = tok
            self._save(tok)
            log.info("zepp: logged in (host %s)", tok.host)
            return tok
        self._login_failed_at = time.time()
        raise ZeppAuthError("; ".join(errors))

    async def _login_zepp(self) -> ZeppToken:
        form = {**_TOKENS_FORM, "emailOrPhone": self._email, "password": self._password}
        async with self._client() as c:
            r = await c.post(TOKENS_URL, content=encrypt_form(form), headers=_TOKENS_HEADERS)
            q = redirect_params(r)
            data = {
                **_LOGIN_FORM,
                "code": q["access"],
                "device_id": str(uuid.uuid4()),
                "country_code": q.get("country_code", "US"),
            }
            r = await c.post(LOGIN_URL, data=data, headers=_LOGIN_HEADERS)
        if r.status_code != 200:
            raise ZeppAuthError(f"login failed (HTTP {r.status_code})")
        return token_from_login(r.json(), _account(self._email), self.host_override)

    async def _login_legacy(self) -> ZeppToken:
        form = {
            "state": "REDIRECTION",
            "client_id": "HuaMi",
            "redirect_uri": "https://s3-us-west-2.amazonws.com/hm-registration/successsignin.html",
            "token": "access",
            "password": self._password,
        }
        url = LEGACY_TOKENS_URL.format(email=urllib.parse.quote(self._email))
        async with self._client() as c:
            q = redirect_params(await c.post(url, data=form))
            data = {
                "app_name": "com.xiaomi.hm.health",
                "dn": _LEGACY_DN,
                "device_id": "02:00:00:00:00:00",
                "device_model": "android_phone",
                "app_version": "4.0.9",
                "allow_registration": "false",
                "third_name": "huami",
                "grant_type": "access_token",
                "country_code": q.get("country_code", "US"),
                "code": q["access"],
            }
            r = await c.post(LEGACY_LOGIN_URL, data=data)
        if r.status_code != 200:
            raise ZeppAuthError(f"legacy login failed (HTTP {r.status_code})")
        return token_from_login(r.json(), _account(self._email), self.host_override)

    async def _ensure(self) -> ZeppToken:
        async with self._lock:
            if self._token is None:
                self._token = self._load()
            if self._token is None:
                await self.login()
            assert self._token is not None
            return self._token

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        """GET on the data host with the app token; one re-login on 401/403."""
        for attempt in (0, 1):
            tok = await self._ensure()
            path_ = path.format(uid=tok.user_id)
            headers = {"apptoken": tok.app_token, "appPlatform": "web", "appname": "com.xiaomi.hm.health"}
            async with self._client() as c:
                r = await c.get(f"https://{tok.host}{path_}", params=params, headers=headers)
            if r.status_code in (401, 403) and attempt == 0:
                async with self._lock:
                    self._token = None
                    await self.login()
                continue
            r.raise_for_status()
            return r.json()
        raise ZeppAuthError("unauthorized after re-login")

    # data
    async def summaries(self, start: date, end: date) -> list[DaySummary]:
        tok = await self._ensure()
        data = await self._get(
            "/v1/data/band_data.json",
            {
                "query_type": "summary",
                "device_type": "android_phone",
                "userid": tok.user_id,
                "from_date": start.isoformat(),
                "to_date": end.isoformat(),
            },
        )
        out = []
        for row in data.get("data") or []:
            if row.get("summary") and row.get("date_time"):
                try:
                    out.append(parse_summary(str(row["date_time"])[:10], row["summary"]))
                except (ValueError, TypeError, AttributeError):
                    log.debug("zepp: bad summary for %s", row.get("date_time"))
        return out

    async def workouts(self) -> dict[str, list[Workout]]:
        """The whole workout history; downloaded once per day, not on every refresh."""
        today = datetime.now(self.tz).date()
        if self._workouts_cache and self._workouts_cache[0] == today:
            return self._workouts_cache[1]
        data = await self._get("/v1/sport/run/history.json", {})
        parsed = parse_workouts((data.get("data") or {}).get("summary") or [], self.tz)
        self._workouts_cache = (today, parsed)
        return parsed

    async def events(self, kind: str, start: date, end: date) -> dict[str, int]:
        tz_name = getattr(self.tz, "key", None) or "UTC"
        t0 = datetime.combine(start, datetime.min.time(), self.tz).timestamp()
        t1 = datetime.combine(end + timedelta(days=1), datetime.min.time(), self.tz).timestamp()
        data = await self._get(
            "/users/{uid}/events",
            {
                "eventType": EVENT_TYPES[kind],
                "from": int(t0 * 1000),
                "to": int(t1 * 1000),
                "limit": 1000,
                "timeZone": tz_name,
            },
        )
        return parse_events(kind, data.get("items") or [], self.tz)

    async def fetch(self, start: date, end: date) -> list[DaySummary]:
        """Daily summaries + best-effort workouts, PAI, stress, SpO2 (each extra may fail silently)."""
        days = {d.date: d for d in await self.summaries(start, end)}

        async def extra(coro: Any) -> Any:
            try:
                return await coro
            except Exception as e:  # unverified endpoints: never fail the summary
                log.debug("zepp extra unavailable: %s", e)
                return {}

        wos, pai, stress, spo2 = await asyncio.gather(
            extra(self.workouts()),
            extra(self.events("pai", start, end)),
            extra(self.events("stress", start, end)),
            extra(self.events("spo2", start, end)),
        )
        lo, hi = start.isoformat(), end.isoformat()
        for day, items in wos.items():
            if lo <= day <= hi:
                days.setdefault(day, DaySummary(date=day)).workouts = items
        for attr, vals in (("pai", pai), ("stress_avg", stress), ("spo2", spo2)):
            for day, v in vals.items():
                if day in days:
                    setattr(days[day], attr, v)
        return sorted(days.values(), key=lambda d: d.date)
