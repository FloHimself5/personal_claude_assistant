# ruff: noqa: E501
"""Settle-up: turn member balances into the fewest transfers.

Balance > 0: the member is owed money; < 0: owes. Every transfer settles at least one member, so n people
with open balances need at most n-1 transfers. The minimum is n minus the largest number of disjoint
zero-sum groups (each group of k members needs k-1 transfers): found exactly by a bitmask search for up to
``EXACT_MAX`` open members, greedy (largest debtor pays largest creditor) beyond that."""

from __future__ import annotations

from dataclasses import dataclass

EXACT_MAX = 10


@dataclass(frozen=True)
class Transfer:
    payer: str  # owes money, pays
    receiver: str
    cents: int


def _greedy(bal: dict[str, int]) -> list[Transfer]:
    debt = sorted(((m, -c) for m, c in bal.items() if c < 0), key=lambda x: (-x[1], x[0]))
    cred = sorted(((m, c) for m, c in bal.items() if c > 0), key=lambda x: (-x[1], x[0]))
    d, c = [list(x) for x in debt], [list(x) for x in cred]
    out: list[Transfer] = []
    while d and c:
        d.sort(key=lambda x: (-x[1], x[0]))
        c.sort(key=lambda x: (-x[1], x[0]))
        pay = min(d[0][1], c[0][1])
        out.append(Transfer(d[0][0], c[0][0], pay))
        d[0][1] -= pay
        c[0][1] -= pay
        d = [x for x in d if x[1] > 0]
        c = [x for x in c if x[1] > 0]
    return out


def _groups(names: list[str], vals: list[int]) -> list[list[int]]:
    """Indices partitioned into the maximum number of zero-sum groups."""
    n = len(vals)
    full = (1 << n) - 1
    total = [0] * (full + 1)
    for mask in range(1, full + 1):
        low = (mask & -mask).bit_length() - 1
        total[mask] = total[mask & (mask - 1)] + vals[low]
    dp = [0] * (full + 1)
    for mask in range(1, full + 1):
        best = 0
        for i in range(n):
            if mask >> i & 1:
                best = max(best, dp[mask ^ (1 << i)])
        dp[mask] = best + (1 if total[mask] == 0 else 0)
    order: list[int] = []
    mask = full
    while mask:
        for i in range(n):
            if mask >> i & 1 and dp[mask] == dp[mask ^ (1 << i)] + (1 if total[mask] == 0 else 0):
                order.append(i)
                mask ^= 1 << i
                break
    order.reverse()
    groups: list[list[int]] = [[]]
    run = 0
    for i in order:
        groups[-1].append(i)
        run += vals[i]
        if run == 0:
            groups.append([])
    return [g for g in groups if g]


def minimal_transfers(balances: dict[str, int]) -> list[Transfer]:
    """Fewest transfers that bring every balance to zero (``sum(balances) == 0`` expected)."""
    bal = {m: c for m, c in balances.items() if c}
    if len(bal) <= 1:
        return []
    if len(bal) > EXACT_MAX:
        return _greedy(bal)
    names = sorted(bal)
    out: list[Transfer] = []
    for g in _groups(names, [bal[m] for m in names]):
        out += _greedy({names[i]: bal[names[i]] for i in g})
    return out
