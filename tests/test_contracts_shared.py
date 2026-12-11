"""Contracts as a share point: merge of the members' contracts.db (+ documents), idempotent, dry run."""

import sqlite3
from datetime import datetime

from personal_claude_assistant.contracts.merge import Source, doc_path, merge
from personal_claude_assistant.contracts.store import Contract, ContractStore

T0 = datetime(2026, 1, 1, 9, 0, 0)
T1 = datetime(2026, 6, 1, 9, 0, 0)


def _add(db, name, provider, start, amount, doc="", at=T0):
    st = ContractStore(db)
    st.insert(Contract(0, name, provider, start=start, amount_cents=amount, doc=doc), at)
    st.close()


def _rows(db):
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT name, provider, amount_cents, doc FROM contracts ORDER BY name").fetchall()
    finally:
        con.close()


def _setup(tmp_path):
    a, b = tmp_path / "a" / "contracts.db", tmp_path / "b" / "contracts.db"
    (tmp_path / "a" / "lib").mkdir(parents=True)
    (tmp_path / "b" / "lib").mkdir(parents=True)
    (tmp_path / "a" / "lib" / "dsl.pdf").write_bytes(b"A-dsl")
    (tmp_path / "b" / "lib" / "dsl.pdf").write_bytes(b"B-other")  # same name, other content
    _add(a, "Internet", "Telco", "2025-01-01", 3000, doc="dsl.pdf")
    _add(a, "Gym", "FitCo", "2025-03-01", 2500, doc="dsl.pdf")
    _add(b, "Internet", "telco", "2025-01-01", 3500, doc="dsl.pdf", at=T1)  # overlap, newer edit
    _add(b, "Power", "Grid", "2025-02-01", 9000, doc="dsl.pdf")  # same file as the newer Internet
    return (
        a,
        b,
        [
            Source(a, lambda d: tmp_path / "a" / "lib" / d),
            Source(b, lambda d: tmp_path / "b" / "lib" / d),
        ],
    )


def test_merge_overlap_docs_backup_and_idempotent(tmp_path):
    a, _b, sources = _setup(tmp_path)
    target = tmp_path / "shared" / "contracts.db"
    rep = merge(sources, target, dry_run=False)
    assert (rep.added, rep.updated, len(rep.backups)) == (3, 0, 2)
    rows = _rows(target)
    assert [r[0] for r in rows] == ["Gym", "Internet", "Power"]
    assert next(r for r in rows if r[0] == "Internet")[2] == 3500  # the newer edit wins
    # two different files called dsl.pdf: distinct shared names, none lost
    names = {r[3] for r in rows if r[3]}
    assert len(names) == 2 and all(n.startswith("shared:") for n in names)
    assert all(doc_path(target, n) is not None for n in names)
    # originals untouched, backups next to them
    assert _rows(a)[1][3] == "dsl.pdf" and list(a.parent.glob("contracts.db.bak-*"))
    before = _rows(target)
    again = merge(sources, target, dry_run=False)
    assert (again.added, again.updated) == (0, 0) and _rows(target) == before
    assert len(list((target.parent / "docs").iterdir())) == 2


def test_dry_run_writes_nothing_and_counts_only(tmp_path):
    _a, _b, sources = _setup(tmp_path)
    target = tmp_path / "shared" / "contracts.db"
    rep = merge(sources, target, dry_run=True)
    assert (rep.rows, rep.added, rep.docs_copied) == (4, 3, 3)
    assert not target.exists() and not (tmp_path / "shared").exists()
    assert not list(tmp_path.rglob("*.bak-*"))
    assert "Telco" not in " ".join(rep.lines())
