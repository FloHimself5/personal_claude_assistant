"""Tests for scripts/privacy_gate.py (fake data only)."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "privacy_gate", Path(__file__).resolve().parent.parent / "scripts" / "privacy_gate.py"
)
pg = importlib.util.module_from_spec(_SPEC)
sys.modules["privacy_gate"] = pg
_SPEC.loader.exec_module(pg)


MAC_HOME = "/Us" + "ers"  # built in two parts so the literal path never appears in the repo


def kinds(path: str, text: str, **kw) -> list[str]:
    return [f.kind for f in pg.scan_text(path, text, **kw)]


def test_email_flagged_but_examples_ok():
    assert kinds("a.md", "write to jane.doe@realmail.org") == ["email"]
    assert kinds("a.md", "a@example.com b@mail.example noreply@foo.io 1+x@users.noreply.github.com") == []


def test_private_ips_flagged_doc_ranges_ok():
    assert kinds("a.md", "host 192.168.1.20 and 100.100.1.2 and 10.1.2.3") == ["private-ip"] * 3
    assert kinds("a.md", "172.20.0.1") == ["private-ip"]
    assert kinds("a.md", "192.0.2.5 203.0.113.9 8.8.8.8 172.32.0.1 1.2.3.4.5") == []


def test_home_paths():
    assert kinds("a.py", f"p = '{MAC_HOME}/someguy/Documents'") == ["home-path"]
    assert kinds("a.py", "p = '/home/bobby/x'") == ["home-path"]
    assert kinds("a.py", "GET /home/rooms/{id}/picture") == []  # a route of the app API
    assert kinds("a.py", f"p = '{MAC_HOME}/<name>/x' '/home/user/x'") == []
    # Windows, as typed and as a string literal with doubled backslashes
    assert kinds("a.md", r"see C:\Users\someguy\Documents") == ["home-path"]
    assert kinds("a.py", r'p = "C:\\Users\\someguy\\x"') == ["home-path"]
    assert kinds("a.md", r"C:\Users\<name>\x and C:\Users\user\x and C:\Users\Public") == []


def test_tokens():
    fake = "ghp_" + "a" * 36
    assert kinds("a.py", f"t = '{fake}'") == ["token"]
    assert kinds("a.py", "-----BEGIN RSA PRIVATE KEY-----") == ["token"]
    assert kinds("a.py", "nothing here") == []


def _iban(country: str, bban: str) -> str:
    """An invented account number with the right check digits (built here, so none sits in the repo)."""
    digits = "".join(str(int(ch, 36)) for ch in bban + country + "00")
    return f"{country}{98 - int(digits) % 97:02d}{bban}"


def test_ibans_with_a_valid_check_sum():
    fake = _iban("DE", "123456780123456789")
    spaced = " ".join(fake[i : i + 4] for i in range(0, len(fake), 4))
    assert kinds("a.md", f"pay to {fake} please") == ["iban"]
    assert kinds("a.py", f'IBAN = "{spaced}"') == ["iban"]
    assert kinds("a.md", _iban("NL", "ABCD0123456789")) == ["iban"]
    wrong = fake[:2] + f"{(int(fake[2:4]) + 1) % 100:02d}" + fake[4:]
    assert kinds("a.md", f"{wrong} is a typo, DE89 3704 0044 0532 0130 00 the textbook sample") == []
    assert kinds("a.py", "key = 'AB12CDEF3456GHIJ7890' sha = 'DE0012345678'") == []
    assert "DE" not in str(pg.scan_text("a.md", fake)[0])  # the number itself is not printed


def test_numbers_that_can_be_a_real_chat_id():
    def made(ms: int) -> str:  # an id as the service builds it: time stamp in the upper bits
        return str(((ms - pg.CHAT_ID_EPOCH_MS) << 22) | 0x2A6F1)

    y2020, y2016 = made(1_590_000_000_000), made(1_440_000_000_000)
    assert len(y2020) == 18 and len(y2016) == 17
    assert kinds("config.example.yaml", f"owner_id: {y2020}") == ["chat-id"]
    assert kinds("tests/x.py", f'CHANNEL = "{y2016}"') == ["chat-id"]
    assert kinds("a.md", f"<@{y2020}> wrote in <#{y2016}>") == ["chat-id"]  # one finding per line
    assert y2020 not in str(pg.scan_text("a.md", y2020)[0])  # the number itself is not printed
    # hand-typed fakes, other long numbers, digits inside words/hex/decimals
    for ok in ("123456789012345678", "111111111111111111", "900000000000000001", "00340434161234567890"):
        assert kinds("a.py", f"id = {ok}") == [], ok
    assert kinds("a.py", f"x = 0.{y2020}; h = 'ab{y2020}'; v = {y2020}.5; n = {y2020}0000") == []
    # a time stamp inside the id that is still ahead cannot be a real id
    now = 1_700_000_000_000
    assert pg._real_chat_id(made(now - 1000), now) and not pg._real_chat_id(made(now + 86_400_000), now)


def test_telemetry_only_in_src_and_android():
    assert kinds("src/x.py", "import sentry_sdk") == ["telemetry"]
    assert kinds(
        "android/app/build.gradle.kts", 'implementation("com.google.firebase:firebase-analytics")'
    ) == ["telemetry"]
    assert kinds("docs/privacy.md", "we never use sentry_sdk") == []


def test_extra_patterns_do_not_leak_match():
    rx = [re.compile(r"secretname\d+")]
    out = pg.scan_text("a.md", "hi secretname42", extra=rx)
    assert [f.kind for f in out] == ["personal-pattern"]
    assert "secretname" not in str(out[0])


def test_allowlist_file_and_line_rules():
    rules = pg.load_allow("# c\nfoo/*.md\nbar.py::10\\.0\\.0\\.1\n")
    assert kinds("foo/x.md", "10.9.9.9", rules=rules) == []
    assert kinds("bar.py", "10.0.0.1", rules=rules) == []
    assert kinds("bar.py", "10.0.0.2", rules=rules) == ["private-ip"]


def test_scan_repo_and_cli(tmp_path):
    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "ok.txt").write_text("nothing\n")
    (tmp_path / "bad.txt").write_text("mail me: x@realdomain.org\nfoo mypattern here\n")
    git("add", ".")
    found = pg.scan_repo(tmp_path, "mypattern")
    assert {(f.path, f.kind) for f in found} == {
        ("bad.txt", "email"),
        ("bad.txt", "personal-pattern"),
    }
    (tmp_path / pg.ALLOWFILE).write_text("bad.txt\n")
    git("add", ".")
    assert pg.scan_repo(tmp_path, "") == []


def test_scan_repo_checks_file_names_too(tmp_path):
    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "mypattern-letter.txt").write_text("nothing\n")
    (tmp_path / "x@realdomain.org").mkdir()
    (tmp_path / "x@realdomain.org" / "scan.png").write_bytes(b"\x89PNG")  # content skipped, name is not
    git("add", ".")
    found = pg.scan_repo(tmp_path, "mypattern")
    assert {(f.path, f.line, f.kind) for f in found} == {
        ("notes/mypattern-letter.txt", 0, "personal-pattern"),
        ("x@realdomain.org/scan.png", 0, "email"),
    }
    (tmp_path / pg.ALLOWFILE).write_text("notes/*\n*.png::realdomain\n")
    git("add", ".")
    assert pg.scan_repo(tmp_path, "mypattern") == []


def test_repo_itself_is_clean():
    root = Path(__file__).resolve().parent.parent
    assert pg.scan_repo(root, "") == []


def test_files_an_instance_writes_into_its_folder_are_git_ignored():
    """A dev instance may live in the repo root: nothing it writes there may show up in `git status`."""
    from personal_claude_assistant.instances import overrides, registry

    root = Path(__file__).resolve().parent.parent
    names = [
        "config.yaml",
        "agents.yaml",
        ".env",
        registry.FILE_NAME,
        overrides.FILE_NAME,
        Path(overrides.FILE_NAME).with_suffix(".tmp").name,
        "data/state.db",
        "workspace/MEMORY.md",
        "private/notes.md",
        "logs/assistant.log",
        "NIGHT_REPORT.md",
    ]
    res = subprocess.run(
        ["git", "check-ignore", "--no-index", *names], cwd=root, capture_output=True, text=True, check=False
    )
    if res.returncode == 128:  # not a git checkout (a source archive)
        return
    assert sorted(res.stdout.split()) == sorted(names)
    templates = ["config.example.yaml", "agents.example.yaml", ".env.example"]
    res = subprocess.run(
        ["git", "check-ignore", "--no-index", *templates],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.stdout.split() == []
