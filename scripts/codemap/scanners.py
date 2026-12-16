"""Scanners for the code map: each returns nodes (dicts) and edges (tuples) from one source area."""

from __future__ import annotations

import ast
import re
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

Node = dict
Edge = tuple[str, str, str, int]  # src, dst, kind, weight

HTTP = {"get", "post", "put", "patch", "delete"}
SKIP_DIRS = {".git", ".venv", "node_modules", "build", "__pycache__", ".gradle"}


def node(id_: str, kind: str, path: str, loc: int, cluster: str, tags=None, meta=None) -> Node:
    return {
        "id": id_,
        "kind": kind,
        "path": path,
        "loc": loc,
        "cluster": cluster,
        "tags": sorted(set(tags or [])),
        "meta": meta or {},
    }


def read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def loc_of(text: str) -> int:
    return sum(1 for ln in text.splitlines() if ln.strip())


def walk(root: Path, pattern: str):
    for p in sorted(root.rglob(pattern)):
        if not (set(p.relative_to(root).parts) & SKIP_DIRS):
            yield p


# ---------------------------------------------------------------- python
def find_package(root: Path) -> tuple[str, Path] | None:
    src = root / "src"
    if src.is_dir():
        for d in sorted(src.iterdir()):
            if (d / "__init__.py").exists():
                return d.name, d
    return None


def module_name(pkg: str, pkg_dir: Path, f: Path) -> str:
    rel = f.relative_to(pkg_dir).with_suffix("")
    parts = [pkg, *rel.parts]
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _resolve_from(cur: str, is_pkg: bool, level: int, mod: str | None) -> str:
    base = cur.split(".")
    if not is_pkg:
        base = base[:-1]
    if level > 1:
        base = base[: len(base) - (level - 1)]
    return ".".join([*base, *([mod] if mod else [])])


def py_imports(tree: ast.AST, cur: str, is_pkg: bool, known: set[str]) -> dict[str, int]:
    out: dict[str, int] = {}

    def add(name: str) -> None:
        while name and name not in known:
            name = name.rpartition(".")[0]
        if name and name != cur:
            out[name] = out.get(name, 0) + 1

    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                add(a.name)
        elif isinstance(n, ast.ImportFrom):
            base = _resolve_from(cur, is_pkg, n.level, n.module) if n.level else (n.module or "")
            for a in n.names:
                add(f"{base}.{a.name}" if f"{base}.{a.name}" in known else base)
    return out


def _lit(n: ast.AST) -> str | None:
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


def scan_python(root: Path):
    """Returns nodes, edges, and facts (modules, routes, tools) used by later passes."""
    nodes: list[Node] = []
    edges: list[Edge] = []
    found = find_package(root)
    if not found:
        return nodes, edges, {"pkg": None, "root": root, "known": set()}
    pkg, pkg_dir = found
    names = {f: module_name(pkg, pkg_dir, f) for f in walk(pkg_dir, "*.py")}
    known = set(names.values())
    tools: dict[str, str] = {}
    routes: dict[str, set[str]] = {}
    mcp_names: dict[str, str] = {}

    def cluster_of(mod: str) -> str:
        parts = mod.split(".")
        return parts[1] if len(parts) > 2 else "_root"

    for f, mod in names.items():
        text = read(f)
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        rel = f.relative_to(pkg_dir)
        cluster = rel.parts[0] if len(rel.parts) > 1 else "_root"
        nodes.append(node(f"py:{mod}", "py_module", f.relative_to(root).as_posix(), loc_of(text), cluster))
        for dst, w in py_imports(tree, mod, f.name == "__init__.py", known).items():
            edges.append((f"py:{mod}", f"py:{dst}", "imports", w))
        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                fn = n.func
                fname = (
                    fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
                )
                if fname == "tool" and n.args and (t := _lit(n.args[0])):
                    tools[t] = mod
                if fname == "create_sdk_mcp_server":
                    for kw in n.keywords:
                        if kw.arg == "name" and (s := _lit(kw.value)):
                            mcp_names[s] = mod
            if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef):
                for d in n.decorator_list:
                    if (
                        isinstance(d, ast.Call)
                        and isinstance(d.func, ast.Attribute)
                        and d.func.attr in HTTP
                        and d.args
                        and (p := _lit(d.args[0])) is not None
                    ):
                        routes.setdefault(f"route:{d.func.attr.upper()} {p}", set()).add(mod)
    for t, mod in tools.items():
        nodes.append(node(f"tool:{t}", "llm_tool", "", 0, cluster_of(mod), meta={"module": mod}))
    for r, mods in routes.items():
        m = sorted(mods)[0]
        method, _, path = r[6:].partition(" ")
        meta = {"method": method, "path": path, "modules": sorted(mods)}
        nodes.append(node(r, "route", "", 0, cluster_of(m), meta=meta))
    for s, mod in mcp_names.items():
        nodes.append(node(f"mcp:{s}", "mcp_server", "", 0, cluster_of(mod), ["in_process"], {"module": mod}))
    facts = {
        "pkg": pkg,
        "pkg_dir": pkg_dir,
        "root": root,
        "known": known,
        "tools": tools,
        "routes": routes,
        "mcp": mcp_names,
        "imports": [(a[3:], b[3:]) for a, b, k, _ in edges if k == "imports"],
    }
    return nodes, edges, facts


def _owners(facts: dict, feats: list[tuple[str, str]]) -> dict[str, str]:
    """tool module -> feature id: the feature registering that module, else a feature importing it
    (up to 3 hops through the import graph), else a feature of the same top-level subpackage."""
    rev: dict[str, set[str]] = {}
    for a, b in facts.get("imports", []):
        rev.setdefault(b, set()).add(a)
    by_mod = {m: fid for fid, m in feats}
    out: dict[str, str] = {}
    for mod in set(facts.get("tools", {}).values()):
        if mod in by_mod:
            out[mod] = by_mod[mod]
            continue
        frontier, seen = {mod}, {mod}
        for _ in range(3):
            frontier = {i for m in frontier for i in rev.get(m, ())} - seen
            seen |= frontier
            hit = sorted(by_mod[m] for m in frontier if m in by_mod)
            if hit:
                out[mod] = hit[0]
                break
        else:
            top = mod.split(".")[1:2]
            same = sorted(f for f, m in feats if m.split(".")[1:2] == top)
            if same:
                out[mod] = same[0]
    return out


def scan_features(root: Path, facts: dict, nodes_in: list[Node] | None = None):
    """features_registry BUILTIN list -> feature nodes; a feature registers the tools/routes of its module."""
    nodes: list[Node] = []
    edges: list[Edge] = []
    pkg = facts.get("pkg")
    reg = facts.get("pkg_dir") and facts["pkg_dir"] / "core" / "features_registry.py"
    if not reg or not reg.exists():
        return nodes, edges
    try:
        tree = ast.parse(read(reg))
    except SyntaxError:
        return nodes, edges
    specs: list[str] = []
    for n in ast.walk(tree):
        target = (
            n.target if isinstance(n, ast.AnnAssign) else n.targets[0] if isinstance(n, ast.Assign) else None
        )
        if isinstance(target, ast.Name) and target.id == "BUILTIN" and isinstance(n.value, ast.List):
            specs = [s for e in n.value.elts if (s := _lit(e))]
    regmod = f"{pkg}.core.features_registry"
    feats = [(f"feature:{sp.partition(':')[2]}", f"{pkg}.{sp.partition(':')[0]}") for sp in specs]
    owners = _owners(facts, feats)
    fcluster = {fid: m.split(".")[1] for fid, m in feats}
    direct = {m for _, m in feats}
    for tn in nodes_in or []:
        if tn["kind"] == "llm_tool" and (o := owners.get(tn["meta"].get("module", ""))):
            tn["meta"]["feature"] = o[8:]
            tn["cluster"] = fcluster.get(o, tn["cluster"])
            if tn["meta"]["module"] not in direct:
                edges.append((o, tn["id"], "registers", 1))
    for spec in specs:
        modpart, _, cls = spec.partition(":")
        mod = f"{pkg}.{modpart}"
        fid = f"feature:{cls}"
        nodes.append(
            node(
                fid, "feature", mod.replace(".", "/") + ".py", 0, modpart.split(".")[0], meta={"module": mod}
            )
        )
        if mod in facts["known"]:
            edges.append((f"py:{regmod}", f"py:{mod}", "imports", 1))
            edges.append((fid, f"py:{mod}", "configures", 1))
        for t, tm in facts["tools"].items():
            if tm == mod:
                edges.append((fid, f"tool:{t}", "registers", 1))
        for r, ms in facts["routes"].items():
            if mod in ms:
                edges.append((fid, r, "registers", 1))
        for s, sm in facts["mcp"].items():
            if sm == mod:
                edges.append((fid, f"mcp:{s}", "registers", 1))
    return nodes, edges


# ---------------------------------------------------------------- scripts
def project_scripts(root: Path) -> dict[str, str]:
    text = read(root / "pyproject.toml")
    m = re.search(r"^\[project\.scripts\]\s*\n(.*?)(?=^\[|\Z)", text, re.S | re.M)
    out = {}
    for ln in (m.group(1) if m else "").splitlines():
        mm = re.match(r'\s*([\w.-]+)\s*=\s*"([\w.]+):(\w+)"', ln)
        if mm:
            out[mm.group(1)] = mm.group(2)
    return out


def scan_scripts(root: Path, facts: dict, private_dir: Path | None):
    nodes: list[Node] = []
    edges: list[Edge] = []
    entries = project_scripts(root)
    files: list[tuple[Path, str, bool]] = []
    sdir = root / "scripts"
    if sdir.is_dir():
        for p in walk(sdir, "*"):
            first = p.relative_to(sdir).parts[0]
            if p.is_file() and p.suffix in {".py", ".sh", ".ps1"} and first != "codemap":
                files.append((p, p.relative_to(root).as_posix(), False))
    if private_dir and private_dir.is_dir():
        for p in sorted(private_dir.iterdir()):
            if p.is_file() and p.suffix in {".py", ".sh"}:
                files.append((p, f"private/{p.name}", True))
    texts = {rel: read(p) for p, rel, _ in files}
    by_name: dict[str, str] = {}
    for _, rel, _priv in files:
        by_name.setdefault(rel.rsplit("/", 1)[-1], rel)
    known = facts.get("known", set())
    for p, rel, priv in files:
        parts = rel.split("/")
        cluster = "private" if priv else (parts[1] if len(parts) > 2 else "scripts")
        text = texts[rel]
        # private nodes carry no path: the overlay must not leak local locations
        nodes.append(
            node(
                f"script:{rel}",
                "script",
                "" if priv else rel,
                loc_of(text),
                cluster,
                ["private"] if priv else [],
            )
        )
        seen: dict[str, int] = {}
        for m in re.finditer(r"([\w-]+\.(?:py|sh|ps1))\b", text):
            tgt = by_name.get(m.group(1))
            if tgt and tgt != rel:
                seen[tgt] = seen.get(tgt, 0) + 1
        for tgt, w in seen.items():
            edges.append((f"script:{rel}", f"script:{tgt}", "calls_script", w))
        for m in re.finditer(r"\buv run (?:python -m )?([\w.-]+)", text):
            ep = entries.get(m.group(1))
            if ep and ep in known:
                edges.append((f"script:{rel}", f"py:{ep}", "calls_script", 1))
        if p.suffix == ".py":
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            for dst, w in py_imports(tree, "scripts." + p.stem, False, known).items():
                edges.append((f"script:{rel}", f"py:{dst}", "imports", w))
    return nodes, edges


# ---------------------------------------------------------------- kotlin
KT_ENTRY = re.compile(r":\s*(?:\w*Activity|Application|\w*Service|\w*Receiver|\w*Provider)\b")
KT_DECL = re.compile(
    r"^(?P<mods>(?:(?:@\w+(?:\([^)\n]*\))?|public|private|internal|protected|data|sealed|enum|abstract|open"
    r"|annotation|inline|value|suspend|expect|actual|const)[ \t]+)*)"
    r"(?:class|object|interface|typealias|fun)[ \t]+(?:<[^>\n]*>[ \t]*)?(?:[\w.]+\.)?(?P<name>\w+)",
    re.M,
)
KT_WORD = re.compile(r"[A-Za-z_]\w*")
KT_MIN_NAME = 4
KT_MAX_FILES = 40  # an identifier used in more files than this is too common to mean a reference


def _kt_strip(text: str) -> str:
    """Remove comments and string literals so identifiers inside them do not count."""
    text = re.sub(r'"""(?:.|\n)*?"""', '""', text)
    text = re.sub(r"/\*(?:.|\n)*?\*/", " ", text)
    text = re.sub(r"//[^\n]*", " ", text)
    return re.sub(r'"(?:\\.|[^"\\\n])*"', '""', text)


def _kt_drop_previews(text: str) -> str:
    """Cut @Preview functions: a preview alone does not prove real use."""
    pos = 0
    while (m := re.compile(r"@Preview\b").search(text, pos)) is not None:
        f = re.compile(r"\bfun\b").search(text, m.end())
        brace = text.find("{", f.end()) if f else -1
        if brace < 0:
            pos = m.end()
            continue
        depth, end = 0, len(text)
        for k in range(brace, len(text)):
            depth += (text[k] == "{") - (text[k] == "}")
            if depth == 0:
                end = k + 1
                break
        text = text[: m.start()] + text[end:]
        pos = m.start()
    return text


def _kt_decls(clean: str) -> set[str]:
    """Top-level (column 0) non-private declarations."""
    return {m.group("name") for m in KT_DECL.finditer(clean) if "private" not in m.group("mods")}


def _kt_manifest_names(adir: Path) -> set[str]:
    names: set[str] = set()
    for mf in walk(adir, "AndroidManifest.xml") if adir.is_dir() else []:
        for m in re.finditer(r'android:name="([\w.]+)"', read(mf)):
            names.add(m.group(1).rsplit(".", 1)[-1])
    return names


def _is_kt_test(rel: str) -> bool:
    return "/test/" in rel or "/androidTest/" in rel


def _kt_cluster(p: str, common: str) -> str:
    rest = p[len(common) :].strip(".") if p.startswith(common) else p
    return rest.split(".")[0] if rest else "_root"


def _route_regex(path: str):
    segs = [("[^/]+" if s.startswith("{") else re.escape(s)) for s in path.strip("/").split("/") if s]
    return re.compile(r"(?:^|/)" + "/".join(segs) + r"$") if segs else None


def scan_kotlin(root: Path, routes: dict[str, dict]):
    nodes: list[Node] = []
    edges: list[Edge] = []
    adir = root / "android"
    files = list(walk(adir, "*.kt")) if adir.is_dir() else []
    info = []
    for f in files:
        text = read(f)
        m = re.search(r"^package\s+([\w.]+)", text, re.M)
        info.append((f, text, m.group(1) if m else ""))
    pkgs = sorted({p for _, _, p in info if p})
    common = ""
    if pkgs:
        parts = [p.split(".") for p in pkgs]
        n = 0
        while all(len(x) > n for x in parts) and len({x[n] for x in parts}) == 1:
            n += 1
        common = ".".join(parts[0][:n])
    by_fq = {f"{p}.{f.stem}": f"kt:{f.relative_to(root).as_posix()}" for f, _, p in info}
    for p in pkgs:
        nodes.append(node(f"ktpkg:{p}", "kt_package", "", 0, _kt_cluster(p, common)))
    route_pats = route_patterns(routes)
    manifest = _kt_manifest_names(adir)
    declared: dict[str, set[str]] = {}  # identifier -> declaring file ids
    words: dict[str, set[str]] = {}  # file id -> identifiers used outside previews
    decls: dict[str, set[str]] = {}
    for f, text, _p in info:
        fid = f"kt:{f.relative_to(root).as_posix()}"
        clean = _kt_strip(text)
        decls[fid] = _kt_decls(clean)
        for name in decls[fid]:
            declared.setdefault(name, set()).add(fid)
        words[fid] = set(KT_WORD.findall(_kt_drop_previews(clean)))
    users: dict[str, set[str]] = {}
    for fid, ws in words.items():
        for wd in ws & declared.keys():
            users.setdefault(wd, set()).add(fid)
    ref: dict[tuple[str, str], int] = {}
    for name, dfiles in declared.items():
        if len(name) < KT_MIN_NAME or len(users.get(name, ())) > KT_MAX_FILES:
            continue
        for src in users.get(name, ()):
            for dst in dfiles:
                # test files may reference tests; production code never counts as used by a test
                if src != dst and (not _is_kt_test(src) or _is_kt_test(dst)):
                    ref[(src, dst)] = ref.get((src, dst), 0) + 1
    for (src, dst), wt in ref.items():
        edges.append((src, dst, "references", wt))
    for f, text, p in info:
        rel = f.relative_to(root).as_posix()
        is_test = _is_kt_test(rel)
        is_entry = bool(KT_ENTRY.search(text)) or bool(decls[f"kt:{rel}"] & manifest)
        tags = (["test"] if is_test else []) + (["entry_point"] if is_entry else [])
        fid = f"kt:{rel}"
        nodes.append(node(fid, "kt_file", rel, loc_of(text), _kt_cluster(p, common), tags))
        for m in re.finditer(r"^import\s+([\w.]+)", text, re.M):
            fq = m.group(1)
            pk = fq.rpartition(".")[0]
            if fq in by_fq and by_fq[fq] != fid:
                edges.append((fid, by_fq[fq], "imports", 1))
            elif pk in pkgs and pk != p:
                edges.append((fid, f"ktpkg:{pk}", "imports", 1))
        for rid, wt in route_hits(text, route_pats).items():
            edges.append((fid, rid, "calls_route", wt))
    return nodes, edges


# ---------------------------------------------------------------- web clients (js/html in the repo)
PATH_LIT = re.compile(r"[\"'`](/[A-Za-z0-9_\-/{}$.]*)")
WEB_DIRS = {
    "kiosk": ("kiosk/web",),
    "admin": ("admin_console/web", "admin_console/templates", "admin_console/static"),
    "dashboard": ("dashboard/static", "dashboard/templates", "dashboard/web"),
}
WEB_EXT = {".js", ".html", ".htm", ".jinja", ".j2"}


def route_patterns(routes: dict[str, dict]):
    return [(rid, rx) for rid, r in routes.items() if (rx := _route_regex(r["path"]))]


def route_hits(text: str, route_pats) -> dict[str, int]:
    hits: dict[str, int] = {}
    for m in PATH_LIT.finditer(text):
        lit = re.sub(r"\$\{[^}]*\}|\$\w+", "{}", m.group(1)).split("?")[0].rstrip("/")
        if len(lit) < 2:
            continue
        for rid, rx in route_pats:
            if rx.search(lit):
                hits[rid] = hits.get(rid, 0) + 1
    return hits


def scan_web_clients(root: Path, facts: dict, routes: dict[str, dict]):
    """Browser code in the package that calls routes: web_client nodes + calls_route edges."""
    nodes: list[Node] = []
    edges: list[Edge] = []
    pkg_dir = facts.get("pkg_dir")
    if not pkg_dir or not routes:
        return nodes, edges
    pats = route_patterns(routes)
    for client, subs in WEB_DIRS.items():
        for sub in subs:
            d = pkg_dir / sub
            for p in walk(d, "*") if d.is_dir() else []:
                if not p.is_file() or p.suffix not in WEB_EXT or p.name.endswith(".min.js"):
                    continue
                text = read(p)
                rel = p.relative_to(root).as_posix()
                nid = f"web:{rel}"
                meta = {"client": client}
                nodes.append(node(nid, "web_client", rel, loc_of(text), client, ["entry_point"], meta))
                for rid, wt in route_hits(text, pats).items():
                    edges.append((nid, rid, "calls_route", wt))
    return nodes, edges


# ---------------------------------------------------------------- agents, skills, mcp, config, tests
def _frontmatter(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    out = {}
    for ln in (m.group(1) if m else "").splitlines():
        k, _, v = ln.partition(":")
        if v:
            out[k.strip()] = v.strip()
    return out


def _tool_edges(src: str, refs: list[str], tool_ids: set[str], mcp_ids: set[str]) -> list[Edge]:
    out: list[Edge] = []
    for ref in refs:
        ref = str(ref).strip().strip("\"'")
        if ref.startswith("mcp__"):
            parts = ref.split("__")
            if len(parts) > 2 and f"tool:{parts[-1]}" in tool_ids:
                out.append((src, f"tool:{parts[-1]}", "uses_tool", 1))
            elif f"mcp:{parts[1]}" in mcp_ids:
                out.append((src, f"mcp:{parts[1]}", "uses_tool", 1))
        elif f"tool:{ref}" in tool_ids:
            out.append((src, f"tool:{ref}", "uses_tool", 1))
    return out


def _yaml(f: Path):
    if yaml is None or not f.exists():
        return None
    try:
        return yaml.safe_load(read(f))
    except Exception:
        return None


def scan_agents(root: Path, tool_ids: set[str], mcp_ids: set[str]):
    nodes: list[Node] = []
    edges: list[Edge] = []
    claude = root / ".claude"
    for p in walk(claude, "*.md") if claude.is_dir() else []:
        parts = p.relative_to(claude).parts
        if parts[0] == "agents":
            kind, name = "agent", p.stem
        elif parts[0] == "skills" and p.name == "SKILL.md":
            kind, name = "skill", parts[1]
        else:
            continue
        text = read(p)
        fm = _frontmatter(text)
        nid = f"{kind}:{fm.get('name', name)}"
        nodes.append(node(nid, kind, p.relative_to(root).as_posix(), loc_of(text), kind + "s"))
        edges += _tool_edges(nid, fm.get("tools", "").split(","), tool_ids, mcp_ids)
    for fn in ("agents.example.yaml", "agents.yaml.example"):
        data = _yaml(root / fn)
        for name, spec in ((data or {}).get("agents") or {}).items():
            spec = spec or {}
            nid = f"agent:{name}"
            nodes.append(node(nid, "agent", fn, 0, "agents", ["delegation"]))
            refs = [r.get("tool", "") for r in spec.get("rules", []) if isinstance(r, dict)]
            edges += _tool_edges(nid, [*refs, *spec.get("tools", [])], tool_ids, mcp_ids)
            for s in spec.get("mcp_servers") or []:
                nodes.append(node(f"mcp:{s}", "mcp_server", fn, 0, "mcp", ["external"]))
                edges.append((nid, f"mcp:{s}", "uses_tool", 1))
    return nodes, edges


def scan_config(root: Path, facts: dict):
    nodes: list[Node] = []
    edges: list[Edge] = []
    data = _yaml(root / "config.example.yaml")
    for key, val in (data or {}).items():
        cid = f"cfg:{key}"
        nodes.append(node(cid, "config_key", "config.example.yaml", 0, "config"))
        if key == "mcp_servers" and isinstance(val, dict):
            for s in val:
                nodes.append(node(f"mcp:{s}", "mcp_server", "config.example.yaml", 0, "mcp", ["external"]))
                edges.append((cid, f"mcp:{s}", "configures", 1))
        for mod in facts.get("known", ()):
            parts = mod.split(".")
            if len(parts) > 1 and parts[1] == key:
                edges.append((cid, f"py:{mod}", "configures", 1))
    return nodes, edges


def scan_tests(root: Path, facts: dict):
    nodes: list[Node] = []
    edges: list[Edge] = []
    tdir = root / "tests"
    for p in walk(tdir, "test_*.py") if tdir.is_dir() else []:
        text = read(p)
        rel = p.relative_to(root).as_posix()
        tid = f"test:{rel}"
        nodes.append(node(tid, "test", rel, loc_of(text), "tests"))
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for dst, w in py_imports(tree, "tests." + p.stem, False, facts.get("known", set())).items():
            edges.append((tid, f"py:{dst}", "tests", w))
    return nodes, edges


def scan_script_routes(root: Path, routes: dict[str, dict], script_nodes: list[Node]):
    """Scripts (public ones; private nodes carry no path) that mention route paths."""
    edges: list[Edge] = []
    pats = route_patterns(routes)
    for sn in script_nodes:
        if sn["kind"] == "script" and sn["path"]:
            for rid, wt in route_hits(read(root / sn["path"]), pats).items():
                edges.append((sn["id"], rid, "calls_route", wt))
    return edges
