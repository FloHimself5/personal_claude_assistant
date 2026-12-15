"""`uv run assistant-debug`: writes a masked debug bundle to data/debug/bundle-<ts>.md (for bug reports).

The file is readable by the owner only; bundles older than `KEEP_DAYS` are deleted with the next write."""

from __future__ import annotations

import argparse
import platform
import re
import subprocess
from collections.abc import Iterable, Mapping
from datetime import datetime
from importlib import metadata
from pathlib import Path
from typing import Any

import yaml

from .logsetup import ERRORS_FILE
from .redact import hide_names, hide_personal
from .tracker import ErrorGroup

SECRET_KEY = re.compile(r"(?i)token|secret|password|passwd|api_?key|credential|cookie|auth")
_SNOWFLAKE = re.compile(r"\b\d{15,20}\b")
"""Discord ids: not secret, but personal; masked in the bundle."""
KEEP_DAYS = 30
"""Bundles older than this are deleted when the next one is written."""


def tail(path: Path, n: int = 80) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return []


PERSONAL_KEY = re.compile(
    r"(?i)^(lat|lon|city|home|home_stop_id|address|street|destination|account|user_id|phone_name|calendars"
    r"|default_device|device|person|admin_name|host_address|public_url|partner|partner_zone)$"
)
"""Where the owner lives, goes and who they are: not secret, but nothing a bug report needs."""
PERSONAL_BLOCK = re.compile(
    r"(?i)^(extra_patterns|senders|company_aliases|item_map|category_rules|stocks|football|delegations"
    r"|redact_names|known_senders|addresses)$"
)
"""Lists and maps of personal entries (private patterns, companies, clubs, holdings, task texts, the
names and senders of the mail settings): only their size is shown, since names sit in their keys and
free text."""


def _flag_value(items: list[Any], i: int) -> bool:
    """Is `items[i]` the value of a secret-looking command-line flag (`--api-key`, `VALUE`)? A
    `--flag=value` in one word needs no help: the text pass over the bundle masks it."""
    prev = items[i - 1] if i else None
    return (
        isinstance(items[i], str)
        and isinstance(prev, str)
        and prev.startswith("-")
        and "=" not in prev
        and bool(SECRET_KEY.search(prev.replace("-", "_")))
    )


def mask_config(value: Any, key: str = "") -> Any:
    """Config dump with secret-looking and personal keys reduced to '<set>' / '<empty>' / '<n entries>'."""
    if PERSONAL_BLOCK.match(key) and isinstance(value, (Mapping, list)):
        return f"<{len(value)} entries>"
    hidden = SECRET_KEY.search(key) or PERSONAL_KEY.match(key)
    if hidden and not isinstance(value, (dict, list, bool)):
        return "<set>" if value else "<empty>"
    if isinstance(value, Mapping):
        return {k: mask_config(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return ["<set>" if _flag_value(value, i) else mask_config(v, key) for i, v in enumerate(value)]
    return value


def env_keys(path: Path) -> list[str]:
    """Keys defined in .env (values never read into the bundle)."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    keys = []
    for line in lines:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            keys.append(f"{k.strip().removeprefix('export ').strip()} ({'set' if v.strip() else 'empty'})")
    return keys


def versions() -> dict[str, str]:
    out = {"python": platform.python_version(), "platform": platform.platform(terse=True)}
    for dist in ("claude-agent-sdk", "discord.py", "personal-claude-assistant"):
        try:
            out[dist] = metadata.version(dist)
        except metadata.PackageNotFoundError:
            out[dist] = "not installed"
    return out


def git_head(cwd: Path) -> str:
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=cwd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "n/a"
    return r.stdout.strip() or "n/a"


def mask(text: str, home: str | None = None) -> str:
    return _SNOWFLAKE.sub("<id>", hide_personal(text, home))


def focus_section(
    group: ErrorGroup | None = None, job: Any | None = None, description: str = ""
) -> list[str]:
    """`## Focus` lines: what the investigation is about (an error group, a job, a description)."""
    if group is None and job is None and not description.strip():
        return []
    parts = ["## Focus", ""]
    if description.strip():
        parts += ["Problem described by the user:", description.strip()[:2000], ""]
    if group is not None:
        parts += [
            f"### Error #{group.id} {group.component} ×{group.count}",
            f"first {group.first_seen} · last {group.last_seen} · fp {group.fingerprint}",
            "",
            group.message,
        ]
        if group.last_traceback:
            parts += ["```", group.last_traceback.rstrip(), "```"]
        parts.append("")
    if job is not None:
        parts += [
            f"### Job `{job.id}` {job.agent} · mode {job.mode or '-'} · {job.status} · {job.updated_at}",
            f"task: {' '.join((job.task or '').split())[:600]}",
            f"error: {(job.error or '-').strip()[:1000]}",
        ]
        report = (job.report or job.summary or "").strip()
        if report:
            parts += ["report (end):", "```", report[-2000:], "```"]
        parts.append("")
    return parts


def build_bundle(
    *,
    errors_log: list[str],
    groups: Iterable[ErrorGroup],
    failed_jobs: Iterable[Any],
    config: Mapping[str, Any],
    env: list[str],
    vers: Mapping[str, str],
    head: str,
    now: datetime | None = None,
    home: str | None = None,
    focus: list[str] | None = None,
    names: Iterable[str] = (),
) -> str:
    """The whole bundle as Markdown; every part passes `redact` (plus Discord ids and $HOME masked).
    `names`: people's names to show as `<name>` wherever they turn up (log lines, tracebacks, tasks)."""
    now = now or datetime.now().astimezone()
    parts = [f"# Debug bundle {now.isoformat(timespec='seconds')}", "", *(focus or []), "## Versions"]
    parts += [f"- {k}: {v}" for k, v in vers.items()] + [f"- git HEAD: {head}", ""]
    parts += ["## Error groups (top 10)"]
    groups = list(groups)
    if not groups:
        parts.append("none")
    for g in groups:
        parts += [
            f"### #{g.id} {g.component} ×{g.count}",
            f"first {g.first_seen} · last {g.last_seen} · fp {g.fingerprint}",
            "",
            g.message,
        ]
        if g.last_traceback:
            parts += ["```", g.last_traceback.rstrip(), "```"]
        parts.append("")
    parts += ["## Failed jobs (last 10)"]
    jobs = list(failed_jobs)
    if not jobs:
        parts.append("none")
    for j in jobs:
        task = " ".join((j.task or "").split())[:200]
        err = (j.error or "").strip()[:500]
        parts += [f"- `{j.id}` {j.agent} · mode {j.mode or '-'} · {j.updated_at}", f"  task: {task}"]
        parts += [f"  error: {err}"]
    parts += ["", f"## Last {len(errors_log)} lines of {ERRORS_FILE}", "```", *errors_log, "```", ""]
    parts += [
        "## Config (secrets removed)",
        "```yaml",
        yaml.safe_dump(dict(config), sort_keys=False).rstrip(),
    ]
    parts += ["```", "", "## .env keys", *(f"- {k}" for k in env), ""]
    text = "\n".join(parts)
    return hide_names(mask(text, home), names)


def known_names(settings: Any) -> list[str]:
    """The names this instance already knows it should keep to itself: the mail setting
    `redact_names` (the owner, family), this instance's person, the admin and the partner."""

    def get(path: str) -> Any:
        value: Any = settings
        for part in path.split("."):
            value = getattr(value, part, None)
        return value

    listed = get("mail_triage.redact_names") or []
    single = [get("instance.person"), get("instance.admin_name"), get("mealplan.partner")]
    return [n for n in [*listed, *single] if isinstance(n, str) and n.strip()]


def write_bundle(
    settings: Any,
    now: datetime | None = None,
    error_id: int | None = None,
    job_id: str | None = None,
    description: str = "",
) -> Path:
    """Write the bundle; with `error_id` / `job_id` / `description` it starts with a Focus section."""
    from ..delegation.store import JobStore
    from .tracker import ErrorStore

    now = now or datetime.now().astimezone()
    db = settings.data_dir / "state.db"
    store = ErrorStore(db)
    jobs = JobStore(db)
    try:
        group = store.get(error_id) if error_id is not None else None
        job = jobs.get(job_id) if job_id else None
        focus = focus_section(group, job, description)
        failed = list(reversed(jobs.list_status("failed")))[:10]
        cfg = mask_config(settings.model_dump(mode="json"))
        text = build_bundle(
            errors_log=tail(settings.logging.dir / ERRORS_FILE, 80),
            groups=store.top(10),
            failed_jobs=failed,
            config=cfg,
            env=env_keys(settings.base_dir / ".env"),
            vers=versions(),
            head=git_head(settings.base_dir),
            now=now,
            home=str(Path.home()),
            focus=focus,
            names=known_names(settings),
        )
    finally:
        store.close()
    out = settings.data_dir / "debug" / f"bundle-{now.strftime('%Y%m%d-%H%M%S-%f')}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    prune_bundles(out.parent, now)
    out.write_text(text, encoding="utf-8")
    try:
        out.chmod(0o600)  # masked, but still this instance's errors and settings
    except OSError:
        pass
    return out


def prune_bundles(folder: Path, now: datetime, keep_days: int = KEEP_DAYS) -> int:
    """Delete `bundle-*.md` files older than `keep_days` (by modification time); returns how many."""
    cutoff = now.timestamp() - keep_days * 86400
    gone = 0
    for p in folder.glob("bundle-*.md"):
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink()
                gone += 1
        except OSError:
            continue
    return gone


def main() -> None:
    from ..config import load_settings

    parser = argparse.ArgumentParser(description="Write a masked debug bundle to data/debug/")
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args()
    print(write_bundle(load_settings(args.config)))


if __name__ == "__main__":
    main()
