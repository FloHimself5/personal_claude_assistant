"""Portfolio tracker: maths, store, symbol lookup, commands, briefing lines, MCP helper. No network."""

from datetime import datetime

import pytest

from personal_claude_assistant.config import RoutinesConfig, StockConfig
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.portfolio.calc import apply_buy, apply_sell, parse_number
from personal_claude_assistant.portfolio.format import briefing_lines, compact, table
from personal_claude_assistant.portfolio.quotes import Quote, QuoteService, looks_like_id
from personal_claude_assistant.portfolio.service import PortfolioService
from personal_claude_assistant.portfolio.store import PortfolioStore
from personal_claude_assistant.routines import collectors
from personal_claude_assistant.routines.compose import render_template
from personal_claude_assistant.tools.portfolio import portfolio_update

QUOTES = {
    "TEST.DE": Quote("TEST.DE", "Test ETF", 110.0, "EUR", 100.0, 105.0),
    "WATCH.AS": Quote("WATCH.AS", "Watch Fund", 50.0, "EUR", 52.0, 48.0),
}


def fake_quotes(calls: list | None = None, search=None) -> QuoteService:
    async def fetch(symbol: str) -> Quote:
        if calls is not None:
            calls.append(symbol)
        if symbol not in QUOTES:
            raise ValueError("unknown")
        return QUOTES[symbol]

    async def no_search(q: str) -> list:
        return []

    return QuoteService(fetch=fetch, search=search or no_search)


def make_svc(tmp_path, watch=(), **kw) -> PortfolioService:
    return PortfolioService(PortfolioStore(tmp_path / "state.db"), fake_quotes(**kw), list(watch))


# --- maths & parsing ---------------------------------------------------------------------------


def test_avg_cost_and_realized_math():
    assert apply_buy(10, 80.0, 10, 100.0) == (20, 90.0)
    assert apply_buy(0, 0.0, 4, 25.5) == (4, 25.5)
    assert apply_sell(20, 90.0, 5, 110.0) == (15, 100.0)
    assert apply_sell(15, 90.0, 15, 70.0) == (0.0, -300.0)
    with pytest.raises(ValueError, match="only 2 held"):
        apply_sell(2, 10.0, 3, 12.0)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("67,20", 67.2),
        ("67.20", 67.2),
        ("1.234,56", 1234.56),
        ("1,234.56", 1234.56),
        ("1.234.567", 1234567.0),
        ("€ 12,5", 12.5),
        ("5", 5.0),
        (",5", 0.5),
    ],
)
def test_parse_number_accepts_decimal_commas(text, value):
    assert parse_number(text) == pytest.approx(value)


@pytest.mark.parametrize("text", ["", "abc", "1,2,3x", "None"])
def test_parse_number_rejects_garbage(text):
    with pytest.raises(ValueError):
        parse_number(text)


def test_looks_like_id():
    assert looks_like_id("A0TEST") and looks_like_id("XX0000000001") and looks_like_id("123456")
    assert not looks_like_id("SAP") and not looks_like_id("TEST.DE") and not looks_like_id("ABCDEF")


# --- store -------------------------------------------------------------------------------------


def test_store_buy_sell_close_keeps_history(tmp_path):
    s = PortfolioStore(tmp_path / "state.db")
    s.set("TEST.DE", 10, 80.0, name="Test ETF", wkn="A0TEST", currency="EUR")
    p = s.buy("TEST.DE", 10, 100.0)
    assert (p.quantity, p.avg_cost, p.name, p.wkn) == (20, 90.0, "Test ETF", "A0TEST")
    p, realized = s.sell("TEST.DE", 5, 110.0)
    assert (p.quantity, p.avg_cost, realized) == (15, 90.0, 100.0)
    p, realized = s.sell("TEST.DE", 15, 70.0)
    assert p.quantity == 0 and realized == -300.0
    assert s.list() == [] and [x.symbol for x in s.list(include_closed=True)] == ["TEST.DE"]
    assert s.realized() == {"EUR": -200.0}
    assert [t.kind for t in s.transactions()] == ["sell", "sell", "buy", "set"]
    assert s.find("a0test").symbol == "TEST.DE"
    with pytest.raises(ValueError, match="No open position"):
        s.sell("TEST.DE", 1, 1.0)
    with pytest.raises(ValueError):
        s.buy("TEST.DE", 0, 1.0)
    assert s.remove("TEST.DE") and not s.remove("TEST.DE")
    assert len(s.transactions()) == 4  # log survives removal


# --- quotes ------------------------------------------------------------------------------------


async def test_quote_cache_expires():
    calls: list = []
    now = [0.0]
    svc = fake_quotes(calls)
    svc._clock = lambda: now[0]
    await svc.get("TEST.DE")
    await svc.get("TEST.DE")
    now[0] = 61
    await svc.get("TEST.DE")
    assert calls == ["TEST.DE", "TEST.DE"]
    assert await svc.get("NOPE") is None


async def test_resolve_isin_prefers_german_and_rejects_foreign_wkn_hits():
    async def search(q: str) -> list:
        return {
            "XX0000000001": [{"symbol": "TST.L", "exchange": "LSE", "longname": "Test World ETF"}],
            "Test World ETF": [
                {"symbol": "TSTA.DE", "exchange": "GER", "longname": "Test World ETF Acc"},
                {"symbol": "TSTW.F", "exchange": "FRA", "longname": "Test World ETF"},
                {"symbol": "TSTW.DE", "exchange": "GER", "longname": "test world etf"},
            ],
            "XX0000000002": [
                {"symbol": "OTH.F", "exchange": "FRA"},
                {"symbol": "OTH.DE", "exchange": "GER"},
            ],
            "A0TEST": [{"symbol": "A0TEST.TWO", "exchange": "TWO"}],
        }.get(q, [])

    q = fake_quotes(search=search)
    assert await q.resolve("XX0000000001") == "TSTW.DE"
    assert await q.resolve("xx0000000002") == "OTH.DE"
    assert await q.resolve("A0TEST") is None


# --- service / commands ------------------------------------------------------------------------


async def test_service_actions(tmp_path):
    svc = make_svc(tmp_path)
    assert await svc.apply("set", "test.de", "10", "80") == "Set Test ETF: 10 @ 80.00 EUR."
    msg = await svc.apply("buy", "TEST.DE", "10", "100,00")
    assert msg == "Bought 10 Test ETF @ 100.00. Now 20 @ Ø 90.00 EUR."
    msg = await svc.apply("sell", "TEST.DE", 5, 110)
    assert msg == "Sold 5 Test ETF @ 110.00: realized +€100.00. 15 left."
    assert "Position closed" in await svc.apply("sell", "TEST.DE", "15", "70")
    assert "Unknown symbol NOPE" in await svc.apply("buy", "nope", "1", "1")
    assert "Send the Yahoo ticker" in await svc.apply("buy", "A0TEST", "1", "1")
    assert "Error" in await svc.apply("buy", "TEST.DE", "x", "1")
    assert "Error: action" in await svc.apply("hold", "TEST.DE")
    assert await svc.apply("remove", "TEST.DE") == "Removed Test ETF."


class Chan:
    name = "fake"

    def __init__(self):
        self.sent = []

    async def send(self, msg):
        self.sent.append(msg.text)


def _msg(text: str) -> IncomingMessage:
    return IncomingMessage(channel="fake", chat_id="c", user_id="1", text=text, message_id="m")


async def test_portfolio_command(tmp_path):
    svc = make_svc(tmp_path, watch=[StockConfig(symbol="WATCH.AS")])
    ch = Chan()
    router = Router(object(), {"fake": ch}, {"fake": {"1"}}, portfolio=svc)  # type: ignore[arg-type]
    await router.handle(_msg("/portfolio"))
    assert "No holdings" in ch.sent[-1] and "Watch Fund" in ch.sent[-1]
    await router.handle(_msg("/portfolio set TEST.DE 10 80,00"))
    assert ch.sent[-1] == "Set Test ETF: 10 @ 80.00 EUR."
    await router.handle(_msg("/portfolio"))
    out = ch.sent[-1]
    assert "Name" in out and "Einstand" in out and "P/L €" in out and "Day" in out
    assert "Test ETF" in out and "1,100.00" in out and "+300.00" in out and "+37.5%" in out
    assert "Total: €1,100.00 · P/L +€300.00 (+37.50 %) · day +€100.00 (+10.00 %)" in out
    assert "Watchlist: ▼ Watch Fund: 50.00 EUR (−3.85 % vs. prev. close)" in out
    await router.handle(_msg("/portfolio sell TEST.DE 2"))
    assert ch.sent[-1].startswith("Usage: /portfolio")
    await router.handle(_msg("/portfolio remove test.de"))
    assert ch.sent[-1] == "Removed Test ETF."


async def test_mcp_update_and_compact(tmp_path):
    svc = make_svc(tmp_path)
    args = {"action": "buy", "symbol": "TEST.DE", "quantity": 5, "price": 67.2}
    assert "Now 5 @ Ø 67.20 EUR" in await portfolio_update(svc, args)
    text = compact(await svc.snapshot())
    assert text.startswith("TEST.DE Test ETF: 5@67.20 px=110.00 EUR pl=+214.00") and "Total:" in text


# --- briefing ----------------------------------------------------------------------------------


async def test_briefing_lines_holdings_total_and_watch(tmp_path):
    svc = make_svc(tmp_path, watch=[StockConfig(symbol="TEST.DE"), StockConfig(symbol="WATCH.AS")])
    svc.store.set("TEST.DE", 10, 80.0, name="Test ETF", currency="EUR")
    daily = briefing_lines(await svc.snapshot())
    assert daily == [
        "▲ Test ETF: 110.00 EUR (+10.00 %) · P/L +€300.00 (+37.50 %)",
        "Total: €1,100.00 · P/L +€300.00 (+37.50 %) · day +€100.00 (+10.00 %)",
        "▼ Watch Fund: 50.00 EUR (−3.85 % vs. prev. close)",  # TEST.DE is held, so not repeated
    ]
    weekly = briefing_lines(await svc.snapshot(), weekly=True)
    assert weekly[0] == "▲ Test ETF: 110.00 EUR (day +10.00 %, week +4.76 %) · P/L +€300.00 (+37.50 %)"
    assert weekly[1].endswith("· week +€50.00 (+4.76 %)")


async def test_stocks_collector_uses_portfolio(tmp_path):
    from test_routines import make_ctx

    svc = make_svc(tmp_path)
    ctx = make_ctx(tmp_path, RoutinesConfig(), portfolio=svc)
    assert await collectors.stocks(ctx, "briefing") is None  # nothing held, nothing watched
    svc.store.set("TEST.DE", 10, 80.0, currency="EUR")
    facts = await collectors.stocks(ctx, "briefing")  # rounded, no prices/quantities
    assert facts == {
        "positions": [{"name": "Test ETF", "day_pct": 10.0, "held": True, "pl_pct": 37.5}],
        "total": {"day_pct": 10.0, "pl_pct": 37.5},
    }
    text = render_template("briefing", {"stocks": facts}, datetime(2026, 3, 10, 8))
    assert "**Markets**\nYour Test ETF jumped about 10 % today and you're about 38 % in the green" in text
    weekly = await collectors.stocks(ctx, "weekly")
    text = render_template("weekly", {"stocks": weekly}, datetime(2026, 3, 10, 8))
    assert "• ▲ Test ETF: 110.00 EUR (day +10.00 %" in text and "• Total:" in text


def test_table_empty():
    from personal_claude_assistant.portfolio.calc import Snapshot

    assert "No holdings" in table(Snapshot())
