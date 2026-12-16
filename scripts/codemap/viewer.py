"""Interactive code map: `python viewer.py graph.json --out map.html` -> ONE self-contained HTML file.

No CDN and no external requests: vanilla JS + canvas, the graph is embedded as JSON
(template: viewer_template.html next to this file).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

TEMPLATE_PATH = Path(__file__).resolve().parent / "viewer_template.html"


def render(graph: dict) -> str:
    slim = {
        "nodes": [
            [
                n["id"],
                n["kind"],
                n["path"],
                n["loc"],
                n["cluster"],
                n["tags"],
                n["meta"].get("fan_in", 0),
                n["meta"].get("fan_out", 0),
                n["meta"].get("calls"),
                n["meta"].get("last_seen", ""),
            ]
            for n in graph["nodes"]
        ],
        "edges": [[e["src"], e["dst"], e["kind"], e["weight"]] for e in graph["edges"]],
        "summary": graph.get("summary", {}),
    }
    blob = json.dumps(slim, separators=(",", ":")).replace("</", "<\\/").replace("<!--", "<\\!--")
    return TEMPLATE_PATH.read_text(encoding="utf-8").replace("/*__GRAPH__*/", blob)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("graph", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    graph = json.loads(a.graph.read_text(encoding="utf-8"))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(render(graph), encoding="utf-8")
    print(f"wrote {a.out} ({a.out.stat().st_size // 1024} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
