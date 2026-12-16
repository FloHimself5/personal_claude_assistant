"""Code map generator (scripts/codemap) on a small fixture tree."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "codemap"))

# Import order differs between a dev machine (a local ./build dir exists) and CI: keep it unsorted.
# isort: off
import usage  # noqa: E402
import viewer  # noqa: E402
import build  # noqa: E402
# isort: on


def w(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def make_tree(root: Path) -> None:
    pk = "src/mypkg"
    w(root, "pyproject.toml", '[project.scripts]\nmyapp = "mypkg.main:run"\n')
    w(root, f"{pk}/__init__.py", "")
    w(root, f"{pk}/main.py", "from .core import util\ndef run(): ...\n")
    w(root, f"{pk}/core/__init__.py", "")
    w(root, f"{pk}/core/util.py", "X = 1\n")
    w(root, f"{pk}/core/features_registry.py", 'BUILTIN: list[str] = ["notes.feature:NotesFeature"]\n')
    w(root, f"{pk}/orphan.py", "Y = 2\n")
    w(root, f"{pk}/notes/__init__.py", "")
    w(
        root,
        f"{pk}/notes/feature.py",
        "from ..core import util\n"
        "class NotesFeature:\n"
        "    def turn_servers(self):\n"
        "        @tool('note_add', 'd', {})\n"
        "        async def a(args): ...\n"
        "        create_sdk_mcp_server(name='notes', tools=[a])\n"
        "    def api_routes(self, router, deps):\n"
        "        @router.get('/notes/{nid}')\n"
        "        async def g(nid): ...\n",
    )
    w(root, "tests/test_notes.py", "from mypkg.notes import feature\n")
    w(root, "scripts/a.py", "import subprocess\nsubprocess.run(['zsh', 'scripts/b.sh'])\n")
    w(root, "scripts/b.sh", "uv run myapp\n")
    w(root, "config.example.yaml", "notes: {}\nmcp_servers: {ext: {}}\n")
    w(root, ".claude/agents/helper.md", "---\nname: helper\ntools: Read, note_add\n---\nbody\n")
    w(
        root,
        "android/app/src/main/java/x/y/ui/Screen.kt",
        'package x.y.ui\nimport x.y.net.Api\nclass Screen { fun f() = Api.get("/notes/${id}") }\n',
    )
    w(root, "android/app/src/main/java/x/y/net/Api.kt", "package x.y.net\nobject Api\n")
    w(
        root,
        "android/app/src/main/java/x/y/MainActivity.kt",
        "package x.y\nclass MainActivity : AppCompatActivity()\n",
    )


def edge_kinds(g: dict) -> set[tuple[str, str, str]]:
    return {(e["src"], e["dst"], e["kind"]) for e in g["edges"]}


def test_graph_nodes_and_edges(tmp_path):
    make_tree(tmp_path)
    g = build.build(tmp_path)
    ids = {n["id"]: n for n in g["nodes"]}
    ek = edge_kinds(g)
    assert ids["tool:note_add"]["kind"] == "llm_tool"
    assert ids["route:GET /notes/{nid}"]["kind"] == "route"
    assert ids["feature:NotesFeature"]["kind"] == "feature"
    assert ids["mcp:notes"]["kind"] == "mcp_server" and "mcp:ext" in ids
    assert ids["cfg:notes"]["kind"] == "config_key"
    assert ("feature:NotesFeature", "tool:note_add", "registers") in ek
    assert ("feature:NotesFeature", "route:GET /notes/{nid}", "registers") in ek
    assert ("py:mypkg.main", "py:mypkg.core.util", "imports") in ek
    assert ("py:mypkg.core.features_registry", "py:mypkg.notes.feature", "imports") in ek
    assert ("test:tests/test_notes.py", "py:mypkg.notes.feature", "tests") in ek
    assert ("script:scripts/a.py", "script:scripts/b.sh", "calls_script") in ek
    assert ("script:scripts/b.sh", "py:mypkg.main", "calls_script") in ek
    assert ("agent:helper", "tool:note_add", "uses_tool") in ek
    assert ("kt:android/app/src/main/java/x/y/ui/Screen.kt", "route:GET /notes/{nid}", "calls_route") in ek
    assert any(k == "imports" and s.endswith("Screen.kt") and d.endswith("Api.kt") for s, d, k in ek)
    assert ("cfg:notes", "py:mypkg.notes.feature", "configures") in ek


def test_orphans_and_untested(tmp_path):
    make_tree(tmp_path)
    ids = {n["id"]: n for n in build.build(tmp_path)["nodes"]}
    assert "orphan" in ids["py:mypkg.orphan"]["tags"]
    assert "untested" in ids["py:mypkg.orphan"]["tags"]
    assert "orphan" not in ids["py:mypkg.main"]["tags"]  # entry point
    assert "untested" not in ids["py:mypkg.notes.feature"]["tags"]
    assert ids["py:mypkg.core.util"]["meta"]["fan_in"] == 2
    assert "entry_point" in ids["kt:android/app/src/main/java/x/y/MainActivity.kt"]["tags"]


def test_usage_private_and_output(tmp_path):
    root = tmp_path / "repo"
    make_tree(root)
    priv = tmp_path / "priv"
    w(priv, "job.sh", "zsh scripts/b.sh\n")
    out = tmp_path / "out"
    usage = tmp_path / "u.json"
    usage.write_text(json.dumps({"note_add": 7}))
    rc = build.main(
        ["--root", str(root), "--out", str(out), "--private-dir", str(priv), "--usage", str(usage)]
    )
    assert rc == 0
    g = json.loads((out / "graph.json").read_text())
    ids = {n["id"]: n for n in g["nodes"]}
    assert ids["tool:note_add"]["meta"]["calls"] == 7
    p = ids["script:private/job.sh"]
    assert "private" in p["tags"] and p["path"] == ""
    assert (out / "SCHEMA.md").exists() and (out / "nodes.csv").exists() and (out / "edges.csv").exists()
    assert str(priv) not in (out / "graph.json").read_text()
    # without the flag nothing private is scanned
    assert "script:private/job.sh" not in {n["id"] for n in build.build(root)["nodes"]}


LOG = (
    "2026-12-14 10:40:32,105 INFO    x.tool_watch: tool search: key=K then_used=plug_set\n"
    "2026-12-14 10:40:32,107 INFO    x.agent: turn done key=K turns=3 in=1 out=2 cost=0 error=False ms: "
    "total=5 tools=ToolSearch,plug_set\n"
    "2026-12-15 09:00:00,000 INFO    x.agent: turn done key=K turns=1 error=False ms: total=5 "
    "tools=shopping_add:2,plug_set\n"
    "2026-12-15 09:00:01,000 INFO    x.agent: turn done key=K turns=1 error=False ms: total=5 tools=-\n"
    "2026-12-15 09:00:02,000 INFO    x.agent: user said secret words here\n"
)


def test_usage_aggregation(tmp_path):
    d = tmp_path / "logs"
    d.mkdir()
    (d / "assistant-1.log").write_text(LOG)
    out = tmp_path / "usage.json"
    assert usage.main([str(d), "--out", str(out)]) == 0
    u = json.loads(out.read_text())
    assert u["plug_set"] == 2 and u["shopping_add"] == 2 and u["ToolSearch"] == 1
    assert u["_last_seen"]["plug_set"] == "2026-12-15"
    assert "secret" not in out.read_text()
    root = tmp_path / "repo"
    make_tree(root)
    ids = {n["id"]: n for n in build.build(root, usage={"note_add": 0, "_last_seen": {}})["nodes"]}
    assert ids["tool:note_add"]["meta"]["calls"] == 0


def test_viewer_self_contained(tmp_path):
    make_tree(tmp_path / "repo")
    html = viewer.render(build.build(tmp_path / "repo"))
    assert 'type="application/json"' in html and "tool:note_add" in html
    assert "http://" not in html and "https://" not in html
    assert "<script src" not in html and "<link" not in html
    assert "</script>" not in html.split('id="graph"')[1].split("</script>")[0]


def test_viewer_controls_present(tmp_path):
    make_tree(tmp_path / "repo")
    html = viewer.render(build.build(tmp_path / "repo"))
    for needle in (
        'id="oEd"',
        'value="focus"',
        'value="all"',
        'id="bRe"',
        'id="bAll"',
        'id="bCol"',
        'data-nb="1"',
        'data-nb="2"',
        'id="dt"',
        "showing 600 of",
        'id="dwin"',
        "references",
    ):
        assert needle in html, needle


def test_kotlin_references_and_orphans(tmp_path):
    make_tree(tmp_path)
    kt = "android/app/src/main/java/x/y/"
    w(tmp_path, kt + "ui/Home.kt", "package x.y.ui\n@Composable\nfun HomeScreen() { Widget() }\n")
    w(tmp_path, kt + "ui/Widget.kt", "package x.y.ui\n@Composable\nfun Widget() {}\n")
    w(tmp_path, kt + "ui/Lonely.kt", "package x.y.ui\n@Composable\nfun LonelyThing() {}\n")
    w(tmp_path, kt + "ui/OnlyPreview.kt", "package x.y.ui\n@Composable\nfun PreviewedOnly() {}\n")
    w(
        tmp_path,
        kt + "ui/Prev.kt",
        'package x.y.ui\n// LonelyThing in a comment\nval s = "LonelyThing"\n'
        "@Preview\n@Composable\nfun P() { PreviewedOnly() }\n",
    )
    w(
        tmp_path,
        kt + "MainActivity.kt",
        "package x.y\nclass MainActivity : AppCompatActivity() { fun go() { HomeScreen() } }\n",
    )
    g = build.build(tmp_path)
    ids = {n["id"]: n for n in g["nodes"]}
    ek = edge_kinds(g)
    home, widget = (f"kt:{kt}ui/{n}.kt" for n in ("Home", "Widget"))
    assert (f"kt:{kt}MainActivity.kt", home, "references") in ek
    assert (home, widget, "references") in ek
    assert "orphan" not in ids[widget]["tags"] and "orphan" not in ids[home]["tags"]
    assert "orphan" in ids[f"kt:{kt}ui/Lonely.kt"]["tags"]  # comment/string mentions do not count
    assert "orphan" in ids[f"kt:{kt}ui/OnlyPreview.kt"]["tags"]  # preview-only use


def test_tool_ownership_and_route_callers(tmp_path):
    make_tree(tmp_path)
    pk = "src/mypkg"
    w(tmp_path, f"{pk}/helpers.py", "@tool('free_tool', 'd', {})\nasync def t(a): ...\n")
    feat = tmp_path / pk / "notes/feature.py"
    w(tmp_path, f"{pk}/notes/feature.py", feat.read_text() + "from .. import helpers\n")
    w(tmp_path, f"{pk}/kiosk/web/app.js", "fetch(`/notes/${id}`)\n")
    w(tmp_path, "scripts/c.py", "URL = '/notes/1'\n")
    ids = {n["id"]: n for n in build.build(tmp_path)["nodes"]}
    assert ids["tool:free_tool"]["meta"]["feature"] == "NotesFeature"
    assert "orphan" not in ids["tool:free_tool"]["tags"]
    route = ids["route:GET /notes/{nid}"]
    assert route["meta"]["callers"] == ["kiosk", "kotlin", "script"]
    assert "orphan" not in route["tags"]
    assert ids["web:src/mypkg/kiosk/web/app.js"]["kind"] == "web_client"


def test_unregistered_tool_and_unused_route_are_orphans(tmp_path):
    make_tree(tmp_path)
    w(
        tmp_path,
        "src/mypkg/stray.py",
        "@tool('stray', 'd', {})\nasync def t(a): ...\n" + "@router.post('/nobody')\ndef p(): ...\n",
    )
    ids = {n["id"]: n for n in build.build(tmp_path)["nodes"]}
    assert "orphan" in ids["tool:stray"]["tags"]
    assert ids["route:POST /nobody"]["meta"]["callers"] == ["none"]
    assert "orphan" in ids["route:POST /nobody"]["tags"]


def test_usage_window_and_gz(tmp_path):
    import gzip

    d = tmp_path / "logs"
    d.mkdir()
    (d / "assistant-2026-12-10.log").write_text(LOG)
    with gzip.open(d / "assistant-2026-12-01.log.gz", "wt") as fh:
        fh.write("2026-12-01 08:00:00,000 INFO    x: turn done key=K tools=old_tool\n")
    out = tmp_path / "usage.json"
    assert usage.main([str(d), "--out", str(out)]) == 0
    u = json.loads(out.read_text())
    assert u["old_tool"] == 1
    assert u["_window"] == {"first": "2026-12-01", "last": "2026-12-15", "days": 15, "active_days": 3}
    assert "_dates" not in u
    graph = {"nodes": [], "edges": [], "summary": {"usage_window": u["_window"]}}
    assert "usage_window" in viewer.render(graph)
