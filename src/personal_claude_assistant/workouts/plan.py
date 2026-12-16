"""Template documents (workout types), version 2: validation and the lazy v1 -> v2 upgrade (pure).

A template's ``items`` is a list of exercise entries; v1 entries only had ``exercise_id`` and ``sets``
(``weight_kg``, ``reps``, ``seconds``, ``metres``). v2 adds keys only, so old readers keep working::

    {"exercise_id": 1, "note": "", "rest_s": null, "superset": null,
     "rule": {"kind": "none"|"linear"|"double", "step_kg", "rep_min", "rep_max", "deload_after",
              "deload_pct", "fails"},
     "sets": [{"type": "working", "reps": 8, "weight_kg": 60.0, "seconds": null, "metres": null}]}

``sets`` is always one row per planned set (non-uniform plans simply differ per row); the writer also takes
the shorthand ``{"count": 3, "reps": 8, "weight_kg": 60}`` for uniform ones."""

from __future__ import annotations

from typing import Any

from .progression import DEFAULT_DELOAD_AFTER, DEFAULT_DELOAD_PCT, DEFAULT_STEP_KG, KINDS

MAX_ITEMS = 40
MAX_SETS = 20
SET_TYPES = ("working", "warmup", "drop", "failure")
"""Only ``working`` takes part in progression; the other types are stored and otherwise ignored."""


def _num(v: Any, name: str, lo: float, hi: float, integer: bool = False) -> Any:
    if v is None or v == "":
        return None
    if isinstance(v, bool | list | dict):
        raise ValueError(f"{name} must be a number")
    try:
        x = int(v) if integer else float(v)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{name} must be a number") from e
    if integer and float(v) != x:
        raise ValueError(f"{name} must be a whole number")
    if not lo <= x <= hi:
        raise ValueError(f"{name} out of range")
    return x


def default_rule() -> dict[str, Any]:
    return {"kind": "none"}


def upgrade_item(item: dict[str, Any]) -> dict[str, Any]:
    """A stored item (v1 or v2) -> v2 shape, defaults filled in; unknown keys are kept."""
    out = dict(item)
    out["sets"] = [{"type": "working", **s} if "type" not in s else dict(s) for s in item.get("sets") or []]
    out.setdefault("note", "")
    out.setdefault("rest_s", None)
    out.setdefault("superset", None)
    rule = item.get("rule")
    out["rule"] = rule if isinstance(rule, dict) and rule.get("kind") in KINDS else default_rule()
    return out


def upgrade_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [upgrade_item(i) for i in items if isinstance(i, dict) and "exercise_id" in i]


def normalize_rule(d: Any) -> dict[str, Any]:
    if d in (None, "", {}):
        return default_rule()
    if not isinstance(d, dict):
        raise ValueError("rule must be an object")
    kind = str(d.get("kind") or "none")
    if kind not in KINDS:
        raise ValueError(f"rule.kind must be one of {', '.join(KINDS)}")
    if kind == "none":
        return default_rule()
    rule: dict[str, Any] = {
        "kind": kind,
        "step_kg": _num(d.get("step_kg"), "rule.step_kg", 0.01, 100) or DEFAULT_STEP_KG,
        "fails": _num(d.get("fails"), "rule.fails", 0, 100, True) or 0,
    }
    if kind == "linear":
        rule["deload_after"] = (
            _num(d.get("deload_after"), "rule.deload_after", 1, 20, True) or DEFAULT_DELOAD_AFTER
        )
        rule["deload_pct"] = _num(d.get("deload_pct"), "rule.deload_pct", 1, 50) or DEFAULT_DELOAD_PCT
    else:
        lo = _num(d.get("rep_min"), "rule.rep_min", 1, 100, True)
        hi = _num(d.get("rep_max"), "rule.rep_max", 1, 100, True)
        if lo is None or hi is None or lo > hi:
            raise ValueError("a double rule needs rep_min <= rep_max")
        rule["rep_min"], rule["rep_max"] = lo, hi
    return rule


def normalize_set(d: Any) -> dict[str, Any]:
    if not isinstance(d, dict):
        raise ValueError("a planned set must be an object")
    t = str(d.get("type") or "working")
    if t not in SET_TYPES:
        raise ValueError(f"set type must be one of {', '.join(SET_TYPES)}")
    return {
        "type": t,
        "reps": _num(d.get("reps"), "reps", 0, 1000, True),
        "weight_kg": _num(d.get("weight_kg"), "weight_kg", 0, 1000),
        "seconds": _num(d.get("seconds"), "seconds", 0, 86400, True),
        "metres": _num(d.get("metres"), "metres", 0, 1_000_000),
    }


def normalize_sets(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_SETS:
        raise ValueError(f"sets must be a list of at most {MAX_SETS}")
    out: list[dict[str, Any]] = []
    for r in raw:
        n = _num(r.get("count"), "count", 1, MAX_SETS, True) if isinstance(r, dict) else None
        one = normalize_set(r)
        out.extend([dict(one) for _ in range(n or 1)])
    if len(out) > MAX_SETS:
        raise ValueError(f"at most {MAX_SETS} sets per exercise")
    return out


def normalize_item(d: Any, known: set[int] | None = None) -> dict[str, Any]:
    """Validate one exercise entry from a client body (ValueError -> HTTP 400)."""
    if not isinstance(d, dict):
        raise ValueError("an item must be an object")
    eid = _num(d.get("exercise_id"), "exercise_id", 1, 2**62, True)
    if eid is None:
        raise ValueError("exercise_id required")
    if known is not None and eid not in known:
        raise ValueError(f"unknown exercise {eid}")
    ss = d.get("superset")
    if ss in (None, ""):
        ss = None
    elif isinstance(ss, bool | list | dict) or len(str(ss)) > 16:
        raise ValueError("superset must be a short id")
    else:
        ss = str(ss)
    return {
        "exercise_id": eid,
        "note": " ".join(str(d.get("note") or "").split())[:200],
        "rest_s": _num(d.get("rest_s"), "rest_s", 0, 3600, True),
        "superset": ss,
        "rule": normalize_rule(d.get("rule")),
        "sets": normalize_sets(d.get("sets")),
    }


def normalize_items(raw: Any, known: set[int] | None = None) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > MAX_ITEMS:
        raise ValueError(f"items must be a list of at most {MAX_ITEMS}")
    return [normalize_item(i, known) for i in raw]
