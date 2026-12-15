"""The scan itself: pure filesystem + git, no model, never returns a secret value (only path, line, kind)."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import stat
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ..diagnostics import redact as R

HIGH, MEDIUM, LOW = "high", "medium", "low"
SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".trash",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
}
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_SECRET_NAMES = (
    ".env*",
    "*token*.json",
    "*_token",  # bare token files without a suffix: dashboard_token, lidl_token
    "client_secret*.json",
    "*credentials*",
    "*.key",
    "*hue*key*",
    "*spotify*cache*",
    "*.pem",
)
_DB_SUFFIXES = (".db", ".db-wal", ".db-shm", ".db-journal")
_CODE_SUFFIXES = {".py", ".md", ".kt", ".yaml.example", ".txt", ".html", ".js", ".ts", ".sh"}
_DB_SUFFIXES = (".db", ".db-wal", ".db-shm", ".db-journal")
"""A database and SQLite's side files: the write-ahead log holds the newest rows and keeps the mode it was
created with, also after the database itself was tightened."""
_EXPECTED_SECRET_FILES = ("config.yaml", "agents.yaml")
"""Hold secrets by design: their permissions are checked, their content is not."""


@dataclass(frozen=True)
class Finding:
    path: str
    kind: str
    severity: str
    line: int = 0
    digest: str = ""
    """Identifies the exact state (content hash or mode); same path+kind+line+digest = same finding."""

    @property
    def key(self) -> str:
        return f"{self.path}|{self.kind}|{self.line}|{self.digest}"


@dataclass
class ScanResult:
    findings: list[Finding]
    files: int
    fixed: list[str]


def is_secret_file(path: Path, data_dir: Path | None = None) -> bool:
    name = path.name.lower()
    if ".example" in name or name.endswith(".md"):
        return False
    if path.suffix.lower() in _CODE_SUFFIXES:
        return False
    if any(fnmatch.fnmatch(name, p) for p in _SECRET_NAMES):
        return True
    return bool(name.endswith(_DB_SUFFIXES) and data_dir is not None and path.is_relative_to(data_dir))


def _secret_kinds(line: str) -> list[str]:
    """Kinds of secret on one line (the value is matched, never kept)."""
    out: list[str] = []
    if _PRIVATE_KEY.search(line):
        out.append("private key")
    if R._SHAPES.search(line) or R._SK.search(line) or R._BEARER.search(line):
        out.append("token")
    if R._USERINFO.search(line):
        out.append("url credentials")
    if R._IBAN.search(line):
        out.append("iban")
    for m in [] if out else R._KV.finditer(line):
        val = (m.group(0)[len(m["key"]) + len(m["sep"]) :]).strip("\"'")
        if len(val) >= 8 and not re.search(r"[(){}$<]", val) and (re.search(r"\d", val) or len(val) >= 16):
            out.append("password/secret assignment")
            break
    return out


def _read_text(path: Path, limit: int) -> str | None:
    try:
        if path.stat().st_size > limit:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data[:8192] else data.decode("utf-8", errors="replace")


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:12]


def scan_text(path: str, text: str, patterns: list[re.Pattern[str]], leak: bool = False) -> list[Finding]:
    dg = _digest(text)
    out: list[Finding] = []
    for n, line in enumerate(text.splitlines(), 1):
        for kind in dict.fromkeys(_secret_kinds(line)):
            out.append(Finding(path, f"secret in {'repo file' if leak else 'file'}: {kind}", HIGH, n, dg))
        if leak and any(p.search(line) for p in patterns):
            out.append(Finding(path, "repo leak: private pattern", HIGH, n, dg))
    return out


class Scanner:
    def __init__(
        self,
        roots: Iterable[Path],
        *,
        data_dir: Path,
        executable_roots: Iterable[Path] = (),
        repo: Path | None = None,
        window_s: float = 86400,
        ignore: Iterable[str] = (),
        extra_patterns: Iterable[str] = (),
        fix_permissions: bool = False,
        max_bytes: int = 2 * 1024 * 1024,
        now: float | None = None,
        platform: str = sys.platform,
    ) -> None:
        import time

        self.roots = [r.resolve() for r in roots if r.exists()]
        self.data_dir = data_dir.resolve()
        self.exec_roots = [r.resolve() for r in executable_roots]
        self.repo = repo.resolve() if repo and repo.exists() else None
        self.since = (time.time() if now is None else now) - window_s
        self.ignore = list(ignore)
        self.patterns = [re.compile(p) for p in extra_patterns]
        self.fix = fix_permissions
        # Windows keeps access rules in ACLs: Python reports every file there as 0o666 and chmod only
        # toggles read-only, so the mode checks would flag (or "fix") every file, every night.
        self.modes = platform != "win32"
        self.max_bytes = max_bytes
        self.findings: list[Finding] = []
        self.fixed: list[str] = []
        self.files = 0
        self._seen: set[Path] = set()

    def ignored(self, path: Path) -> bool:
        s = str(path)
        return any(fnmatch.fnmatch(s, g) or fnmatch.fnmatch(path.name, g) for g in self.ignore)

    def run(self) -> ScanResult:
        for root in self.roots:
            self._walk(root)
        if self.repo is not None:
            self._repo_leaks()
        return ScanResult(self.findings, self.files, self.fixed)

    def _add(self, f: Finding) -> None:
        if f not in self.findings:
            self.findings.append(f)

    def _walk(self, root: Path) -> None:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            base = Path(dirpath)
            for name in [*dirnames, *filenames]:
                p = base / name
                if p in self._seen or self.ignored(p):
                    continue
                self._seen.add(p)
                try:
                    st = p.lstat()
                except OSError:
                    continue
                if st.st_mtime < self.since:
                    continue
                if stat.S_ISLNK(st.st_mode):
                    self._symlink(p)
                elif stat.S_ISDIR(st.st_mode):
                    self._mode_checks(p, st, is_dir=True)
                elif stat.S_ISREG(st.st_mode):
                    self.files += 1
                    self._mode_checks(p, st, is_dir=False)
                    self._content(p)

    def _symlink(self, p: Path) -> None:
        try:
            target = p.resolve()
        except (OSError, RuntimeError):
            return
        allowed = [*self.roots, *([self.repo] if self.repo else [])]
        if not any(target == r or target.is_relative_to(r) for r in allowed):
            self._add(Finding(str(p), "symlink points outside the allowed folders", MEDIUM, 0, "link"))

    def _mode_checks(self, p: Path, st: os.stat_result, *, is_dir: bool) -> None:
        if not self.modes:
            return
        mode = stat.S_IMODE(st.st_mode)
        tag = oct(mode)
        if mode & 0o002:
            self._add(Finding(str(p), "world-writable " + ("folder" if is_dir else "file"), MEDIUM, 0, tag))
        if is_dir:
            return
        if is_secret_file(p, self.data_dir) and mode & 0o077:
            if self.fix:
                try:
                    p.chmod(0o600)
                    self.fixed.append(str(p))
                    return
                except OSError:
                    pass
            self._add(Finding(str(p), "secret file readable by group/others", MEDIUM, 0, tag))
        if mode & 0o111 and any(p.is_relative_to(r) for r in self.exec_roots):
            self._add(Finding(str(p), "executable file", LOW, 0, tag))

    def _content(self, p: Path) -> None:
        if p.name in _EXPECTED_SECRET_FILES or is_secret_file(p, self.data_dir):
            return
        text = _read_text(p, self.max_bytes)
        if text is not None:
            for f in scan_text(str(p), text, self.patterns):
                self._add(f)

    # ---- repo ----
    def _git(self, *args: str) -> list[str]:
        try:
            out = subprocess.run(
                ["git", "-C", str(self.repo), *args, "-z"], capture_output=True, timeout=60, check=True
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        return [x.decode("utf-8", "replace") for x in out.split(b"\0") if x]

    def _repo_leaks(self) -> None:
        assert self.repo is not None
        for rel in self._git("ls-files", "--others", "--exclude-standard"):
            self._leak_scan(self.repo / rel, untracked=True)
        if self.patterns:
            for rel in self._git("ls-files"):
                p = self.repo / rel
                try:
                    if p.stat().st_mtime < self.since:
                        continue
                except OSError:
                    continue
                self._leak_scan(p, untracked=False)

    def _leak_scan(self, p: Path, untracked: bool) -> None:
        if self.ignored(p) or any(part in SKIP_DIRS for part in p.parts) or not p.is_file():
            return
        text = _read_text(p, self.max_bytes)
        if text is None:
            return
        for f in scan_text(str(p), text, self.patterns, leak=True):
            dup = any(
                o.path == f.path and o.line == f.line and o.kind.startswith("secret") for o in self.findings
            )
            if (untracked or f.kind == "repo leak: private pattern") and not dup:
                self._add(f)
