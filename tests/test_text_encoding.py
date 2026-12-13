"""Text files are read and written with an explicit encoding. Without one Python uses the OS default, which
is cp1252 on Windows: a config or note with an umlaut would be read as garbage or fail to be written."""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import yaml

from personal_claude_assistant.config import load_settings

SRC = Path(__file__).resolve().parents[1] / "src" / "personal_claude_assistant"
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


@functools.cache
def _tree(source: str) -> ast.Module:
    """Both guards walk every source file: parse each one once."""
    return ast.parse(source)


def _mode(call: ast.Call, pos: int) -> str | None:
    """The literal mode of an ``open``-like call ("r" when omitted), None when it is not a literal."""
    node = next((k.value for k in call.keywords if k.arg == "mode"), None)
    if node is None and len(call.args) > pos:
        node = call.args[pos]
    if node is None:
        return "r"
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def implicit_encoding(source: str) -> list[int]:
    """Line numbers of text-mode file calls that rely on the default encoding."""
    out: list[int] = []
    for node in ast.walk(_tree(source)):
        if not isinstance(node, ast.Call) or any(k.arg in ("encoding", None) for k in node.keywords):
            continue
        f = node.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
        owner = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
        if name == "read_text":  # Path.read_text(); a positional argument is the encoding
            bad = not node.args
        elif name == "write_text":  # Path.write_text(data); a second positional argument is the encoding
            bad = len(node.args) == 1
        elif isinstance(f, ast.Name) and name == "open":
            bad = "b" not in (_mode(node, 1) or "b")
        elif name == "fdopen" and owner == "os":
            bad = "b" not in (_mode(node, 1) or "b")
        elif name == "open" and owner not in ("os", "webbrowser") and node.args:  # path.open("w")
            mode = _mode(node, 0)
            bad = mode is not None and set(mode) <= set("rwax+t")
        else:
            bad = False
        if bad:
            out.append(node.lineno)
    return out


def test_detector_knows_the_call_shapes():
    bad = (
        "p.read_text()",
        "p.write_text(data)",
        "open(p)",
        "open(p, 'a+')",
        "open(p, mode='w')",
        "os.fdopen(fd, 'w')",
        "p.open('w')",
    )
    good = (
        "p.read_text(encoding='utf-8')",
        "p.read_text('utf-8')",
        "p.write_text(data, encoding='utf-8')",
        "p.write_text(data, 'utf-8')",
        "store.write_text(category, name, content, mode)",
        "open(p, 'rb')",
        "open(p, 'a', encoding='utf-8')",
        "os.fdopen(fd, 'wb')",
        "os.open(p, flags, 0o600)",
        "p.open('rb')",
        "service.open()",
        "webbrowser.open(url)",
    )
    assert [s for s in bad if not implicit_encoding(s)] == []
    assert [s for s in good if implicit_encoding(s)] == []


def test_no_text_file_call_relies_on_the_default_encoding():
    found = [
        f"{p.relative_to(root)}:{n}"
        for root in (SRC, SCRIPTS)
        for p in sorted(root.rglob("*.py"))
        for n in implicit_encoding(p.read_text(encoding="utf-8"))
    ]
    assert not found, "no encoding= at: " + ", ".join(found)


def strict_locale_output(source: str) -> list[int]:
    """Line numbers of ``subprocess.<call>(..., text=True)`` without ``encoding=`` or ``errors=``: the
    output is then decoded strictly in the locale's code page, and one odd byte raises UnicodeDecodeError
    (on Windows an umlaut in a console tool's message is enough)."""
    out: list[int] = []
    for node in ast.walk(_tree(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        owner = node.func.value
        if not (isinstance(owner, ast.Name) and owner.id == "subprocess"):
            continue
        names = {k.arg for k in node.keywords}
        if names & {"text", "universal_newlines"} and not names & {"encoding", "errors", None}:
            out.append(node.lineno)
    return out


def test_no_subprocess_output_is_decoded_strictly_in_the_locale():
    assert strict_locale_output("subprocess.run(a, capture_output=True, text=True)") == [1]
    assert strict_locale_output("subprocess.Popen(a, universal_newlines=True)") == [1]
    for ok in (
        "subprocess.run(a, capture_output=True, text=True, errors='replace')",
        "subprocess.run(a, capture_output=True, encoding='utf-8')",
        "subprocess.run(a, capture_output=True)",
        "subprocess.run(a, **kw)",
        "run(a, text=True)",
    ):
        assert strict_locale_output(ok) == []
    found = [
        f"{p.relative_to(root)}:{n}"
        for root in (SRC, SCRIPTS)
        for p in sorted(root.rglob("*.py"))
        for n in strict_locale_output(p.read_text(encoding="utf-8"))
    ]
    assert not found, "text=True without encoding=/errors= at: " + ", ".join(found)


def test_config_is_read_as_utf8_whatever_the_os_default_is(tmp_path, monkeypatch):
    """A Windows default (cp1252) must not turn the umlauts of ``config.yaml`` into garbage."""
    cfg = tmp_path / "config.yaml"
    raw = {"routines": {"briefing": {"person": "Jörg Müßig"}}}
    cfg.write_bytes(yaml.safe_dump(raw, allow_unicode=True).encode("utf-8"))
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    real = Path.read_text

    def cp1252_default(self, encoding=None, errors=None, **kw):
        return real(self, encoding=encoding or "cp1252", errors=errors, **kw)

    monkeypatch.setattr(Path, "read_text", cp1252_default)
    assert load_settings(cfg).routines.briefing.person == "Jörg Müßig"
