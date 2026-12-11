# ruff: noqa: E501
"""Plan (dry run) and apply an imported Group through a store adapter."""

from __future__ import annotations

import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .neutral import Entry, Group, balances, fmt_cents, inconsistent_entries


class ExpenseSink(Protocol):
    """What the importer needs from the expenses store (adapter; bind to the real store)."""

    def existing_refs(self, group: str) -> set[str]: ...

    def add_entry(
        self, group: str, ref: str, entry: Entry, members: dict[str, str], attachments: list[str]
    ) -> None: ...


@dataclass
class Plan:
    group: str
    currency: str
    n_entries: int
    n_new: int
    members: dict[str, str]  # source key -> mapped member (or "?")
    currencies: dict[str, int]
    attachments: int
    missing_attachments: int
    balances: dict[str, int]  # mapped member -> cents
    expected: dict[str, int] | None
    problems: list[str] = field(default_factory=list)  # differing entries / mismatches
    skipped: list[str] = field(default_factory=list)

    @property
    def unmapped(self) -> list[str]:
        return [k for k, v in self.members.items() if v == "?"]

    @property
    def balance_ok(self) -> bool | None:
        if self.expected is None:
            return None
        keys = set(self.balances) | set(self.expected)
        return all(self.balances.get(k, 0) == self.expected.get(k, 0) for k in keys)

    def render(self) -> str:
        cur = self.currency
        ok = self.balance_ok
        lines = [
            f'Import preview "{self.group}"',
            f"  Entries: {self.n_entries} ({self.n_new} new, {self.n_entries - self.n_new} already imported)",
            "  Members: " + ", ".join(f"{k} -> {v}" for k, v in self.members.items()),
            "  Currencies: " + ", ".join(f"{c} x{n}" for c, n in self.currencies.items()),
            f"  Receipts: {self.attachments} ({self.missing_attachments} files missing)",
            "  Recomputed balances: "
            + ", ".join(f"{k}: {fmt_cents(v, cur)}" for k, v in sorted(self.balances.items())),
        ]
        if ok is None:
            lines.append(
                '  Balance check: no reference given (pass --expect "alex=-23.40,sam=23.40" from the app)'
            )
        else:
            lines.append("  Balance check: " + ("matches to the cent" if ok else "MISMATCH"))
        if self.unmapped:
            lines.append(f"  Unmapped members (use --map): {', '.join(self.unmapped)}")
        lines += [f"  ! {p}" for p in self.problems]
        lines += [f"  skipped: {s}" for s in self.skipped]
        return "\n".join(lines)


def parse_map(text: str) -> dict[str, str]:
    out = {}
    for part in text.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


def build_plan(
    group: Group,
    name: str,
    mapping: dict[str, str],
    expect: dict[str, int] | None = None,
    existing: set[str] | None = None,
) -> Plan:
    """mapping: lowercase source display name (or key) -> our member id."""
    resolved = {
        k: mapping.get(disp.lower(), mapping.get(k.lower(), "?")) for k, disp in group.members.items()
    }
    bal_src = balances(group.entries)
    bal = {resolved.get(k, "?"): v for k, v in bal_src.items()}
    ref_expected = expect
    if ref_expected is None and group.app_balances is not None:
        ref_expected = {resolved.get(k, "?"): v for k, v in group.app_balances.items()}
    existing = existing or set()
    problems = inconsistent_entries(group.entries)
    plan = Plan(
        name, group.currency, len(group.entries),
        sum(1 for e in group.entries if group.import_ref(e) not in existing),
        resolved, dict(Counter(e.original_currency or e.currency for e in group.entries)),
        sum(len(e.attachments) for e in group.entries),
        sum(1 for e in group.entries for p in e.attachments if not p.exists()),
        bal, ref_expected, problems, group.skipped,
    )  # fmt: skip
    if plan.balance_ok is False:
        keys = sorted(set(bal) | set(ref_expected or {}))
        for k in keys:
            got, want = bal.get(k, 0), (ref_expected or {}).get(k, 0)
            if got != want:
                plan.problems.append(
                    f"balance {k}: recomputed {fmt_cents(got, group.currency)} vs app {fmt_cents(want, group.currency)}"
                )
        if not problems:
            plan.problems.append(
                "no single entry is inconsistent; check sign assumptions (income/reimbursement) in tricount.py"
            )
    return plan


def apply_import(
    group: Group, name: str, mapping: dict[str, str], sink: ExpenseSink, library_dir: Path | None = None
) -> tuple[int, int]:
    """Write new entries (idempotent via import_ref). Returns (imported, skipped_existing)."""
    plan = build_plan(group, name, mapping)
    if plan.unmapped:
        raise ValueError(f"unmapped members: {', '.join(plan.unmapped)}")
    existing = sink.existing_refs(name)
    done = skipped = 0
    for e in group.entries:
        ref = group.import_ref(e)
        if ref in existing:
            skipped += 1
            continue
        stored = []
        for p in e.attachments:
            if library_dir is not None and p.exists():
                dest = library_dir / "Finances" / name / p.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dest)
                stored.append(str(dest))
        mapped = Entry(**{**e.__dict__, "payer": plan.members.get(e.payer, e.payer)})
        mapped.allocations = [
            type(a)(plan.members.get(a.member, a.member), a.cents, a.original_cents) for a in e.allocations
        ]
        sink.add_entry(name, ref, mapped, plan.members, stored)
        done += 1
    return done, skipped
