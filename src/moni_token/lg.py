"""Helper library for projects that run their own LangGraph graphs and show them on moni_token (issue #26, ADR-0014).

This module runs inside the OWNING project (e.g. `uv add "moni-token[langgraph]"` there). moni_token itself never
imports it at run time and never runs a graph. No network, no LLM: judgement happens in an interactive Claude Code
session that lists the pending items and resumes the graph with the owner's command.

    from langgraph.checkpoint.sqlite import SqliteSaver
    from moni_token import lg

    class State(lg.BoardState, total=False):
        jobs: list            # the owner's own data; moni_token never reads it

    def scan(state):                      # rule node: return a state update
        return {"jobs": [...], lg.REASON: "3 new"}
    def review(state, answer):            # judge / human node: gets the session's answer on resume
        return {"picked": answer}

    with SqliteSaver.from_conn_string("checkpoints.sqlite") as saver:
        app = lg.build("graph.json", {"scan": scan, "review": review}, State).compile(checkpointer=saver)
        lg.run(app, "2026-12-17")                     # stops at review: board says waiting
        lg.resume(app, "2026-12-17", {"ok": True})    # the session's decision

The agreed `board` channel: {node_id: {"status": done|waiting|failed|running, "at": ISO time, "reason": <=40 chars}}.
Node wrappers write it: done (with an optional short reason from the update's `lg.REASON` key), failed (the
`lg.Fail` reason, or only the exception's class name - never its message, which may quote personal data), waiting
(judge / human nodes, just before `interrupt()`; the reason comes from `prompts[node](state)` or the label).
"""
import json
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Callable, TypedDict

from .lgspec import DAYS, short, validate

try:
    from langgraph.config import get_config
    from langgraph.errors import GraphBubbleUp
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt
except ImportError as e:   # pragma: no cover - exercised only without the extra
    raise ImportError("moni_token.lg needs the langgraph extra: uv add \"moni-token[langgraph]\"") from e

REASON = "_board_reason"   # optional key in a node's returned update: the short reason shown on the board
WAIT = "__wait"            # suffix of the hidden node that marks a judge / human node as waiting


def merge_board(old: dict | None, new: dict | None) -> dict:
    out = dict(old or {})
    out.update(new or {})
    return out


class BoardState(TypedDict, total=False):
    board: Annotated[dict, merge_board]


class Fail(Exception):
    """Raise in a node to fail it with a short reason shown on the board, e.g. Fail("HTTP 403, stopped")."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = short(reason)


def _now() -> datetime:
    return datetime.now().astimezone()


def entry(status: str, reason: str = "") -> dict:
    return dict(status=status, at=_now().isoformat(timespec="seconds"), reason=short(reason))


def load_spec(spec) -> dict:
    """A spec dict or a path to the JSON file, validated the same way `moni-token lg register` does."""
    if isinstance(spec, (str, Path)):
        spec = json.loads(Path(spec).read_text(encoding="utf-8"))
    clean, err = validate({k: v for k, v in spec.items() if k != "registered_at"})
    if clean is None:
        raise ValueError("invalid graph spec: " + "; ".join(err))
    return clean


def _runs_today(spec: dict, node: dict) -> bool:
    if not node["days"]:
        return True
    d = None
    if spec["thread"] == "date":
        try:
            d = date.fromisoformat(str(get_config()["configurable"]["thread_id"])[:10])
        except (KeyError, ValueError, RuntimeError):
            d = None
    d = d or _now().date()
    return DAYS[d.weekday()] in node["days"]


def _finish(nid: str, fn: Callable[[], Any]) -> dict:
    try:
        out = fn() or {}
    except GraphBubbleUp:      # interrupt() and friends must reach LangGraph
        raise
    except Fail as e:
        return {"board": {nid: entry("failed", e.reason)}}
    except Exception as e:     # only the class name: the message may quote the owner's data
        return {"board": {nid: entry("failed", type(e).__name__)}}
    out = dict(out)
    reason = out.pop(REASON, "")
    return {**out, "board": merge_board(out.get("board"), {nid: entry("done", reason)})}


def build(spec, nodes: dict[str, Callable], state_schema=BoardState,
          prompts: dict[str, Callable] | None = None) -> StateGraph:
    """A StateGraph for `spec` (dict or JSON path). `nodes` maps every node id to its callable: `fn(state)` for
    rule nodes, `fn(state, answer)` for judge / human nodes. `state_schema` must have the `board` channel (extend
    `BoardState`). A failed node ends the run (its successors do not start); a node whose `days` exclude the run's
    day passes through without a board entry. A node with several predecessors waits for them (`defer`)."""
    spec = load_spec(spec)
    if "board" not in getattr(state_schema, "__annotations__", {}) and not any(
            "board" in getattr(b, "__annotations__", {}) for b in getattr(state_schema, "__mro__", ())):
        raise ValueError("state_schema needs the board channel: extend moni_token.lg.BoardState")
    missing = [n["id"] for n in spec["nodes"] if n["id"] not in nodes]
    if missing:
        raise ValueError("no callable for nodes: " + ", ".join(missing))
    prompts = prompts or {}
    g = StateGraph(state_schema)
    preds: dict[str, list[str]] = {n["id"]: [] for n in spec["nodes"]}
    succ: dict[str, list[str]] = {n["id"]: [] for n in spec["nodes"]}
    for a, b in spec["edges"]:
        preds[b].append(a)
        succ[a].append(b)
    entry_name = {}
    for n in spec["nodes"]:
        nid, fn = n["id"], nodes[n["id"]]
        defer = len(preds[nid]) > 1
        if n["kind"] == "rule":
            def run(state, _nid=nid, _fn=fn, _n=n):
                if not _runs_today(spec, _n):
                    return {}
                return _finish(_nid, lambda: _fn(state))
            g.add_node(nid, run, defer=defer)
            entry_name[nid] = nid
            continue

        def wait(state, _nid=nid, _n=n):
            if not _runs_today(spec, _n):
                return {}
            ask = prompts.get(_nid)
            try:
                reason = ask(state) if ask else _n["label"]
            except Exception:
                reason = _n["label"]
            return {"board": {_nid: entry("waiting", reason)}}

        def judge(state, _nid=nid, _fn=fn, _n=n):
            if not _runs_today(spec, _n):
                return {}
            reason = ((state.get("board") or {}).get(_nid) or {}).get("reason") or _n["label"]
            answer = interrupt({"reason": short(reason)})
            return _finish(_nid, lambda: _fn(state, answer))

        g.add_node(nid + WAIT, wait, defer=defer)
        g.add_node(nid, judge)
        g.add_edge(nid + WAIT, nid)
        entry_name[nid] = nid + WAIT
    for n in spec["nodes"]:
        nid = n["id"]
        if not preds[nid]:
            g.add_edge(START, entry_name[nid])
        targets = [entry_name[b] for b in succ[nid]]

        def route(state, _nid=nid, _t=tuple(targets)):
            failed = ((state.get("board") or {}).get(_nid) or {}).get("status") == "failed"
            return END if failed or not _t else list(_t)
        g.add_conditional_edges(nid, route, [*targets, END])
    return g


def config(thread: str) -> dict:
    return {"configurable": {"thread_id": str(thread)}}


def run(app, thread: str, inputs: dict | None = None):
    """Start (or continue) the run of `thread`, e.g. today's date."""
    return app.invoke(inputs or {}, config(thread))


def resume(app, thread: str, answer: Any):
    """Hand the session's decision to the node waiting in `thread` (LangGraph's Command(resume=...))."""
    return app.invoke(Command(resume=answer), config(thread))


def pending(spec) -> list[dict]:
    """Waiting nodes of this graph, read the way moni_token reads them (read-only, board channel only)."""
    from .lgread import pending as _pending, read_boards
    s = load_spec(spec)
    return _pending([s], {s["graph_id"]: read_boards(s)})
