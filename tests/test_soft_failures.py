"""R05: soft failures (could not do it, tool error, asked twice) found locally, redacted, shown in the weekly
review as proposals only. Fakes only."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import FeedbackConfig
from personal_claude_assistant.debugger import soft_failures as sf
from personal_claude_assistant.debugger.nightly import NightlyDebug
from personal_claude_assistant.feedback.feature import WeeklyReview

SECRET_MAIL = "jane.doe@example.org"


def _t(i, role, text, created, chat="c1"):
    return {"id": i, "chat_id": chat, "role": role, "text": text, "created": created}


def test_classify_en_de_and_tool_errors():
    assert sf.classify("I can't do that right now") == ("cant", "missing tool")
    assert sf.classify("Ich kann das leider nicht.") == ("cant", "missing tool")
    assert sf.classify("The lights feature is not enabled, so I cannot switch them") == (
        "cant",
        "feature off",
    )
    assert sf.classify("Tool error: light_set failed") == ("tool_error", "wrong tool chosen")
    assert sf.classify("Done, the lamp is on.") is None


def test_find_cant_and_repeat_within_window():
    turns = [
        _t(1, "user", "turn the lamp on", 1000),
        _t(2, "assistant", "I can't control lamps", 1005),
        _t(3, "user", "what is the weather", 2000),
        _t(4, "assistant", "Sunny", 2002),
        _t(5, "user", "play some jazz", 3000),
        _t(6, "assistant", "Playing.", 3003),
        _t(7, "user", "play some jazz please", 3100),  # same ask again within 5 min
        _t(8, "assistant", "Playing.", 3103),
        _t(9, "user", "play some jazz", 9000),  # far later: not a repeat
    ]
    found = sf.find(turns)
    assert [(f.kind, f.request) for f in found] == [
        ("cant", "turn the lamp on"),
        ("repeat", "play some jazz"),
    ]
    assert found[1].fix == "wrong tool chosen"


def test_collected_text_is_redacted_and_deduplicated(tmp_path):
    turns = [
        _t(1, "user", f"mail {SECRET_MAIL} from /Users/someone/x", 1000),
        _t(2, "assistant", f"I can't, token=sk-{'ant-abcdefghijklmnopqrstuvwx'} for {SECRET_MAIL}", 1002),
    ]
    store = sf.SoftFailureStore(tmp_path / "soft.json", clock=lambda: 2000.0)
    log = SimpleNamespace(turns_since=lambda since: turns)
    assert sf.collect(log, store) == 1
    assert sf.collect(log, store) == 0  # same turn again: no duplicate
    raw = (tmp_path / "soft.json").read_text()
    assert SECRET_MAIL not in raw and "/Users/someone" not in raw and "sk-ant-abcdefgh" not in raw
    assert len(store.load()) == 1


def test_store_drops_old_items(tmp_path):
    now = 100 * 86400.0
    store = sf.SoftFailureStore(tmp_path / "s.json", clock=lambda: now)
    old = sf.SoftFailure(1, "cant", "missing tool", "a", "b", now - 20 * 86400)
    new = sf.SoftFailure(2, "cant", "missing tool", "c", "d", now - 3600)
    store.add([old, new])
    assert [f.message_id for f in store.load()] == [2]


def test_applog_turns_since(tmp_path):
    t = [1000.0]
    log = AppLog(tmp_path / "app.db", clock=lambda: t[0])
    log.add_message("c", "user", "hello", {})
    t[0] = 2000.0
    log.add_message("c", "assistant", "I can't", {})
    assert [m["text"] for m in log.turns_since(1500)] == ["I can't"]
    assert {"id", "chat_id", "role", "text", "created"} <= set(log.turns_since(0)[0])


async def test_nightly_collects_soft_failures_and_survives_errors(tmp_path):
    calls = []
    nd = object.__new__(NightlyDebug)
    nd.soft = lambda: calls.append(1) or 2
    nd.lock = SimpleNamespace(acquire=lambda: False, release=lambda: None)
    assert await NightlyDebug.run_once(nd) == "locked" and calls == [1]

    def boom():
        raise RuntimeError("db gone")

    nd.soft = boom
    assert await NightlyDebug.run_once(nd) == "locked"  # a failing scan never stops the check


class FakeLlm:
    def __init__(self, answer=""):
        self.answer, self.prompts = answer, []

    async def oneshot(self, prompt, **kw):
        self.prompts.append(prompt)
        return self.answer


async def test_weekly_review_has_soft_section_without_model_call(tmp_path):
    now = datetime(2026, 12, 13, 20, 0, tzinfo=UTC)
    store = sf.SoftFailureStore(tmp_path / "soft.json", clock=lambda: now.timestamp())
    store.add(sf.find([
        _t(1, "user", f"call {SECRET_MAIL}", now.timestamp() - 3600),
        _t(2, "assistant", "I cannot send mail", now.timestamp() - 3500),
    ]))  # fmt: skip
    posted, llm = [], FakeLlm()

    async def post(text, card):
        posted.append((text, card))

    log = SimpleNamespace(feedback_since=lambda since, rating: [])
    rev = WeeklyReview(
        FeedbackConfig(), lambda: log, lambda: llm, post, tmp_path / "s.json", lambda: now, soft=store.since
    )
    assert await rev.review(now) is True
    text, card = posted[0]
    assert llm.prompts == []  # nothing to rate: no model call, nothing leaves the machine
    assert "Soft failures" in text and "missing tool" in text and "nothing applied" in text
    assert SECRET_MAIL not in text and SECRET_MAIL not in json.dumps([s.lines for s in card.sections])


async def test_weekly_review_without_any_data_posts_nothing(tmp_path):
    now = datetime(2026, 12, 13, 20, 0, tzinfo=UTC)
    log = SimpleNamespace(feedback_since=lambda since, rating: [])
    rev = WeeklyReview(
        FeedbackConfig(),
        lambda: log,
        lambda: None,
        None,
        tmp_path / "s.json",
        lambda: now,
        soft=lambda s: [],  # type: ignore[arg-type]
    )
    assert await rev.review(now) is False
