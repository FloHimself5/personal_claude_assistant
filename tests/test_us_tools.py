"""Merged `us` chat tools: every action/mode of us_dates, us_surprise, us_bucket_list, us_question_answer,
us_interest and us_date_night. Fakes only."""

import pytest
from test_us import Pair

from personal_claude_assistant.us import tools as us_tools


@pytest.fixture
def run(tmp_path, monkeypatch):
    pair = Pair(tmp_path)
    handlers = {}
    real = us_tools.tool

    def capture(name, desc, schema):
        deco = real(name, desc, schema)

        def wrap(fn):
            handlers[name] = fn
            return deco(fn)

        return wrap

    monkeypatch.setattr(us_tools, "tool", capture)
    _server, names = us_tools.create_us_server(pair.a)

    async def call(tool_name, /, **args):
        out = await handlers[tool_name](args)
        return out["content"][0]["text"]

    call.pair = pair
    call.names = names
    return call


def test_tool_count_and_old_names_gone(run):
    assert len(run.names) == 12
    for old in ("date_list", "question_skip", "surprise_list", "bucket_deck", "interest_unshare"):
        assert f"mcp__us__us_{old}" not in run.names


async def test_dates_add_list_remove(run):
    assert "Saved date #" in await run("us_dates", action="add", title="Trip", date="2027-01-01", kind="trip")
    assert "Trip" in await run("us_dates", action="list")
    assert await run("us_dates", action="remove", id=999) == "No such date of yours."
    assert "Error" in await run("us_dates", action="bogus")


async def test_dates_add_error_and_remove(run):
    assert (await run("us_dates", action="add", title="", date="x")).startswith("Error")
    out = await run("us_dates", action="add", title="Anniv", date="06-01", yearly=True)
    i = int(out.split("#")[1].rstrip("."))
    assert await run("us_dates", action="remove", id=i) == "Removed."


async def test_surprise_create_list_cancel(run):
    out = await run("us_surprise", action="create", title="Trip", reveal_at="2027-03-01")
    i = int(out.split("#")[1].split()[0])
    assert "Trip" in await run("us_surprise", action="list")
    assert await run("us_surprise", action="cancel", id=i) == "Deleted."
    assert await run("us_surprise", action="list") == "None."
    assert await run("us_surprise", action="cancel", id=i) == "No such surprise."
    assert (await run("us_surprise", action="create", title="", reveal_at="x")).startswith("Error")
    assert "Error" in await run("us_surprise", action="nope")


async def test_bucket_list_views(run):
    assert await run("us_bucket_list", view="deck") == "Nothing to swipe."
    await run("us_bucket_add", title="Sauna", kind="activity")
    assert "Done:" in await run("us_bucket_list", view="matches")
    assert "Error" in await run("us_bucket_list", view="x")
    run.pair.b.bucket.add("Hike", "trip", run.pair.clock.now, "")
    assert "Hike" in await run("us_bucket_list", view="deck")


async def test_question_skip_and_answer(run):
    assert (await run("us_question_answer", skip=True)) == run.pair.a.skip()
    assert (await run("us_question_answer", text="")).startswith("Error")


async def test_interest_share_list_unshare(run):
    assert "Example" in await run("us_interest", action="share", name="Example FC", kind="team")
    assert await run("us_interest", action="list")
    assert await run("us_interest", action="unshare", name="Example FC")
    assert (await run("us_interest", action="share", name="")).startswith("Error")
    assert "Error" in await run("us_interest", action="x")


async def test_date_night_modes(run):
    assert await run("us_date_night", action="propose")
    assert "Error" in await run("us_date_night", action="x")
    assert (await run("us_date_night", action="ask", n=99)).startswith("Error")
