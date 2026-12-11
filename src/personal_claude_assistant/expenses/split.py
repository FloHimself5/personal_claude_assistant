# ruff: noqa: E501
"""Split engine: divide an amount (integer cents) among members. Pure functions, no I/O.

A split spec is a JSON-able dict:

- ``{"mode": "equal", "members": [..]}``: ``members`` optional (default: all given members)
- ``{"mode": "shares", "shares": {member: weight}}``: proportional (weights may be fractions)
- ``{"mode": "percent", "percent": {member: p}}``: percent, must add up to 100
- ``{"mode": "amounts", "amounts": {member: cents}}``: exact, must add up to the total
- ``{"mode": "mixed", "fixed": {member: cents}, "rest": <spec>}``: fixed amounts first, the rest
  (``rest``, default equal among everyone) split by another spec

Rounding is largest remainder, ties broken by member order, so the result is deterministic and always sums
exactly to the total. Negative totals (income, refunds) are split on the absolute value and negated."""

from __future__ import annotations

from fractions import Fraction
from typing import Any

Spec = dict[str, Any]
EQUAL: Spec = {"mode": "equal"}


class SplitError(ValueError):
    pass


def _frac(v: Any) -> Fraction:
    try:
        return Fraction(str(v).replace(",", "."))
    except (ValueError, ZeroDivisionError) as e:
        raise SplitError(f"bad number {v!r}") from e


def largest_remainder(total: int, weights: dict[str, Fraction]) -> dict[str, int]:
    """Split ``total`` >= 0 proportionally to ``weights`` (insertion order breaks ties); sums exactly."""
    if not weights:
        raise SplitError("nobody to split between")
    if any(w < 0 for w in weights.values()):
        raise SplitError("negative weight")
    wsum = sum(weights.values())
    if wsum == 0:
        raise SplitError("weights add up to zero")
    ideal = {m: total * w / wsum for m, w in weights.items()}
    out = {m: int(v) for m, v in ideal.items()}  # floor (values are >= 0)
    left = total - sum(out.values())
    order = sorted(range(len(out)), key=lambda i: (-(ideal[list(out)[i]] - out[list(out)[i]]), i))
    names = list(out)
    for i in order[:left]:
        out[names[i]] += 1
    return out


def _known(names: list[str], members: list[str]) -> list[str]:
    bad = [n for n in names if n not in members]
    if bad:
        raise SplitError(f"not a member: {', '.join(bad)}")
    return names


def split(total: int, spec: Spec | None, members: list[str]) -> dict[str, int]:
    """Allocation member -> cents (zero shares omitted); ``sum(result.values()) == total`` always."""
    if not members:
        raise SplitError("no members")
    spec = spec or EQUAL
    if total < 0:
        return {m: -c for m, c in split(-total, spec, members).items()}
    out = _split(total, spec, list(members))
    out = {m: c for m, c in out.items() if c}
    if sum(out.values()) != total:  # defensive: never write an unbalanced entry
        raise SplitError("split does not add up")
    return out


def _split(total: int, spec: Spec, members: list[str]) -> dict[str, int]:
    mode = spec.get("mode", "equal")
    if mode == "equal":
        who = _known(list(spec.get("members") or members), members)
        return largest_remainder(total, {m: Fraction(1) for m in who})
    if mode == "shares":
        raw = spec.get("shares") or {}
        _known(list(raw), members)
        return largest_remainder(total, {m: _frac(w) for m, w in raw.items()})
    if mode == "percent":
        raw = spec.get("percent") or {}
        _known(list(raw), members)
        pct = {m: _frac(p) for m, p in raw.items()}
        if abs(sum(pct.values()) - 100) > Fraction(1, 100):
            raise SplitError("percentages must add up to 100")
        return largest_remainder(total, pct)
    if mode == "amounts":
        raw = spec.get("amounts") or {}
        _known(list(raw), members)
        amounts = {m: int(c) for m, c in raw.items()}
        if sum(amounts.values()) != total:
            raise SplitError(f"amounts add up to {sum(amounts.values())}, not {total}")
        return amounts
    if mode == "mixed":
        raw = spec.get("fixed") or {}
        _known(list(raw), members)
        fixed = {m: int(c) for m, c in raw.items()}
        rest = total - sum(fixed.values())
        if rest < 0:
            raise SplitError("the fixed amounts exceed the total")
        out = dict(fixed)
        if rest:
            for m, c in _split(rest, spec.get("rest") or EQUAL, members).items():
                out[m] = out.get(m, 0) + c
        return out
    raise SplitError(f"unknown split mode {mode!r}")


def ratio_spec(values: list[float | int], members: list[str]) -> Spec:
    """Shares spec from a ratio like [60, 40] (or [1, 2]) mapped onto ``members`` in order."""
    if len(values) != len(members):
        raise SplitError(f"{len(values)} parts for {len(members)} members")
    return {"mode": "shares", "shares": {m: v for m, v in zip(members, values, strict=True)}}
