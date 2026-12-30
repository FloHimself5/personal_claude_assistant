"""The colour glide at the kiosk: the page's button (kiosk/web/glide.js), what a kiosk may ask for on a
person's instance and on the household's, and the kiosk model's narrow tools for the glide and the party."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from personal_claude_assistant.app_api.kiosk_routes import KIOSK_ROUTES
from personal_claude_assistant.core.kiosk import KIOSK_PROMPT
from personal_claude_assistant.instances import cli
from personal_claude_assistant.kiosk.web import ASSETS, WEB
from tests.test_household_instance import (  # noqa: F401
    ALEX,
    Running,
    _say,
    _until,
    equipment,
    offline,
    root,
)

GLIDE = "mcp__kiosk_glide__colour_glide"
PARTY = "mcp__kiosk_party__party"


def test_the_page_logic_under_node():
    if not (node := shutil.which("node")):
        pytest.skip("node not available")
    js = Path(__file__).parent / "js" / "glide_test.js"
    r = subprocess.run([node, str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_page_loads_it():
    html, js, app = ((WEB / n).read_text(encoding="utf-8") for n in ("index.html", "glide.js", "app.js"))
    assert ASSETS["glide.js"].startswith("text/javascript") and '"/kiosk/glide.js"' in app
    assert html.index('src="/kiosk/glide.js"') < html.index('src="/kiosk/app.js"')
    assert 'id="tile-lights-glide"' in html and "innerHTML" not in js
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert re.search(r"#drawer \.gl-pill \{ min-height: 44px", css)  # the smallest touch target


@pytest.fixture
async def both(root, monkeypatch, offline, equipment):  # noqa: F811
    """Alex's own instance and the household's, on the same bridge."""
    raw = {**ALEX, "app": {"enabled": True, "user_id": "u"}, "channels": {"discord": {"enabled": False}},
           "media": {"stt_hotwords": ["Jarvis", "party party"]}}  # fmt: skip
    raw |= {k: {"enabled": False} for k in ("health", "calendar", "credits", "connectivity", "doctor")}
    raw["smarthome"] = {"enabled": True, "glide": {"lights": ["Lamp One"]}}
    raw["party"] = {**ALEX["party"], "phrases": ["party party", "dance"]}
    raw["plugs"] = {**ALEX["plugs"], "alerts": []}
    (root / "instances" / "alex" / "config.yaml").write_text(yaml.safe_dump(raw))
    assert cli.main(["new", "home", "--household", "--like", "alex", "--no-service"]) == 0
    return [Running(root / "instances" / n, monkeypatch) for n in ("alex", "home")]


async def test_the_household_takes_the_words_and_the_lamps_along(both):
    alex, home = (run.settings for run in both)
    assert home.party.phrases == alex.party.phrases == ["party party", "dance"]
    assert home.media.stt_hotwords == alex.media.stt_hotwords == ["Jarvis", "party party"]
    assert home.smarthome.glide.lights == ["Lamp One"]


async def test_a_kiosk_may_let_lamps_glide_that_it_may_switch_and_nothing_else(both):
    assert ("POST", "/home") in KIOSK_ROUTES and not any("glide" in path for _, path in KIOSK_ROUTES)
    for run in both:
        async with run:
            kiosk = run.device("kiosk")

            async def post(status, kiosk=kiosk, run=run, **body):
                r = await run.http.post("/api/v1/home", headers=kiosk, json={"action": "glide", **body})
                assert r.status_code == status, r.text
                return r.json()

            async def lamps(kiosk=kiosk, run=run):
                j = (await run.http.get("/api/v1/home", headers=kiosk)).json()
                every = j["other_lights"] + [x for g in j["groups"] for x in g["lights"]]
                return {x["id"]: x["glide"] for x in every}

            assert set(await lamps()) == {"l1", "l2", "l3"}
            ocean = {"palette": "ocean", "speed": "medium"}
            await post(200, type="light", id="l1", **ocean)
            assert await lamps() == {"l1": ocean, "l2": None, "l3": None}
            await post(400, type="light", id="l2")  # shows no colours
            await post(404, type="light", id="somewhere-else")
            await post(400, type="device", id="l1")
            await post(400, type="light", id="l1", palette="neon")
            await post(404, type="light", id="l1", **{"with": [{"type": "light", "id": "x"}]})
            assert (await lamps())["l1"] == ocean  # a refused request changes nothing
            # the same rules as in the app: another choice ends it
            r = await run.http.post(
                "/api/v1/home",
                headers=kiosk,
                json={"action": "light", "type": "light", "id": "l1", "on": False},
            )
            assert r.status_code == 200 and (await lamps())["l1"] is None
            await post(200, type="light", id="l3", **ocean)
            await post(200, type="light", id="l3", on=False)
            assert (await lamps())["l3"] is None


async def test_the_model_can_start_both_but_only_what_the_config_names(both, equipment, monkeypatch):  # noqa: F811
    from personal_claude_assistant.party import service as party_service

    monkeypatch.setattr(party_service, "BEAT", 0.02)
    monkeypatch.setattr(party_service, "MIN_GAP", 0.02)
    assert "misheard" in KIOSK_PROMPT and "never a scene" in KIOSK_PROMPT
    _, tree = equipment
    for run in both:
        options = run.app.agent._options(None, "p", None, session_key="app:kiosk:1")
        assert {GLIDE, PARTY} <= set(options.allowed_tools)
        assert "mcp__homeglide__light_glide" not in options.allowed_tools
        if run is both[0]:  # the person's own chat has the full tool and not these
            assert not {"kiosk_glide", "kiosk_party"} & set(
                run.app.agent._options(None, "p", None, session_key="app:u").mcp_servers
            )
        glide = run.app.smarthome.glide if hasattr(run.app, "smarthome") else None
        glide = glide or next(a.service for a in run.app.features if a.feature.name == "smarthome_glide")
        said = await _say(run, GLIDE, action="start", palette="ocean", target="Floor Spot")
        assert "Lamp One" in said and glide.view() == {"l1": {"palette": "ocean", "speed": "slow"}}
        await _say(run, GLIDE, action="stop")
        assert glide.view() == {}
        assert "not one of" in await _say(run, GLIDE, action="explode")

        async with run:
            said = await _say(run, PARTY, action="start", plug="Fridge")
            svc = next(a.service for a in run.app.features if a.feature.name == "party")

            async def dances():
                return len(tree.switched) > 2

            await _until(dances)
            assert said and svc.names == ["Kettle"]
            await _say(run, PARTY, action="stop")

            async def over(svc=svc):
                return svc._task.done()

            await _until(over)
            tree.switched.clear()
