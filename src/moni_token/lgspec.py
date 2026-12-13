"""LangGraph graph specs and their registry (issue #26, ADR-0014). Standard library only.

A spec is a small declarative JSON file that a Claude session writes for a graph its own project runs. moni_token
validates it and keeps a copy under ~/.moni_token/langgraph/graphs/<graph_id>.json. It never runs the graph, never
imports the owner's code and never executes `resume_command` (display text for the session that resumes).

Only the known fields are stored; anything else in the file is an error, so no free text slips in by accident.
"""
import json
import re
import string
from datetime import datetime
from pathlib import Path

from . import config

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
KINDS = ("rule", "judge", "human")
THREADS = ("date", "id")
STATUSES = ("done", "waiting", "failed", "running")
REASON_MAX = 40
LABEL_MAX = 40
TITLE_MAX = 80
MAX_NODES = 40
GRAPH_RX = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
NODE_RX = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}")
SESSION_RX = re.compile(r"[A-Za-z0-9_-]{1,64}")
THREAD_RX = re.compile(r"[A-Za-z0-9._:-]{1,64}")   # a thread id we are willing to print inside a command line
KEYS = ("graph_id", "title", "owner", "checkpoint_db", "thread", "nodes", "edges", "depends_on", "resume_command")
PLACEHOLDERS = {"thread", "node", "graph"}


def short(s, n: int = REASON_MAX) -> str:
    """One line, no control characters, at most n characters (an ellipsis marks a cut)."""
    if s is None:
        return ""
    s = " ".join("".join(c if c.isprintable() else " " for c in str(s)).split())
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def graph_id_ok(g) -> bool:
    return isinstance(g, str) and bool(GRAPH_RX.fullmatch(g)) and ".." not in g and not g.endswith(".")


def node_id_ok(n) -> bool:
    return isinstance(n, str) and bool(NODE_RX.fullmatch(n)) and "__" not in n


def _text(v, n: int) -> bool:
    return isinstance(v, str) and 0 < len(v) <= n and all(c.isprintable() for c in v)


def validate(raw) -> tuple[dict | None, list[str]]:
    """(clean spec, []) or (None, [error, ...]). Errors are short English codes with the offending id."""
    err: list[str] = []
    if not isinstance(raw, dict):
        return None, ["spec must be a JSON object"]
    err += [f"unknown field: {k}" for k in raw if k not in KEYS]
    gid = raw.get("graph_id")
    if not graph_id_ok(gid):
        err.append("graph_id: lowercase letters, digits, '.', '_', '-' (1-64, no '..')")
    title = raw.get("title", gid)
    if not _text(title, TITLE_MAX):
        err.append(f"title: text up to {TITLE_MAX} characters")
    owner = raw.get("owner", {})
    if not isinstance(owner, dict) or any(k not in ("project", "session") for k in owner):
        err.append("owner: an object with project and/or session")
        owner = {}
    if "project" in owner and not _text(owner["project"], 260):
        err.append("owner.project: a folder path")
    if owner.get("session") not in (None, "") and not (isinstance(owner["session"], str)
                                                       and SESSION_RX.fullmatch(owner["session"])):
        err.append("owner.session: letters, digits, '_', '-' (1-64)")
    db = raw.get("checkpoint_db")
    if not _text(db, 260):
        err.append("checkpoint_db: path of the owner's LangGraph SQLite checkpoint file")
    thread = raw.get("thread", "date")
    if thread not in THREADS:
        err.append("thread: 'date' (thread id is the run's date, YYYY-MM-DD) or 'id'")
    nodes_in = raw.get("nodes")
    nodes: list[dict] = []
    if not isinstance(nodes_in, list) or not nodes_in or len(nodes_in) > MAX_NODES:
        err.append(f"nodes: a list of 1-{MAX_NODES} nodes")
        nodes_in = []
    seen: set[str] = set()
    for i, n in enumerate(nodes_in):
        if not isinstance(n, dict) or any(k not in ("id", "label", "kind", "days") for k in n):
            err.append(f"nodes[{i}]: an object with id, label, kind, days")
            continue
        nid = n.get("id")
        if not node_id_ok(nid):
            err.append(f"nodes[{i}].id: a letter, then letters, digits, '_', '-' (up to 40, no '__')")
            continue
        if nid in seen:
            err.append(f"nodes[{i}].id: duplicate {nid}")
            continue
        seen.add(nid)
        label = n.get("label", nid)
        if not _text(label, LABEL_MAX):
            err.append(f"nodes.{nid}.label: text up to {LABEL_MAX} characters")
        kind = n.get("kind", "rule")
        if kind not in KINDS:
            err.append(f"nodes.{nid}.kind: one of {', '.join(KINDS)}")
        days = n.get("days", [])
        if not isinstance(days, list) or any(d not in DAYS for d in days) or len(set(days)) != len(days):
            err.append(f"nodes.{nid}.days: a list of distinct {', '.join(DAYS)}")
            days = []
        nodes.append(dict(id=nid, label=label, kind=kind, days=[d for d in DAYS if d in days]))
    edges: list[list[str]] = []
    edges_in = raw.get("edges", [])
    if not isinstance(edges_in, list):
        err.append("edges: a list of [from, to] pairs")
        edges_in = []
    for i, e in enumerate(edges_in):
        if not (isinstance(e, list) and len(e) == 2 and all(isinstance(x, str) for x in e)):
            err.append(f"edges[{i}]: a [from, to] pair of node ids")
            continue
        a, b = e
        for x in (a, b):
            if x not in seen:
                err.append(f"edges[{i}]: unknown node {short(x, 40)}")
        if a == b:
            err.append(f"edges[{i}]: a node cannot follow itself")
        elif [a, b] in edges:
            err.append(f"edges[{i}]: duplicate {a} -> {b}")
        elif a in seen and b in seen:
            edges.append([a, b])
    if edges and _has_cycle([n["id"] for n in nodes], edges):
        err.append("edges: the graph must not have a cycle (loops stay inside a node)")
    deps: list[dict] = []
    deps_in = raw.get("depends_on", [])
    if not isinstance(deps_in, list):
        err.append("depends_on: a list of {node, after}")
        deps_in = []
    for i, d in enumerate(deps_in):
        if not isinstance(d, dict) or set(d) != {"node", "after"}:
            err.append(f"depends_on[{i}]: an object with node and after")
            continue
        if d["node"] not in seen:
            err.append(f"depends_on[{i}].node: unknown node {short(d['node'], 40)}")
            continue
        ref = parse_ref(d["after"])
        if ref is None:
            err.append(f"depends_on[{i}].after: '<graph_id>:<node_id>'")
            continue
        if ref[0] == gid:
            err.append(f"depends_on[{i}].after: same graph; use edges")
            continue
        if {"node": d["node"], "after": d["after"]} not in deps:
            deps.append({"node": d["node"], "after": d["after"]})
    cmd = raw.get("resume_command", "")
    if cmd != "":
        if not _text(cmd, 300):
            err.append("resume_command: one line, up to 300 characters")
        else:
            try:
                names = {f for _, f, _, _ in string.Formatter().parse(cmd) if f is not None}
            except ValueError:
                names = {"?"}
            if names - PLACEHOLDERS:
                err.append("resume_command: placeholders are {thread}, {node} and {graph} only")
    if err:
        return None, err
    out = dict(graph_id=gid, title=title, owner={k: owner[k] for k in ("project", "session") if owner.get(k)},
               checkpoint_db=db, thread=thread, nodes=nodes, edges=edges, depends_on=deps, resume_command=cmd)
    return out, []


def parse_ref(s) -> tuple[str, str] | None:
    """'jobs.weekly:check' -> ('jobs.weekly', 'check')."""
    if not isinstance(s, str) or s.count(":") != 1:
        return None
    g, n = s.split(":")
    return (g, n) if graph_id_ok(g) and node_id_ok(n) else None


def _has_cycle(ids: list[str], edges: list[list[str]]) -> bool:
    indeg = {i: 0 for i in ids}
    for _, b in edges:
        indeg[b] += 1
    todo = [i for i in ids if not indeg[i]]
    n = 0
    while todo:
        x = todo.pop()
        n += 1
        for a, b in edges:
            if a == x:
                indeg[b] -= 1
                if not indeg[b]:
                    todo.append(b)
    return n != len(ids)


def layers(spec: dict) -> dict[str, int]:
    """Longest-path layer of each node (sources are 0), for the drawing."""
    lay = {n["id"]: 0 for n in spec["nodes"]}
    for _ in range(len(lay)):
        changed = False
        for a, b in spec["edges"]:
            if lay[b] < lay[a] + 1:
                lay[b] = lay[a] + 1
                changed = True
        if not changed:
            break
    return lay


def norm_path(p) -> str:
    """A folder or file path as one comparable string: absolute, forward slashes."""
    return Path(p).expanduser().resolve().as_posix()


def same_path(a, b) -> bool:
    return bool(a) and bool(b) and norm_path(a).casefold().rstrip("/") == norm_path(b).casefold().rstrip("/")


def graphs_dir() -> Path:
    return config.data_dir() / "langgraph" / "graphs"


def spec_path(gid: str) -> Path:
    if not graph_id_ok(gid):
        raise ValueError("bad graph_id")
    return graphs_dir() / f"{gid}.json"


def any_registered() -> bool:
    d = graphs_dir()
    try:
        return any(p.suffix == ".json" for p in d.iterdir())
    except OSError:
        return False


def load_all() -> tuple[list[dict], list[str]]:
    """Registered specs sorted by graph_id, and the names of files that no longer validate (skipped)."""
    out, bad = [], []
    d = graphs_dir()
    try:
        files = sorted(p for p in d.iterdir() if p.suffix == ".json")
    except OSError:
        return [], []
    for p in files:
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            bad.append(p.name)
            continue
        meta = {k: raw.pop(k) for k in ("registered_at",) if k in raw}
        spec, err = validate(raw)
        if spec is None or p.stem != spec["graph_id"]:
            bad.append(p.name)
            continue
        out.append({**spec, **meta})
    return out, bad


def load(gid: str) -> dict | None:
    return next((s for s in load_all()[0] if s["graph_id"] == gid), None)


def register(raw, *, project: str | None = None, session: str | None = None, cwd: str | None = None,
             force: bool = False) -> tuple[dict | None, list[str], str]:
    """Validate and store. Returns (spec, errors, action) with action 'added' | 'updated' | ''.
    The owning project is --project, else the spec's owner.project, else the folder the command ran in.
    A relative checkpoint_db is taken from the owning project's folder. Replacing a graph registered by another
    project needs force."""
    spec, err = validate(raw)
    if spec is None:
        return None, err, ""
    if session not in (None, "") and not SESSION_RX.fullmatch(session):
        return None, ["--session: letters, digits, '_', '-' (1-64)"], ""
    proj = norm_path(project or spec["owner"].get("project") or cwd or Path.cwd())
    spec["owner"] = {"project": proj, **({"session": session or spec["owner"]["session"]}
                                         if (session or spec["owner"].get("session")) else {})}
    db = Path(spec["checkpoint_db"]).expanduser()
    spec["checkpoint_db"] = norm_path(db if db.is_absolute() else Path(proj) / db)
    old = load(spec["graph_id"])
    if old and not force and not same_path(old["owner"].get("project"), proj):
        return None, [f"graph_id {spec['graph_id']} is registered by another project "
                      f"({old['owner'].get('project')}); use --force to replace it"], ""
    spec["registered_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    p = spec_path(spec["graph_id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)
    return spec, [], "updated" if old else "added"


def unregister(gid: str) -> bool:
    try:
        spec_path(gid).unlink()
        return True
    except (OSError, ValueError):
        return False


def fill_command(spec: dict, thread: str, node: str) -> str:
    """resume_command with its placeholders filled; a thread id we would not print in a command shows as <thread>."""
    cmd = spec.get("resume_command") or ""
    if not cmd:
        return ""
    th = thread if isinstance(thread, str) and THREAD_RX.fullmatch(thread) else "<thread>"
    return cmd.format(thread=th, node=node, graph=spec["graph_id"])
