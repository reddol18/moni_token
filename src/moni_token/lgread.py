"""Read-only reader of the agreed `board` channel in LangGraph SQLite checkpoints (issue #26, ADR-0014).

What it reads: for each thread, the latest checkpoint in the root namespace, and in it only
`channel_values["board"]`: {node_id: {"status", "at", "reason"}}. Every other channel is dropped right after the
blob is decoded and never leaves this module; the board itself is filtered down to known node ids, a known status,
a parsable time and a reason cut to 40 characters.

How: the standard library's sqlite3 with `?mode=ro` (no write is possible on that connection), plus `ormsgpack`
(installed with langgraph-checkpoint) to decode the blob. Extension types - objects the owner's state may hold -
are never constructed: they decode to an opaque marker. `pickle` blobs are skipped, never loaded. langgraph itself
is not imported here. The SqliteSaver API was not used because its first cursor runs `PRAGMA journal_mode=WAL`,
`CREATE TABLE IF NOT EXISTS` and `ALTER TABLE` (setup) and its serializer rebuilds every object in the state.

Schema checked against langgraph 1.3.3, langgraph-checkpoint 4.3.2 and langgraph-checkpoint-sqlite 3.2.0
(table `checkpoints`: thread_id, checkpoint_ns, checkpoint_id, type, checkpoint).
"""
import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from .lgspec import DAYS, STATUSES, THREAD_RX, fill_command, node_id_ok, short

MAX_THREADS = 400
NEEDED_COLUMNS = {"thread_id", "checkpoint_ns", "checkpoint_id", "type", "checkpoint"}
TESTED = dict(langgraph="1.3.3", checkpoint="4.3.2", checkpoint_sqlite="3.2.0")


class _Opaque:
    """What an extension type (an object in the owner's state) decodes to: nothing."""
    __slots__ = ()


_OPAQUE = _Opaque()


def decoder():
    """ormsgpack's unpackb, or None when the optional langgraph extra is not installed."""
    try:
        import ormsgpack
    except ImportError:
        return None
    return ormsgpack


def _connect_ro(db: Path) -> sqlite3.Connection:
    """Read-only. With no -wal file next to the database (the writer closed and checkpointed), `immutable=1` reads
    the file as it is and SQLite creates no -wal / -shm files beside it; with a -wal file (a writer may be active)
    `mode=ro` reads through it."""
    wal = db.with_name(db.name + "-wal")
    opts = "?mode=ro" if wal.exists() else "?mode=ro&immutable=1"
    con = sqlite3.connect(db.resolve().as_uri() + opts, uri=True)
    con.execute("PRAGMA query_only = ON")
    return con


def _decode_board(typ: str, blob, mp) -> object:
    if blob is None:
        return None
    if typ == "msgpack":
        cp = mp.unpackb(blob, ext_hook=lambda code, data: _OPAQUE, option=mp.OPT_NON_STR_KEYS)
    elif typ == "json":
        cp = json.loads(blob)
    else:                     # "pickle", "bytes", "null", or a future type: not read
        return None
    if not isinstance(cp, dict):
        return None
    cv = cp.get("channel_values")
    board = cv.get("board") if isinstance(cv, dict) else None
    del cp, cv                # nothing but the board leaves this function
    return board


def parse_at(v) -> datetime | None:
    if not isinstance(v, str) or len(v) > 40:
        return None
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        return None
    return d if d.tzinfo else d.astimezone()


def clean_board(board, node_ids: set[str]) -> dict:
    """Only {known node id: {status, at, reason}}; anything else in the board is dropped."""
    out = {}
    if not isinstance(board, dict):
        return out
    for nid, e in board.items():
        if not (isinstance(nid, str) and node_id_ok(nid) and nid in node_ids and isinstance(e, dict)):
            continue
        st = e.get("status")
        if st not in STATUSES:
            continue
        at = parse_at(e.get("at"))
        reason = e.get("reason")
        out[nid] = dict(status=st, at=at.isoformat(timespec="seconds") if at else None,
                        reason=short(reason) if isinstance(reason, str) else "")
    return out


def read_boards(spec: dict, max_threads: int = MAX_THREADS) -> dict:
    """{"state": ok | no_lib | no_file | unreadable | unsupported, "threads": [{"thread", "board"}] (newest first)}."""
    mp = decoder()
    if mp is None:
        return dict(state="no_lib", threads=[])
    db = Path(spec["checkpoint_db"])
    if not db.is_file():
        return dict(state="no_file", threads=[])
    ids = {n["id"] for n in spec["nodes"]}
    try:
        con = _connect_ro(db)
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(checkpoints)")}
            if not NEEDED_COLUMNS <= cols:
                return dict(state="unsupported", threads=[])
            rows = con.execute(
                "SELECT c.thread_id, c.type, c.checkpoint FROM checkpoints c JOIN (SELECT thread_id, "
                "MAX(checkpoint_id) AS m FROM checkpoints WHERE checkpoint_ns = '' GROUP BY thread_id "
                "ORDER BY m DESC LIMIT ?) l ON c.thread_id = l.thread_id AND c.checkpoint_id = l.m "
                "AND c.checkpoint_ns = '' ORDER BY l.m DESC", (max_threads,)).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return dict(state="unreadable", threads=[])
    threads = []
    for thread, typ, blob in rows:
        try:
            board = _decode_board(typ, blob, mp)
        except Exception:     # a blob we cannot decode is skipped, never shown
            board = None
        if isinstance(thread, str) and len(thread) <= 200:
            threads.append(dict(thread=thread, board=clean_board(board, ids)))
    return dict(state="ok", threads=threads)


def thread_day(spec: dict, thread: str) -> date | None:
    if spec["thread"] != "date" or not isinstance(thread, str):
        return None
    try:
        return date.fromisoformat(thread[:10])
    except ValueError:
        return None


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def runs_on(node: dict, d: date) -> bool:
    return not node["days"] or DAYS[d.weekday()] in node["days"]


def _later(a: dict | None, b: dict) -> bool:
    return a is None or (b.get("at") or "") >= (a.get("at") or "")


def week_table(spec: dict, threads: list[dict], week_start: date, today: date) -> dict:
    """Rows are the weekdays any node runs on (all seven when no node has days), columns the nodes.
    Cell state: done | waiting | failed | running (from the board) | scheduled (today or later) | none (an earlier
    day without a record) | na (the node does not run that weekday)."""
    used = {d for n in spec["nodes"] for d in n["days"]}
    if not used or any(not n["days"] for n in spec["nodes"]):
        used = set(DAYS)
    days = [week_start + timedelta(days=i) for i in range(7) if DAYS[i] in used]
    found: dict[tuple[str, str], dict] = {}
    for th in threads:
        tday = thread_day(spec, th["thread"])
        for nid, e in th["board"].items():
            d = tday
            if d is None:
                at = parse_at(e.get("at"))
                d = at.date() if at else None
            if d is None or not week_start <= d < week_start + timedelta(days=7):
                continue
            k = (d.isoformat(), nid)
            if _later(found.get(k), e):
                found[k] = dict(e, thread=th["thread"])
    rows = []
    for d in days:
        cells = []
        for n in spec["nodes"]:
            e = found.get((d.isoformat(), n["id"]))
            if not runs_on(n, d) and not e:
                cells.append(dict(node=n["id"], state="na"))
            elif e:
                cells.append(dict(node=n["id"], state=e["status"], at=e["at"], reason=e["reason"], thread=e["thread"]))
            else:
                cells.append(dict(node=n["id"], state="scheduled" if d >= today else "none"))
        rows.append(dict(day=d.isoformat(), wd=DAYS[d.weekday()], today=d == today, cells=cells))
    return dict(days=[r["day"] for r in rows], rows=rows)


def current(spec: dict, threads: list[dict], today: date) -> tuple[str | None, dict]:
    """The run the global view colours by: today's thread for date threads, else the newest thread.
    Returns (thread id or None, {node_id: cell})."""
    th = None
    if spec["thread"] == "date":
        th = next((t for t in threads if thread_day(spec, t["thread"]) == today), None)
    elif threads:
        th = threads[0]
    out = {}
    for n in spec["nodes"]:
        e = th["board"].get(n["id"]) if th else None
        if e:
            out[n["id"]] = dict(state=e["status"], at=e["at"], reason=e["reason"])
        else:
            out[n["id"]] = dict(state="scheduled" if runs_on(n, today) else "na")
    return (th["thread"] if th else None), out


def pending(specs: list[dict], boards: dict[str, dict]) -> list[dict]:
    """Every waiting node in the latest checkpoint of every thread, oldest first."""
    out = []
    for s in specs:
        labels = {n["id"]: n["label"] for n in s["nodes"]}
        for th in boards.get(s["graph_id"], {}).get("threads", []):
            for nid, e in th["board"].items():
                if e["status"] != "waiting":
                    continue
                out.append(dict(graph=s["graph_id"], title=s["title"], thread=th["thread"]
                                if THREAD_RX.fullmatch(th["thread"]) else "<thread>", node=nid,
                                label=labels[nid], reason=e["reason"], at=e["at"],
                                resume_command=fill_command(s, th["thread"], nid),
                                project=s["owner"].get("project", ""), session=s["owner"].get("session", "")))
    return sorted(out, key=lambda x: (x["at"] or "", x["graph"], x["thread"], x["node"]))


def select(specs: list[dict], project: str = "", session: str = "") -> list[dict]:
    """The project / session filter: a graph matches when its owner does."""
    from .lgspec import same_path
    out = specs
    if project:
        out = [s for s in out if same_path(s["owner"].get("project"), project)]
    if session:
        out = [s for s in out if s["owner"].get("session") == session]
    return out
