"""Code survey generator: `uv run python scripts/codemap/build.py --out <dir>` (see SCHEMA.md in the output).

Writes graph.json, nodes.csv, edges.csv and SCHEMA.md. Stdlib only (yaml if installed).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scanners as sc  # noqa: E402

SCHEMA = """# Code map schema

graph.json = {nodes: [...], edges: [...], summary: {...}}

node: id, kind, path, loc, cluster, tags[], meta{}
- kinds: py_module feature llm_tool route script kt_file kt_package web_client agent skill mcp_server
  config_key test
- llm_tool: orphan = registered by no feature (tools are model-invoked); meta.feature = owning feature
- route: orphan = no client calls it; meta.callers = client types (kotlin kiosk admin dashboard script / none)
- meta.fan_in / meta.fan_out: distinct neighbours (inbound without test edges / outbound)
- tags: orphan (no inbound edge, not an entry point), untested (py_module no test imports),
  entry_point, private (only from --private-dir), test
- meta.calls: runtime call count from --usage (llm_tool; 0 = never seen), meta.last_seen

edge: src, dst, kind, weight
- kinds: imports references registers calls_script calls_route tests uses_tool configures
  (references = Kotlin file uses a top-level symbol declared in another file)

--usage file (see usage.py): {"tool_name": count, "_last_seen": {...}}; a name matches llm_tool `tool:<name>`
(an `mcp__server__name` key matches by its last part). `_window` = {first, last, days} is shown in the viewer.
"""

ORPHAN_KINDS = {"py_module", "kt_file", "script", "llm_tool", "route"}
CALLER_KIND = {"kt_file": "kotlin", "script": "script"}


def build(root: Path, private_dir: Path | None = None, usage: dict | None = None) -> dict:
    nodes, edges, facts = sc.scan_python(root)
    for part in (
        sc.scan_features(root, facts, nodes),
        sc.scan_scripts(root, facts, private_dir),
    ):
        nodes += part[0]
        edges += part[1]
    routes = {x["id"]: x["meta"] for x in nodes if x["kind"] == "route"}
    parts = [sc.scan_kotlin(root, routes), sc.scan_web_clients(root, facts, routes)]
    parts.append(([], sc.scan_script_routes(root, routes, [x for x in nodes if x["kind"] == "script"])))
    tool_ids = {x["id"] for x in nodes if x["kind"] == "llm_tool"}
    mcp_ids = {x["id"] for x in nodes if x["kind"] == "mcp_server"}
    parts.append(sc.scan_agents(root, tool_ids, mcp_ids))
    parts.append(sc.scan_config(root, facts))
    parts.append(sc.scan_tests(root, facts))
    for n, e in parts:
        nodes += n
        edges += e
    return finish(nodes, edges, root, usage or {})


def finish(nodes: list[dict], edges: list[tuple], root: Path, usage: dict) -> dict:
    merged: dict[str, dict] = {}
    for x in nodes:
        if x["id"] in merged:
            merged[x["id"]]["tags"] = sorted(set(merged[x["id"]]["tags"]) | set(x["tags"]))
        else:
            merged[x["id"]] = x
    agg: dict[tuple, int] = {}
    for s, d, k, w in edges:
        if s in merged and d in merged and s != d:
            agg[(s, d, k)] = agg.get((s, d, k), 0) + w
    elist = [{"src": s, "dst": d, "kind": k, "weight": w} for (s, d, k), w in sorted(agg.items())]
    fan_in: dict[str, set] = {}
    reg_in: dict[str, set] = {}  # llm_tool: registered by a feature
    callers: dict[str, set] = {}  # route: client types that call it
    fan_out: dict[str, set] = {}
    tested: set[str] = set()
    for ed in elist:
        fan_out.setdefault(ed["src"], set()).add(ed["dst"])
        if ed["kind"] == "tests":
            tested.add(ed["dst"])
        else:
            fan_in.setdefault(ed["dst"], set()).add(ed["src"])
        if ed["kind"] == "registers":
            reg_in.setdefault(ed["dst"], set()).add(ed["src"])
        if ed["kind"] == "calls_route":
            src = merged[ed["src"]]
            who = src["meta"].get("client") or CALLER_KIND.get(src["kind"], src["kind"])
            callers.setdefault(ed["dst"], set()).add(who)
    entry_mods = {f"py:{m}" for m in sc.project_scripts(root).values()}
    for x in merged.values():
        i = x["id"]
        tags = set(x["tags"])
        x["meta"]["fan_in"] = len(fan_in.get(i, ()))
        x["meta"]["fan_out"] = len(fan_out.get(i, ()))
        is_pkg_init = x["path"].endswith("__init__.py")
        last = i.rsplit(".", 1)[-1]
        if (
            x["kind"] == "script"
            or i in entry_mods
            or is_pkg_init
            or (x["kind"] == "py_module" and last in {"main", "__main__"})
        ):
            tags.add("entry_point")
        if x["kind"] == "route":
            x["meta"]["callers"] = sorted(callers.get(i, ())) or ["none"]
        used = {"llm_tool": reg_in, "route": callers}.get(x["kind"], fan_in)
        if x["kind"] in ORPHAN_KINDS and not tags & {"entry_point", "test"} and not used.get(i):
            tags.add("orphan")
        if x["kind"] == "py_module" and i not in tested and not is_pkg_init:
            tags.add("untested")
        if x["kind"] == "llm_tool":
            name = i.split(":", 1)[1]
            seen = usage.get("_last_seen", {})
            for k, v in usage.items():
                if k.startswith("_"):
                    continue
                if k == name or k.rsplit("__", 1)[-1] == name:
                    x["meta"]["calls"] = x["meta"].get("calls", 0) + int(v)
                    x["meta"]["last_seen"] = max(x["meta"].get("last_seen", ""), seen.get(k, ""))
            if usage and "calls" not in x["meta"]:
                x["meta"]["calls"] = 0
        x["tags"] = sorted(tags)
    nl = sorted(merged.values(), key=lambda n: (n["kind"], n["id"]))
    counts: dict[str, int] = {}
    for x in nl:
        counts[x["kind"]] = counts.get(x["kind"], 0) + 1
    ecounts: dict[str, int] = {}
    for ed in elist:
        ecounts[ed["kind"]] = ecounts.get(ed["kind"], 0) + 1
    top = sorted(nl, key=lambda n: -n["meta"]["fan_in"])[:10]
    orphans: dict[str, int] = {}
    for x in nl:
        if "orphan" in x["tags"]:
            orphans[x["kind"]] = orphans.get(x["kind"], 0) + 1
    summary = {
        "nodes": counts,
        "edges": ecounts,
        "orphans": orphans,
        "top_fan_in": [[t["id"], t["meta"]["fan_in"]] for t in top],
    }
    if "_window" in usage:
        summary["usage_window"] = usage["_window"]
    return {"nodes": nl, "edges": elist, "summary": summary}


def write(graph: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "graph.json").write_text(json.dumps(graph, indent=1), encoding="utf-8")
    (out / "SCHEMA.md").write_text(SCHEMA, encoding="utf-8")
    with (out / "nodes.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "kind", "path", "loc", "cluster", "tags", "fan_in", "fan_out"])
        for n in graph["nodes"]:
            m = n["meta"]
            w.writerow(
                [
                    n["id"],
                    n["kind"],
                    n["path"],
                    n["loc"],
                    n["cluster"],
                    " ".join(n["tags"]),
                    m["fan_in"],
                    m["fan_out"],
                ]
            )
    with (out / "edges.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["src", "dst", "kind", "weight"])
        for e in graph["edges"]:
            w.writerow([e["src"], e["dst"], e["kind"], e["weight"]])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    ap.add_argument("--private-dir", type=Path, default=None, help="also scan *.sh/*.py here (tag private)")
    ap.add_argument("--usage", type=Path, default=None, help='JSON {"tool_name": count}')
    a = ap.parse_args(argv)
    usage = json.loads(a.usage.read_text(encoding="utf-8")) if a.usage else {}
    graph = build(a.root, a.private_dir, usage)
    write(graph, a.out)
    print(json.dumps(graph["summary"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
