"""Route handlers in modules that postpone annotations must only name module-level types.

With `from __future__ import annotations` FastAPI resolves a handler's parameter annotations against the
module's globals. A name that only exists inside the enclosing function (`Authed = Annotated[Any,
Depends(deps.auth)]`) or under `if TYPE_CHECKING:` stays unresolved: the parameter silently becomes a query
parameter and its `Depends(...)`, usually the token check, never runs. The boot test probes the routes of
the features its config switches on; this scan covers every module."""

from __future__ import annotations

import ast
import builtins
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "personal_claude_assistant"
HTTP = {"get", "post", "put", "patch", "delete", "websocket", "api_route"}


def _bound(node: ast.stmt) -> set[str]:
    """Names a module-level statement binds at run time."""
    if isinstance(node, ast.Import | ast.ImportFrom):
        return {(a.asname or a.name).split(".")[0] for a in node.names}
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return {node.name}
    if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}
    if isinstance(node, ast.If):
        if "TYPE_CHECKING" in ast.unparse(node.test):
            return set().union(*map(_bound, node.orelse))
        return set().union(*map(_bound, [*node.body, *node.orelse]))
    if isinstance(node, ast.Try):
        parts = [*node.body, *node.orelse, *node.finalbody, *(s for h in node.handlers for s in h.body)]
        return set().union(*map(_bound, parts))
    return set()


def _is_route(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in HTTP
        for d in fn.decorator_list
    )


def unresolved(source: str) -> list[str]:
    """`handler(param: annotation)` for every route parameter FastAPI could not resolve; [] when fine."""
    tree = ast.parse(source)
    postponed = any(
        isinstance(n, ast.ImportFrom)
        and n.module == "__future__"
        and any(a.name == "annotations" for a in n.names)
        for n in tree.body
    )
    if not postponed:
        return []  # annotations are evaluated where the handler is defined: local names work
    known = set(dir(builtins)).union(*map(_bound, tree.body))
    out = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef) or not _is_route(fn):
            continue
        for arg in [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]:
            if arg.annotation is None:
                continue
            names = {n.id for n in ast.walk(arg.annotation) if isinstance(n, ast.Name)}
            if names - known:
                out.append(f"{fn.name}({arg.arg}: {ast.unparse(arg.annotation)})")
    return out


def test_route_parameters_resolve_in_every_module():
    bad = {
        str(p.relative_to(SRC)): found
        for p in sorted(SRC.rglob("*.py"))
        if (found := unresolved(p.read_text(encoding="utf-8")))
    }
    assert bad == {}


LOCAL_ALIAS = """
from __future__ import annotations
from typing import TYPE_CHECKING, Annotated, Any
if TYPE_CHECKING:
    from fastapi import APIRouter, Request

def api_routes(router: APIRouter, deps) -> None:
    from fastapi import Depends
    Authed = Annotated[Any, Depends(deps.auth)]

    @router.get("/x")
    async def x(device: Authed, lang: str = "") -> dict[str, Any]:
        return {}

    @router.post("/y")
    async def y(request: Request, n: int | None = None) -> dict:
        return {}
"""


def test_scan_finds_a_local_alias_and_a_type_checking_import():
    assert unresolved(LOCAL_ALIAS) == ["x(device: Authed)", "y(request: Request)"]
    # without postponed annotations the same code is fine: the alias is evaluated in place
    assert unresolved(LOCAL_ALIAS.replace("from __future__ import annotations\n", "")) == []
    module_level = LOCAL_ALIAS.replace("if TYPE_CHECKING:\n    from", "if True:\n    from").replace(
        "device: Authed", "device: Annotated[Any, 1]"
    )
    assert unresolved(module_level) == []
