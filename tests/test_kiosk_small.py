"""The kiosk page on a small screen (800x480, 7 inch Raspberry Pi display), checked without a browser."""

import re

import pytest

from personal_claude_assistant.kiosk.web import WEB

TARGETS = r"button|input|\.k |\.talk |\.kbd|\.rsw |\.dall|close|warn|arrow|seg|chat-"
SMALL = "(max-width: 860px), (max-height: 620px)"


def _read(name: str) -> str:
    return re.sub(r"/\*.*?\*/", "", (WEB / name).read_text(encoding="utf-8"), flags=re.S)


def _media(css: str) -> list[tuple[str, str]]:
    """Every (condition, body) of the top-level media blocks, in order."""
    out = []
    for m in re.finditer(r"@media ([^{]+)\{", css):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        out.append((m.group(1).strip(), css[m.end() : i - 1]))
    return out


def _matches(cond: str, w: int, h: int) -> bool:
    """Size conditions as the browser reads them: a comma is "or", "and" is "and"."""

    def part(p: str) -> bool:
        kind, value = (x.strip() for x in p.strip(" ()").split(":"))
        if kind == "orientation":
            return (h >= w) == (value == "portrait")
        if kind == "prefers-reduced-motion":
            return False
        have, want = (w if "width" in kind else h), int(value.removesuffix("px"))
        return have <= want if kind.startswith("max") else have >= want

    return any(all(part(p) for p in alt.split(" and ")) for alt in cond.split(","))


def _small() -> str:
    return next(body for cond, body in _media(_read("style.css")) if cond == SMALL)


@pytest.mark.parametrize("size", [(800, 480), (1024, 600), (800, 600), (720, 1280)])
def test_small_screens_get_the_small_layout(size):
    assert _matches(SMALL, *size)
    upright = [c for c, _ in _media(_read("style.css")) if "portrait" in c]
    assert len(upright) == 1 and _matches(upright[0], *size) == (size == (720, 1280))


@pytest.mark.parametrize("size", [(1280, 720), (1280, 800), (1920, 1080), (2560, 1440)])
def test_larger_screens_get_none_of_it(size):
    for name in ("style.css", "idle.css"):
        for cond, _ in _media(_read(name)):
            assert not (cond.find("max-") >= 0 and _matches(cond, *size)), (name, cond, size)


def test_the_small_layout_comes_last_so_nothing_overrides_it():
    conds = [c for c, _ in _media(_read("style.css"))]
    assert conds[-1] == "(prefers-reduced-motion: reduce)"
    assert conds.index(SMALL) > max(i for i, c in enumerate(conds) if "1100px" in c or "1700px" in c)


def test_nothing_is_smaller_than_16_px_on_small_screens():
    for cond, body in _media(_read("style.css")):
        if "max-" not in cond:
            continue
        for rule, size in re.findall(r"([^{}]+)\{[^{}]*?font(?:-size)?:[^;}]*?(\d+)(?:px|(?=[;} ]))", body):
            assert int(size) >= 16 or (size == "0" and ".short" in rule), (cond, rule.strip(), size)


def test_touch_targets_are_48_px_and_the_keyboard_has_room_for_them():
    body = _small()
    assert "button, input { min-height: 48px; min-width: 48px; }" in body
    for rule, px in re.findall(r"([^{}]+)\{[^{}]*?min-height: (\d+)px", body):
        if ".sub" not in rule and re.search(TARGETS, rule):
            assert int(px) >= 48, (rule.strip(), px)
    kbh = int(re.search(r"--kbh: (\d+)px", body).group(1))
    assert kbh >= 4 * 48 + 3 * 8 + 2 * 10  # four rows, the gaps, the padding
    assert 480 - kbh >= 230  # the panel's input and two rows stay in view above it
    assert ".kb-keys, .kb-row { gap: 8px; }" in _read("style.css")


def test_icons_replace_words_only_on_small_screens_and_keep_their_label():
    css, js = _read("style.css"), _read("app.js")
    outside = css
    for _, body in _media(css):
        outside = outside.replace(body, "")
    assert ".sm { display: none; }" in outside and ".short" not in outside
    helper = js.split("function shortFor(b, icon)", 1)[1].split("\n  }\n", 1)[0]
    assert 'setAttribute("aria-label", b.textContent)' in helper
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for icon in ("lights", "plugs", "close"):
        assert f'id="i-{icon}"' in html


def test_the_panel_says_which_one_it_is_and_the_orb_may_shrink():
    js, body = _read("app.js"), _small()
    assert js.count(".dataset.panel = name;") == 2  # opened from a tile, switched in the header
    for name in ("shopping", "timer"):
        assert f'#drawer[data-panel="{name}"]' in body
    assert "h < 420 ? 84 : 130" in js  # only a low stage gets the small orb
    assert "transition" not in body and "animation" not in body  # nothing new moves
