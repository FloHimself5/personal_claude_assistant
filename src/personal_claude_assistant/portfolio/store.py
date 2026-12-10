"""SQLite portfolio store in state.db: open/closed positions and a transaction log.

avg_cost is the Einstandskurs per unit in the quote currency. A buy updates it to the weighted
average; a sell keeps it and records realized P/L; quantity 0 = closed position (kept)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from personal_claude_assistant.util.db import connect as locked_connect

from .calc import apply_buy, apply_sell

KINDS = ("buy", "sell", "set")


@dataclass
class Position:
    symbol: str
    name: str | None
    wkn: str | None
    quantity: float
    avg_cost: float
    currency: str
    updated_at: str


@dataclass
class Transaction:
    id: int
    symbol: str
    kind: str
    quantity: float
    price: float
    realized: float
    currency: str
    ts: str


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _positive(value: float, what: str) -> float:
    if not value > 0:
        raise ValueError(f"{what} must be greater than 0.")
    return float(value)


_POS = "symbol, name, wkn, quantity, avg_cost, currency, updated_at"
_TX = "id, symbol, kind, quantity, price, realized, currency, ts"


class PortfolioStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS portfolio_positions (
                symbol TEXT PRIMARY KEY,
                name TEXT,
                wkn TEXT,
                quantity REAL NOT NULL DEFAULT 0,
                avg_cost REAL NOT NULL DEFAULT 0,
                currency TEXT NOT NULL DEFAULT '',
                updated_at TEXT
            )"""
        )
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS portfolio_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('buy','sell','set')),
                quantity REAL NOT NULL,
                price REAL NOT NULL,
                realized REAL NOT NULL DEFAULT 0,
                currency TEXT NOT NULL DEFAULT '',
                ts TEXT NOT NULL
            )"""
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def get(self, symbol: str) -> Position | None:
        row = self._db.execute(f"SELECT {_POS} FROM portfolio_positions WHERE symbol=?", (symbol,)).fetchone()
        return Position(*row) if row else None

    def find(self, ident: str) -> Position | None:
        """By symbol or WKN/ISIN, case-insensitive."""
        row = self._db.execute(
            f"SELECT {_POS} FROM portfolio_positions WHERE upper(symbol)=? OR upper(wkn)=?",
            (ident.upper(), ident.upper()),
        ).fetchone()
        return Position(*row) if row else None

    def list(self, include_closed: bool = False) -> list[Position]:
        sql = f"SELECT {_POS} FROM portfolio_positions"
        if not include_closed:
            sql += " WHERE quantity > 0"
        return [Position(*r) for r in self._db.execute(sql + " ORDER BY coalesce(name, symbol)")]

    def transactions(self, symbol: str | None = None, limit: int = 50) -> list[Transaction]:
        sql, args = f"SELECT {_TX} FROM portfolio_transactions", []
        if symbol:
            sql += " WHERE symbol=?"
            args.append(symbol)
        rows = self._db.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit))
        return [Transaction(*r) for r in rows]

    def realized(self) -> dict[str, float]:
        """Realized P/L per currency over all sells."""
        rows = self._db.execute(
            "SELECT currency, sum(realized) FROM portfolio_transactions WHERE kind='sell' GROUP BY currency"
        )
        return {c: float(v) for c, v in rows if v}

    def revision(self) -> tuple[int, int]:
        tx = self._db.execute("SELECT coalesce(max(id), 0) FROM portfolio_transactions").fetchone()[0]
        n = self._db.execute("SELECT count(*) FROM portfolio_positions").fetchone()[0]
        return int(tx), int(n)

    # --- writes ---------------------------------------------------------------------------------

    def _upsert(self, p: Position) -> None:
        self._db.execute(
            f"INSERT OR REPLACE INTO portfolio_positions ({_POS}) VALUES (?,?,?,?,?,?,?)",
            (p.symbol, p.name, p.wkn, p.quantity, p.avg_cost, p.currency, p.updated_at),
        )

    def _log(self, p: Position, kind: str, qty: float, price: float, realized: float = 0.0) -> None:
        self._db.execute(
            "INSERT INTO portfolio_transactions (symbol, kind, quantity, price, realized, currency, ts) "
            "VALUES (?,?,?,?,?,?,?)",
            (p.symbol, kind, qty, price, realized, p.currency, p.updated_at),
        )

    def _base(self, symbol: str, name: str | None, wkn: str | None, currency: str | None) -> Position:
        old = self.get(symbol)
        return Position(
            symbol=symbol,
            name=name or (old.name if old else None),
            wkn=wkn or (old.wkn if old else None),
            quantity=old.quantity if old else 0.0,
            avg_cost=old.avg_cost if old else 0.0,
            currency=currency or (old.currency if old else ""),
            updated_at=_now(),
        )

    def set(
        self,
        symbol: str,
        quantity: float,
        avg_cost: float,
        name: str | None = None,
        wkn: str | None = None,
        currency: str | None = None,
    ) -> Position:
        if quantity < 0 or avg_cost < 0:
            raise ValueError("Quantity and Einstand must not be negative.")
        p = self._base(symbol, name, wkn, currency)
        p.quantity, p.avg_cost = float(quantity), float(avg_cost)
        self._upsert(p)
        self._log(p, "set", p.quantity, p.avg_cost)
        self._db.commit()
        return p

    def buy(
        self,
        symbol: str,
        quantity: float,
        price: float,
        name: str | None = None,
        wkn: str | None = None,
        currency: str | None = None,
    ) -> Position:
        quantity, price = _positive(quantity, "Quantity"), _positive(price, "Price")
        p = self._base(symbol, name, wkn, currency)
        p.quantity, p.avg_cost = apply_buy(p.quantity, p.avg_cost, quantity, price)
        self._upsert(p)
        self._log(p, "buy", quantity, price)
        self._db.commit()
        return p

    def sell(self, symbol: str, quantity: float, price: float) -> tuple[Position, float]:
        """Returns the updated position and the realized P/L of this sale."""
        quantity, price = _positive(quantity, "Quantity"), _positive(price, "Price")
        p = self.get(symbol)
        if p is None or p.quantity <= 0:
            raise ValueError(f"No open position in {symbol}.")
        p.quantity, realized = apply_sell(p.quantity, p.avg_cost, quantity, price)
        p.updated_at = _now()
        self._upsert(p)
        self._log(p, "sell", quantity, price, realized)
        self._db.commit()
        return p, realized

    def remove(self, symbol: str) -> bool:
        """Deletes the position (the transaction log is kept)."""
        cur = self._db.execute("DELETE FROM portfolio_positions WHERE symbol=?", (symbol,))
        self._db.commit()
        return cur.rowcount > 0
