"""Read-only reader of the agreed `board` channel in LangGraph SQLite checkpoints (issue #26, ADR-0014).

What it reads: for each thread, the latest checkpoint in the root namespace, and in it only
`channel_values["board"]`: {node_id: {"status", "at", "reason"}}, plus the `board`-channel rows of the `writes`
table still pending on that checkpoint (issue #27: parallel waits). Every other channel is dropped right after the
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
from collections import OrderedDict
from datetime import date, datetime, timedelta
from pathlib import Path

from .lgspec import DAYS, STATUSES, THREAD_RX, fill_command, node_id_ok, short

MAX_THREADS = 400      # the newest threads, always kept
MAX_SCAN = 5000        # threads looked at per read: beyond MAX_THREADS only active ones (waiting/failed/running) stay
CACHE_MAX = 20000      # decoded boards of checkpoint blobs (immutable per checkpoint_id), kept between requests
DONE_LIMIT = 10        # completed id-threads shown per graph unless "show all"
ACTIVE = ("waiting", "failed", "running")
NEEDED_COLUMNS = {"thread_id", "checkpoint_ns", "checkpoint_id", "type", "checkpoint"}
WRITE_COLUMNS = {"thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx", "channel", "type", "value"}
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


def _unpack(typ: str, blob, mp) -> object:
    if blob is None:
        return None
    if typ == "msgpack":
        return mp.unpackb(blob, ext_hook=lambda code, data: _OPAQUE, option=mp.OPT_NON_STR_KEYS)
    if typ == "json":
        return json.loads(blob)
    return None               # "pickle", "bytes", "null", or a future type: not read


def _decode_board(typ: str, blob, mp) -> object:
    cp = _unpack(typ, blob, mp)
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


_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()


def _cached_board(key: tuple, load) -> dict:
    """The cleaned board of one checkpoint blob. A checkpoint_id's blob never changes, so it is decoded once."""
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    board = load()
    _CACHE[key] = board
    while len(_CACHE) > CACHE_MAX:
        _CACHE.popitem(last=False)
    return board


def merge_entries(board: dict, update: dict) -> dict:
    """Pending `board` writes on top of the checkpoint's board, per node the later `at` (ties: the later write)."""
    out = dict(board)
    for nid, e in update.items():
        if (e.get("at") or "") >= ((out.get(nid) or {}).get("at") or ""):
            out[nid] = e
    return out


def is_active(board: dict) -> bool:
    return any(e["status"] in ACTIVE for e in board.values())


def read_boards(spec: dict, max_threads: int | None = None, max_scan: int | None = None) -> dict:
    """{"state": ok | no_lib | no_file | unreadable | unsupported, "threads": [{"thread", "board"}] (newest first),
    "total": threads in the file, "scanned": threads looked at, "omitted": completed threads past max_threads}.

    Per thread: the latest root checkpoint's board plus the `board` writes still pending on it. Pending writes
    matter when nodes wait in parallel: resuming one of them with {interrupt_id: answer} finishes that task, but
    LangGraph keeps its update in the `writes` table (no new checkpoint) until every task of the step is done.

    Read limit: the newest `max_threads` threads are kept; among older threads (up to `max_scan`) the active ones -
    any node waiting, failed or running - are kept too, so a long-lived thread that waits for weeks is never pushed
    out by newer threads. Boards of id-threaded graphs that hold none of the spec's nodes are dropped (another
    graph's thread in a shared checkpoint file, or a thread that has not recorded anything yet)."""
    max_threads = MAX_THREADS if max_threads is None else max_threads
    max_scan = MAX_SCAN if max_scan is None else max_scan
    mp = decoder()
    if mp is None:
        return dict(state="no_lib", threads=[], total=0, scanned=0, omitted=0)
    db = Path(spec["checkpoint_db"])
    if not db.is_file():
        return dict(state="no_file", threads=[], total=0, scanned=0, omitted=0)
    ids = {n["id"] for n in spec["nodes"]}
    ids_key = tuple(sorted(ids))
    dbkey = str(db.resolve())
    try:
        con = _connect_ro(db)
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(checkpoints)")}
            if not NEEDED_COLUMNS <= cols:
                return dict(state="unsupported", threads=[], total=0, scanned=0, omitted=0)
            wcols = {r[1] for r in con.execute("PRAGMA table_info(writes)")}
            total = con.execute("SELECT COUNT(DISTINCT thread_id) FROM checkpoints WHERE checkpoint_ns = ''").fetchone()[0]
            heads = con.execute(
                "SELECT thread_id, MAX(checkpoint_id) AS m FROM checkpoints WHERE checkpoint_ns = '' "
                "GROUP BY thread_id ORDER BY m DESC LIMIT ?", (max_scan,)).fetchall()
            pend: dict[str, list] = {}
            if WRITE_COLUMNS <= wcols:
                for thread, typ, value in con.execute(
                        "SELECT w.thread_id, w.type, w.value FROM writes w JOIN (SELECT thread_id, MAX(checkpoint_id) "
                        "AS m FROM checkpoints WHERE checkpoint_ns = '' GROUP BY thread_id ORDER BY m DESC LIMIT ?) h "
                        "ON w.thread_id = h.thread_id AND w.checkpoint_id = h.m AND w.checkpoint_ns = '' "
                        "WHERE w.channel = 'board' ORDER BY w.thread_id, w.task_id, w.idx", (max_scan,)):
                    pend.setdefault(thread, []).append((typ, value))

            def load(thread, cid):
                row = con.execute("SELECT type, checkpoint FROM checkpoints WHERE thread_id = ? AND checkpoint_ns = '' "
                                  "AND checkpoint_id = ?", (thread, cid)).fetchone()
                try:
                    return clean_board(_decode_board(row[0], row[1], mp) if row else None, ids)
                except Exception:   # a blob we cannot decode is skipped, never shown
                    return {}
            boards = []
            for thread, cid in heads:
                if not (isinstance(thread, str) and len(thread) <= 200):
                    continue
                board = _cached_board((dbkey, thread, cid, ids_key), lambda: load(thread, cid))
                for typ, value in pend.get(thread, ()):
                    try:
                        board = merge_entries(board, clean_board(_unpack(typ, value, mp), ids))
                    except Exception:
                        continue
                boards.append((thread, board))
        finally:
            con.close()
    except sqlite3.Error:
        return dict(state="unreadable", threads=[], total=0, scanned=0, omitted=0)
    threads, omitted = [], 0
    for i, (thread, board) in enumerate(boards):
        if spec["thread"] == "id" and not board:
            continue
        if i < max_threads or is_active(board):
            threads.append(dict(thread=thread, board=board))
        else:
            omitted += 1
    return dict(state="ok", threads=threads, total=total, scanned=len(heads), omitted=omitted)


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


def _summary(board: dict) -> str:
    sts = {e["status"] for e in board.values()}
    return next((s for s in ("failed", "waiting", "running") if s in sts), "done")


def thread_rows(spec: dict, threads: list[dict], done_limit: int | None = None, show_all: bool = False) -> dict:
    """The view of an id-threaded graph (issue #27): rows are threads, columns the nodes.
    Active threads (any node waiting / failed / running) come first, whatever day they were recorded, most recently
    updated first; then completed threads, newest first, at most `done_limit` unless `show_all`.
    Cell state: the board's status, or `scheduled` (not reached yet) in an active thread, `none` in a completed one."""
    done_limit = DONE_LIMIT if done_limit is None else done_limit
    active, done = [], []
    for th in threads:
        b = th["board"]
        if not b:
            continue
        on = is_active(b)
        cells = []
        for n in spec["nodes"]:
            e = b.get(n["id"])
            cells.append(dict(node=n["id"], state=e["status"], at=e["at"], reason=e["reason"]) if e
                         else dict(node=n["id"], state="scheduled" if on else "none"))
        ats = [e["at"] for e in b.values() if e.get("at")]
        waits = [e["at"] for e in b.values() if e["status"] == "waiting" and e.get("at")]
        row = dict(thread=th["thread"], state=_summary(b), last=max(ats) if ats else None,
                   since=min(waits) if waits else None, cells=cells)
        (active if on else done).append(row)
    key = lambda r: r["last"] or ""
    active.sort(key=key, reverse=True)
    done.sort(key=key, reverse=True)
    shown = done if show_all else done[:done_limit]
    return dict(active=active, done=shown, done_total=len(done), done_hidden=len(done) - len(shown))


def id_current(spec: dict, threads: list[dict]) -> dict:
    """How the global view colours an id-threaded graph (issue #27, ADR-0014 addendum). Per node: `failed` if any
    active thread failed there, else `waiting` if any active thread waits there, else `running` if any runs there -
    with the number of such threads; otherwise the newest thread's record; otherwise `scheduled`."""
    act = [t for t in threads if t["board"] and is_active(t["board"])]
    newest = next((t for t in threads if t["board"]), None)
    out = {}
    for n in spec["nodes"]:
        hits = {s: [t["board"][n["id"]] for t in act if (t["board"].get(n["id"]) or {}).get("status") == s]
                for s in ACTIVE}
        st = next((s for s in ("failed", "waiting", "running") if hits[s]), None)
        if st:
            e = max(hits[st], key=lambda x: x.get("at") or "")
            out[n["id"]] = dict(state=st, at=e["at"], reason=e["reason"], count=len(hits[st]))
        elif newest and n["id"] in newest["board"]:
            e = newest["board"][n["id"]]
            out[n["id"]] = dict(state=e["status"], at=e["at"], reason=e["reason"])
        else:
            out[n["id"]] = dict(state="scheduled")
    return out


def current(spec: dict, threads: list[dict], today: date) -> tuple[str | None, dict]:
    """The run the global view colours by: today's thread for date threads; for id threads see `id_current`
    (the returned thread is then the newest one). Returns (thread id or None, {node_id: cell})."""
    if spec["thread"] == "id":
        newest = next((t["thread"] for t in threads if t["board"]), None)
        return newest, id_current(spec, threads)
    th = next((t for t in threads if thread_day(spec, t["thread"]) == today), None)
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
