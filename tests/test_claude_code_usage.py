import json
import os
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from personal_claude_assistant.usage import claude_code as cc

T0 = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


def line(ts, cwd="/x/proj", mid="m1", rid="r1", out=5, model="claude-test"):
    return json.dumps(
        {
            "type": "assistant",
            "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "cwd": cwd,
            "sessionId": "s",
            "requestId": rid,
            "message": {
                "id": mid,
                "model": model,
                "usage": {
                    "input_tokens": 1,
                    "cache_creation_input_tokens": 2,
                    "cache_read_input_tokens": 3,
                    "output_tokens": out,
                },
            },
        }
    )


def write(path: Path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


SINCE = datetime(2000, 1, 1, tzinfo=UTC)


def ident(c):
    return c


def test_dedupe_keeps_last(tmp_path):
    write(tmp_path / "p" / "a.jsonl", [line(T0, out=1), line(T0, out=9), line(T0, mid="m2", rid="r2")])
    es = cc.scan(tmp_path, SINCE, ident)
    assert len(es) == 2
    assert sorted(e.output for e in es) == [5, 9]


def test_malformed_and_missing_usage(tmp_path):
    write(
        tmp_path / "a.jsonl",
        ['{bad json "usage"', '{"type":"user"}', '{"type":"assistant","message":{"usage":5}}', line(T0)],
    )
    assert len(cc.scan(tmp_path, SINCE, ident)) == 1


def test_classifier(tmp_path):
    ws = tmp_path / "ws"
    ag = tmp_path / "agents" / "foo"
    f = cc.make_classifier(ws, {"foo": ag})
    assert f(str(ws / "sub")) == "Jarvis"
    assert f(str(ag)) == "agent:foo"
    assert f(str(tmp_path / "other")) == "Claude Code (you)"
    write(tmp_path / "l" / "a.jsonl", [line(T0, cwd=str(ws))])
    assert cc.scan(tmp_path / "l", SINCE, f)[0].source == "Jarvis"


def test_since_and_mtime(tmp_path):
    old = tmp_path / "old.jsonl"
    write(old, [line(T0, mid="o")])
    m = (T0 - timedelta(days=3)).timestamp()
    os.utime(old, (m, m))
    write(tmp_path / "new.jsonl", [line(T0 - timedelta(days=2), mid="a"), line(T0, mid="b")])
    es = cc.scan(tmp_path, T0 - timedelta(hours=1), ident)
    assert [e.ts for e in es] == [T0]  # old file skipped by mtime, old line by ts
    assert len(cc.scan(tmp_path, SINCE, ident)) == 3


def test_nested_files(tmp_path):
    write(tmp_path / "p" / "sess" / "subagents" / "a.jsonl", [line(T0)])
    assert len(cc.scan(tmp_path, SINCE, ident)) == 1


def test_missing_dir(tmp_path):
    assert cc.scan(tmp_path / "nope", SINCE, ident) == []


def test_daily_across_midnight(tmp_path):
    tz = timezone(timedelta(hours=2))
    a = datetime(2026, 1, 10, 21, 30, tzinfo=UTC)  # 23:30 local
    b = datetime(2026, 1, 10, 22, 30, tzinfo=UTC)  # 00:30 next day local
    write(tmp_path / "a.jsonl", [line(a, mid="a"), line(b, mid="b")])
    d = cc.daily(cc.scan(tmp_path, SINCE, ident), tz)
    days = sorted(d)
    assert [x.day for x in days] == [10, 11]
    assert d[days[0]]["/x/proj"]["output"] == 5


def test_by_model(tmp_path):
    write(tmp_path / "a.jsonl", [line(T0, mid="a", model="m-a"), line(T0, mid="b", model="m-b")])
    assert set(cc.by_model(cc.scan(tmp_path, SINCE, ident))) == {"m-a", "m-b"}


def test_five_hour_blocks(tmp_path):
    t1 = datetime(2026, 1, 10, 10, 40, tzinfo=UTC)
    t2 = t1 + timedelta(hours=4)  # 14:40, same block (10:00-15:00)
    t3 = t1 + timedelta(hours=5)  # 15:40, new block
    write(tmp_path / "a.jsonl", [line(x, mid=str(i), rid=str(i)) for i, x in enumerate([t1, t2, t3])])
    es = cc.scan(tmp_path, SINCE, ident)
    blocks = cc.five_hour_blocks(es, t3 + timedelta(minutes=10))
    assert len(blocks) == 2
    assert blocks[0].start == datetime(2026, 1, 10, 10, 0, tzinfo=UTC)
    assert blocks[0].end == datetime(2026, 1, 10, 15, 0, tzinfo=UTC)
    assert blocks[0].entries == 2 and blocks[0].totals["output"] == 10
    assert [b.is_active for b in blocks] == [False, True]


async def test_cached_scanner(tmp_path):
    write(tmp_path / "a.jsonl", [line(T0)])
    s = cc.CachedScanner(tmp_path, ident, ttl_seconds=60)
    first = await s.get(SINCE)
    write(tmp_path / "b.jsonl", [line(T0, mid="z")])
    assert await s.get(SINCE) is first
    s.ttl = 0
    assert len(await s.get(SINCE)) == 2
