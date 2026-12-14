"""The owner's prompt log (issue #23, ADR-0015): an append-only record of what the human typed into Claude Code and
of the texts Claude Code itself already wrote about each session (titles, compaction summaries, PR links).

Opt-in (`[prompt_log] enabled = true`); while off nothing is read and no file is created. This is the one place
moni_token stores message text, by the owner's decision of 2026-12-13 (CLAUDE.md rule 1 exception, ADR-0015):
  - stored: human-typed prompts (`type: user` lines whose `origin.kind` is `human`, in the main session file),
    `ai-title` / `custom-title` (each distinct value of a session once: the history, never overwritten),
    compaction summaries (`isCompactSummary`) and `pr-link` URLs; slash commands the human typed, as "/name args"
    only (source `slash_command`, owner's decision 2026-12-14);
  - never stored: tool results, system reminders, hook output, slash-command output (`<local-command-stdout>`) and
    skill bodies the harness injects, the rest of a slash-command wrapper, `!` shell
    input/output, task notifications, messages from other sessions (`origin.kind` peer, coordinator, ...),
    subagent and sidechain lines (prompts Claude wrote for its agents), assistant answers, tool inputs, file contents.
Known secret shapes are masked before anything is written (`redact`), and the masked counts are kept per entry.

The log lives in its own SQLite file (`~/.moni_token/promptlog.db`) and is append-only: rows are only inserted (a
trigger refuses UPDATE), a re-read inserts nothing twice (the line's uuid, or a stable key for titles and PR links),
and the rows outlive the JSONL files Claude Code deletes. Rows go away only by an explicit delete (CLI or the page's
token-protected POST), which leaves a tombstone with the key only, so a later re-read does not bring them back.

Each prompt is linked to moni_token's own numbers (calls, tokens, list-price USD, tool calls, duration) up to the
next prompt of the same session, read from usage.db. Nothing here calls an LLM or the network; the optional copy
into Mnemento goes through its deterministic series API in Mnemento's own interpreter (`mnemento_writer.py`).
"""
import hashlib
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .parser import ts_to_ms
from .redact import redact

KINDS = ("prompt", "compact_summary", "ai_title", "custom_title", "pr_link")
ROW_KINDS = ("prompt", "compact_summary")        # one timeline row each; titles and PR links belong to the session
SOURCES = ("typed", "queued", "suggestion_accepted")
SLASH_SOURCE = "slash_command"                   # a slash command the human typed: "/name args" only
EXTRACT_VERSION = 2                              # 2: slash commands are kept; a higher version re-reads every file once
MNEMENTO_TYPE = "cc_prompt_log"
MNEMENTO_MAX_ROWS = 2000                         # per batch; the rest goes in the next run
FINAL_AFTER_MS = 3_600_000                       # a prompt's numbers freeze an hour after the next prompt
IDLE_FINAL_MS = 24 * 3_600_000                   # ... or a day after the session's last call when it was the last
SCHEMA_VERSION = 1
# a human-origin line that starts with one of these is a wrapper Claude Code wrote around a command, not a prompt
WRAPPER_TAGS = {"command-name", "command-message", "command-args", "command-contents", "local-command-stdout",
                "local-command-stderr", "local-command-caveat", "bash-input", "bash-stdout", "bash-stderr",
                "system-reminder", "task-notification", "user-prompt-submit-hook", "fork-boilerplate",
                "user-memory-input", "teammate-message", "channel-message"}
TAG_RX = re.compile(r"^\s*<([a-z][a-z0-9_-]{0,40})[\s>/]")
CMD_NAME_RX = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.S)
CMD_ARGS_RX = re.compile(r"<command-args>(.*?)</command-args>", re.S)
CMD_NAME_OK = re.compile(r"/?[A-Za-z0-9][\w:.\-]{0,100}")
TS_RX = re.compile(rb'"timestamp"\s*:\s*"([0-9T:.+\-Z]{10,40})"')
WANTED = (b'"user"', b'"ai-title"', b'"custom-title"', b'"pr-link"')

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY,
    uuid TEXT NOT NULL UNIQUE,     -- the log line's uuid; titles and PR links: kind:session:hash of the value
    session_id TEXT,
    project_dir TEXT NOT NULL,     -- ~/.claude/projects/<folder>
    project TEXT,                  -- last folder name of the line's cwd (as read; shown via session_project)
    ts TEXT NOT NULL,              -- ISO-8601 UTC as logged (titles: the last timestamp before the title line)
    ts_ms INTEGER NOT NULL,
    kind TEXT NOT NULL,            -- prompt | compact_summary | ai_title | custom_title | pr_link
    source TEXT,                   -- prompts: typed | queued | suggestion_accepted | unknown
    text TEXT NOT NULL,            -- after secret masking; no length cap (owner's decision 2026-12-13)
    orig_len INTEGER NOT NULL,     -- characters before masking
    images INTEGER NOT NULL DEFAULT 0,
    redacted INTEGER NOT NULL DEFAULT 0,
    redactions TEXT,               -- {"kind": count} of masked secrets, or NULL
    meta TEXT,                     -- pr_link: {"repo": ..., "number": ...}
    added_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS entries_session ON entries(session_id, ts_ms);
CREATE INDEX IF NOT EXISTS entries_ts ON entries(ts_ms);
CREATE INDEX IF NOT EXISTS entries_kind ON entries(kind, ts_ms);
CREATE TRIGGER IF NOT EXISTS entries_append_only BEFORE UPDATE ON entries
BEGIN SELECT RAISE(ABORT, 'promptlog entries are append-only'); END;
-- moni_token's numbers from this prompt up to the next prompt of the session (usage.db), frozen once final
CREATE TABLE IF NOT EXISTS stats (
    uuid TEXT PRIMARY KEY,
    calls INTEGER NOT NULL, tokens INTEGER NOT NULL, usd REAL NOT NULL, tools INTEGER NOT NULL,
    dur_ms INTEGER NOT NULL, until_ms INTEGER, final INTEGER NOT NULL, computed_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime REAL NOT NULL, offset INTEGER NOT NULL,
    last_ts TEXT, project TEXT
);
-- explicit deletions: the key only, so a re-read does not bring the entry back
CREATE TABLE IF NOT EXISTS deleted (uuid TEXT PRIMARY KEY, deleted_ms INTEGER NOT NULL);
-- entries already copied into Mnemento, and the batch that holds them
CREATE TABLE IF NOT EXISTS mnemento_sync (uuid TEXT PRIMARY KEY, batch_id TEXT NOT NULL, synced_ms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
-- one project name per session: the last folder name of the first cwd in the main session file (owner's decision
-- 2026-12-14). entries stay append-only; every read shows this name (PROJ) and falls back to the row's own.
-- via: 'file' = from <session>.jsonl itself (wins), 'line' = the session id met in another file's lines
CREATE TABLE IF NOT EXISTS session_project (session_id TEXT PRIMARY KEY, project TEXT NOT NULL, via TEXT NOT NULL);
"""
# the project name shown and filtered on, for a row of `entries e`
PROJ = ("COALESCE((SELECT sp.project FROM session_project sp WHERE sp.session_id = e.session_id), e.project, "
        "e.project_dir)")
FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(text, content='entries', content_rowid='id',
                                                         tokenize='trigram');
CREATE TRIGGER IF NOT EXISTS entries_fts_ai AFTER INSERT ON entries
BEGIN INSERT INTO entries_fts(rowid, text) VALUES (new.id, new.text); END;
CREATE TRIGGER IF NOT EXISTS entries_fts_ad AFTER DELETE ON entries
BEGIN INSERT INTO entries_fts(entries_fts, rowid, text) VALUES ('delete', old.id, old.text); END;
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = path or config.promptlog_db_path()
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    try:   # FTS5 with the trigram tokenizer (SQLite >= 3.34): substring search that also works for Korean
        con.executescript(FTS)
    except sqlite3.OperationalError:
        pass   # search falls back to LIKE
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    con.commit()
    return con


def has_fts(con: sqlite3.Connection) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE name='entries_fts'").fetchone() is not None


# --- what to keep from one log line (pure) --------------------------------------------------------------------------

def _h(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def _text_of(content) -> tuple[str | None, int]:
    if isinstance(content, str):
        return content, 0
    if isinstance(content, list):
        texts = [b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text"
                 and isinstance(b.get("text"), str)]
        return "\n".join(texts), sum(1 for b in content if isinstance(b, dict) and b.get("type") == "image")
    return None, 0


def slash_text(text: str) -> str | None:
    """The wrapper Claude Code writes when the human types a slash command (`<command-message>`/`<command-name>`/
    `<command-args>`) -> "/name args". Only the name and the arguments are taken: the command's output, a skill body
    or anything else in the line is dropped. None when the text is not such a wrapper."""
    m = TAG_RX.match(text)
    if not m or m.group(1) not in ("command-name", "command-message"):
        return None
    n = CMD_NAME_RX.search(text)
    if not n or not CMD_NAME_OK.fullmatch(n.group(1)):
        return None
    name = n.group(1) if n.group(1).startswith("/") else "/" + n.group(1)
    a = CMD_ARGS_RX.search(text)
    args = a.group(1).strip() if a else ""
    return f"{name} {args}" if args else name


def extract(d) -> dict | None:
    """One parsed log line -> the entry to store, or None. Only lines of the main session file reach here."""
    if not isinstance(d, dict) or d.get("isSidechain") or d.get("agentId"):
        return None
    t = d.get("type")
    sid = d.get("sessionId") if isinstance(d.get("sessionId"), str) else None
    if t == "user":
        msg = d.get("message") if isinstance(d.get("message"), dict) else {}
        content = msg.get("content")
        if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        if "toolUseResult" in d or "sourceToolUseID" in d:
            return None
        text, imgs = _text_of(content)
        if text is None or not isinstance(d.get("uuid"), str) or not isinstance(d.get("timestamp"), str):
            return None
        if d.get("isCompactSummary"):
            kind, source = "compact_summary", None
        else:
            if d.get("isMeta") or d.get("isVisibleInTranscriptOnly"):
                return None
            if "origin" in d:   # Claude Code 2.1+: who started the turn
                o = d.get("origin")
                if not (isinstance(o, dict) and o.get("kind") == "human"):
                    return None
            elif text.lstrip().startswith("[Request interrupted"):
                return None
            kind = "prompt"
            slash = slash_text(text)
            if slash is not None:   # owner's decision 2026-12-14: the typed command and its arguments, nothing else
                text, imgs, source = slash, 0, SLASH_SOURCE
            else:
                m = TAG_RX.match(text)
                if m and m.group(1) in WRAPPER_TAGS:
                    return None
                if not text.strip() and not imgs:
                    return None
                source = d.get("promptSource") if d.get("promptSource") in SOURCES else "unknown"
        cwd = d.get("cwd") if isinstance(d.get("cwd"), str) else None
        return dict(uuid=d["uuid"], session_id=sid, ts=d["timestamp"], kind=kind, source=source, text=text,
                    images=imgs, cwd=cwd, meta=None)
    if t in ("ai-title", "custom-title"):
        v = d.get("aiTitle" if t == "ai-title" else "customTitle")
        if not isinstance(v, str) or not v.strip() or not sid:
            return None
        kind = t.replace("-", "_")
        return dict(uuid=f"{kind}:{sid}:{_h(v)}", session_id=sid, ts=None, kind=kind, source=None, text=v, images=0,
                    cwd=None, meta=None)
    if t == "pr-link":
        url = d.get("prUrl")
        if not isinstance(url, str) or not re.fullmatch(r"https://[^\s\"'<>]{4,500}", url) or not sid:
            return None
        meta = dict(repo=d.get("prRepository") if isinstance(d.get("prRepository"), str) else None,
                    number=d.get("prNumber") if isinstance(d.get("prNumber"), int) else None)
        ts = d.get("timestamp") if isinstance(d.get("timestamp"), str) else None
        return dict(uuid=f"pr_link:{sid}:{_h(url)}", session_id=sid, ts=ts, kind="pr_link", source=None, text=url,
                    images=0, cwd=None, meta=meta)
    return None


# --- collection -----------------------------------------------------------------------------------------------------

@dataclass
class CollectStats:
    files_seen: int = 0
    files_read: int = 0
    lines: int = 0
    new: dict = field(default_factory=dict)          # kind -> rows inserted
    duplicates: int = 0
    skipped_deleted: int = 0
    redactions: dict = field(default_factory=dict)   # kind of secret -> count masked in the new rows


def session_files(projects: Path) -> list[Path]:
    """Main session files only (`<project>/<session>.jsonl`): subagent and workflow logs are never read."""
    try:
        files = [p for p in projects.glob("*/*.jsonl") if p.is_file()]
    except OSError:
        return []
    return sorted(files, key=lambda p: (p.stat().st_mtime, str(p)))


def _project_of(cwd: str | None) -> str | None:
    return re.split(r"[\\/]", cwd.rstrip("\\/"))[-1] if cwd else None


CWD_RX = re.compile(rb'"cwd"\s*:\s*("(?:[^"\\]|\\.)*")')
FIRST_CWD_LINES = 500


def first_project(path: Path) -> str | None:
    """Last folder name of the first cwd in a session file (read-only; stops at the first line that has one, and
    after FIRST_CWD_LINES lines without one)."""
    with open(path, "rb") as fh:
        for i, raw in enumerate(fh):
            if i >= FIRST_CWD_LINES:
                return None
            if not raw.endswith(b"\n"):
                return None
            m = CWD_RX.search(raw)
            if m:
                try:
                    cwd = json.loads(m.group(1))
                except ValueError:
                    continue
                if isinstance(cwd, str) and cwd.strip():
                    return _project_of(cwd)
    return None


def _set_session_project(con, sid: str | None, project: str | None, via: str) -> None:
    if not sid or not project:
        return
    if via == "file":
        con.execute("INSERT INTO session_project VALUES (?,?,'file') ON CONFLICT(session_id) DO UPDATE SET "
                    "project = excluded.project, via = 'file' WHERE session_project.via != 'file'", (sid, project))
    else:
        con.execute("INSERT OR IGNORE INTO session_project VALUES (?,?,'line')", (sid, project))


def _rescan_if_needed(con: sqlite3.Connection) -> None:
    """When what is kept from a line changes (EXTRACT_VERSION), read every file again from the start once. The keys
    make it safe: nothing is inserted twice and tombstones keep deleted entries out."""
    if (load_meta(con, "extract_version") or 1) < EXTRACT_VERSION:
        con.execute("DELETE FROM files")
        _save_meta(con, "extract_version", EXTRACT_VERSION)


def backfill_session_projects(con: sqlite3.Connection) -> int:
    """Sessions with entries but no session_project row whose file is gone: the project of their earliest entry."""
    n = 0
    for sid, proj in con.execute(
            "SELECT e.session_id, e.project FROM entries e WHERE e.session_id IS NOT NULL AND e.project IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM session_project sp WHERE sp.session_id = e.session_id) "
            "AND e.ts_ms = (SELECT MIN(x.ts_ms) FROM entries x WHERE x.session_id = e.session_id "
            "AND x.project IS NOT NULL) GROUP BY e.session_id").fetchall():
        _set_session_project(con, sid, proj, "line")
        n += 1
    con.commit()
    return n


def collect(con: sqlite3.Connection, projects: Path, now_ms: int) -> CollectStats:
    stats = CollectStats()
    if not projects.is_dir():
        return stats
    _rescan_if_needed(con)
    for path in session_files(projects):
        stats.files_seen += 1
        try:
            collect_file(con, path, projects, now_ms, stats)
        except OSError:
            continue   # vanished or locked: next run
        con.commit()
    backfill_session_projects(con)
    return stats


def collect_file(con: sqlite3.Connection, path: Path, projects: Path, now_ms: int, stats: CollectStats) -> None:
    st = path.stat()
    key = str(path)
    # the session's project name: first cwd of its own file, settled once (also for files already read)
    sid_file = path.stem
    sp = con.execute("SELECT project, via FROM session_project WHERE session_id = ?", (sid_file,)).fetchone()
    file_project = sp[0] if sp and sp[1] == "file" else first_project(path)
    _set_session_project(con, sid_file, file_project, "file")
    row = con.execute("SELECT size, mtime, offset, last_ts, project FROM files WHERE path=?", (key,)).fetchone()
    offset, last_ts, project = 0, None, None
    if row:
        if st.st_size == row[0] and st.st_mtime == row[1]:
            return
        offset, last_ts, project = row[2], row[3], row[4]
        if st.st_size < offset:   # replaced or truncated: read again (keys make it safe)
            offset = 0
    project_dir = path.relative_to(projects).parts[0]
    stats.files_read += 1
    fallback_ts = datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="milliseconds")
    with open(path, "rb") as fh:   # read-only, never modified
        fh.seek(offset)
        for raw in fh:
            if not raw.endswith(b"\n"):   # a line being written: next run
                break
            offset += len(raw)
            stats.lines += 1
            if not any(w in raw for w in WANTED):   # most lines: only follow the clock for title timestamps
                m = TS_RX.search(raw)
                if m:
                    last_ts = m.group(1).decode("ascii")
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            e = extract(d)
            if isinstance(d.get("cwd"), str):
                project = _project_of(d["cwd"]) or project
            if e is not None:
                if e["session_id"] != sid_file:   # a session id met in another session's file
                    _set_session_project(con, e["session_id"], file_project, "line")
                _store(con, e, project_dir, project, last_ts or fallback_ts, now_ms, stats)
            if isinstance(d.get("timestamp"), str):
                last_ts = d["timestamp"]
    con.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?)",
                (key, st.st_size, st.st_mtime, offset, last_ts, project))


def _store(con, e: dict, project_dir: str, project: str | None, ts_fallback: str, now_ms: int,
           stats: CollectStats) -> None:
    if con.execute("SELECT 1 FROM entries WHERE uuid=?", (e["uuid"],)).fetchone():
        stats.duplicates += 1
        return
    if con.execute("SELECT 1 FROM deleted WHERE uuid=?", (e["uuid"],)).fetchone():
        stats.skipped_deleted += 1
        return
    ts = e["ts"] or ts_fallback
    try:
        ts_ms = ts_to_ms(ts)
    except ValueError:
        return
    text, counts = redact(e["text"])
    n = sum(counts.values())
    con.execute("INSERT OR IGNORE INTO entries (uuid, session_id, project_dir, project, ts, ts_ms, kind, source, text, "
                "orig_len, images, redacted, redactions, meta, added_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (e["uuid"], e["session_id"], project_dir, _project_of(e.get("cwd")) or project, ts, ts_ms, e["kind"],
                 e["source"], text, len(e["text"]), e["images"], n, json.dumps(counts, sort_keys=True) if n else None,
                 json.dumps(e["meta"]) if e.get("meta") else None, now_ms))
    stats.new[e["kind"]] = stats.new.get(e["kind"], 0) + 1
    for k, v in counts.items():
        stats.redactions[k] = stats.redactions.get(k, 0) + v


# --- linkage to moni_token's numbers --------------------------------------------------------------------------------

def refresh_stats(con: sqlite3.Connection, ucon: sqlite3.Connection | None, now_ms: int) -> int:
    """Calls, tokens, USD, tool calls and duration from each prompt to the next prompt of its session, read from
    usage.db. Recomputed until final; a recount that finds fewer calls (usage.db was rebuilt from fewer logs) never
    overwrites the stored numbers. Returns the number of rows written."""
    if ucon is None:
        return 0
    from .units import call_usd
    try:
        ucon.execute("SELECT 1 FROM calls LIMIT 1")
    except sqlite3.Error:
        return 0
    todo = con.execute("SELECT e.uuid, e.session_id, e.ts_ms FROM entries e LEFT JOIN stats s ON s.uuid = e.uuid "
                       "WHERE e.kind = 'prompt' AND (s.uuid IS NULL OR s.final = 0)").fetchall()
    n = 0
    for uuid, sid, t in todo:
        (nxt,) = con.execute("SELECT MIN(ts_ms) FROM entries WHERE kind = 'prompt' AND session_id IS ? AND ts_ms > ?",
                             (sid, t)).fetchone()
        end = nxt if nxt is not None else 1 << 62
        rows = ucon.execute("SELECT model, input, output, cache_read, cache_5m, cache_1h, web_search_n, ts_ms "
                            "FROM calls WHERE session_id = ? AND ts_ms >= ? AND ts_ms < ?", (sid, t, end)).fetchall()
        (tools,) = ucon.execute("SELECT COUNT(*) FROM call_tools ct JOIN calls c ON c.msg_id = ct.msg_id "
                                "WHERE c.session_id = ? AND c.ts_ms >= ? AND c.ts_ms < ?", (sid, t, end)).fetchone()
        tokens = sum(r[1] + r[2] + r[3] + r[4] + r[5] for r in rows)
        usd = sum(call_usd(*r[:7]) for r in rows)
        last = max((r[7] for r in rows), default=t)
        final = int((nxt is not None and now_ms - nxt > FINAL_AFTER_MS)
                    or (nxt is None and now_ms - last > IDLE_FINAL_MS))
        old = con.execute("SELECT calls FROM stats WHERE uuid = ?", (uuid,)).fetchone()
        if old and old[0] > len(rows):
            if final:
                con.execute("UPDATE stats SET final = 1 WHERE uuid = ?", (uuid,))
            continue
        con.execute("INSERT OR REPLACE INTO stats VALUES (?,?,?,?,?,?,?,?,?)",
                    (uuid, len(rows), tokens, round(usd, 6), tools, last - t, nxt, final, now_ms))
        n += 1
    con.commit()
    return n


# --- deletion (explicit user action only) ---------------------------------------------------------------------------

def delete(con: sqlite3.Connection, uuids=(), session: str | None = None, now_ms: int = 0) -> int:
    """Remove entries by key, or a whole session. Leaves a tombstone (the key only). Returns the rows removed.
    A copy already written to Mnemento stays there (revert its batch in Mnemento to remove it)."""
    keys = [u for u in uuids if isinstance(u, str) and u]
    if session:
        keys += [u for (u,) in con.execute("SELECT uuid FROM entries WHERE session_id = ?", (session,))]
    keys = list(dict.fromkeys(keys))
    n = 0
    for u in keys:
        cur = con.execute("DELETE FROM entries WHERE uuid = ?", (u,))
        if cur.rowcount:
            n += cur.rowcount
            con.execute("INSERT OR IGNORE INTO deleted VALUES (?, ?)", (u, now_ms))
            con.execute("DELETE FROM stats WHERE uuid = ?", (u,))
    con.commit()
    return n


# --- reading back ---------------------------------------------------------------------------------------------------

def counts(con: sqlite3.Connection) -> dict:
    by = {k: n for k, n in con.execute("SELECT kind, COUNT(*) FROM entries GROUP BY kind")}
    red = {}
    for (r,) in con.execute("SELECT redactions FROM entries WHERE redactions IS NOT NULL"):
        for k, v in json.loads(r).items():
            red[k] = red.get(k, 0) + v
    (sessions,) = con.execute("SELECT COUNT(DISTINCT session_id) FROM entries").fetchone()
    (dels,) = con.execute("SELECT COUNT(*) FROM deleted").fetchone()
    (synced,) = con.execute("SELECT COUNT(*) FROM mnemento_sync").fetchone()
    return dict(kinds=by, total=sum(by.values()), sessions=sessions, redactions=red, deleted=dels, synced=synced)


def projects(con: sqlite3.Connection) -> list[tuple[str, int]]:
    return con.execute(f"SELECT {PROJ} p, COUNT(*) FROM entries e WHERE e.kind = 'prompt' "
                       "GROUP BY p ORDER BY MAX(e.ts_ms) DESC").fetchall()


def _like(s: str) -> str:
    return "%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def where(con: sqlite3.Connection, project: str | None = None, since_ms: int | None = None,
          until_ms: int | None = None, q: str | None = None, kinds=ROW_KINDS) -> tuple[str, list]:
    """SQL condition over `entries e` for the page's and the CLI's filters. Search: FTS5 trigram for terms of three
    characters or more (substring, case-insensitive), LIKE for shorter ones; all terms must match."""
    cond, args = [f"e.kind IN ({','.join('?' * len(kinds))})"], list(kinds)
    if project:
        cond.append(f"{PROJ} = ?")
        args.append(project)
    if since_ms is not None:
        cond.append("e.ts_ms >= ?")
        args.append(since_ms)
    if until_ms is not None:
        cond.append("e.ts_ms < ?")
        args.append(until_ms)
    terms = [x for x in (q or "").split() if x][:12]
    fts = has_fts(con)
    for term in terms:
        if fts and len(term) >= 3:
            cond.append("e.id IN (SELECT rowid FROM entries_fts WHERE entries_fts MATCH ?)")
            args.append('"' + term.replace('"', '""') + '"')
        else:
            cond.append("e.text LIKE ? ESCAPE '\\'")
            args.append(_like(term))
    return " AND ".join(cond), args


NAMES = ["id", "uuid", "session_id", "project_dir", "project", "ts_ms", "kind", "source", "text", "orig_len",
         "images", "redacted", "calls", "tokens", "usd", "tools", "dur_ms", "final"]
COLS = ", ".join(PROJ if n == "project" else f"{'s' if n in ('calls', 'tokens', 'usd', 'tools', 'dur_ms', 'final') else 'e'}.{n}"
                 for n in NAMES)


def rows(con: sqlite3.Connection, cond: str, args: list, limit: int = 200, offset: int = 0,
         order: str = "e.ts_ms DESC") -> list[dict]:
    sql = (f"SELECT {COLS} FROM entries e LEFT JOIN stats s ON s.uuid = e.uuid WHERE {cond} ORDER BY {order} "
           f"LIMIT ? OFFSET ?")
    return [dict(zip(NAMES, r)) for r in con.execute(sql, [*args, int(limit), int(offset)])]


def total(con: sqlite3.Connection, cond: str, args: list) -> int:
    return con.execute(f"SELECT COUNT(*) FROM entries e WHERE {cond}", args).fetchone()[0]


def sessions_meta(con: sqlite3.Connection, ids) -> dict:
    """Titles (history, oldest first), PR links and the latest title of each session."""
    ids = [i for i in dict.fromkeys(ids) if i]
    out = {i: dict(titles=[], prs=[], title=None) for i in ids}
    for chunk in (ids[i:i + 500] for i in range(0, len(ids), 500)):
        for sid, kind, text, ts_ms, meta in con.execute(
                f"SELECT session_id, kind, text, ts_ms, meta FROM entries WHERE kind IN ('ai_title', 'custom_title', "
                f"'pr_link') AND session_id IN ({','.join('?' * len(chunk))}) ORDER BY ts_ms, id", chunk):
            m = out[sid]
            if kind == "pr_link":
                m["prs"].append(dict(url=text, ts_ms=ts_ms, **(json.loads(meta) if meta else {})))
            else:
                m["titles"].append(dict(kind=kind, text=text, ts_ms=ts_ms))
    for m in out.values():   # a title the user set wins over Claude Code's
        custom = [x for x in m["titles"] if x["kind"] == "custom_title"]
        m["title"] = (custom or m["titles"] or [None])[-1]
    return out


def per_day(con: sqlite3.Connection, cond: str, args: list) -> list[tuple[str, int]]:
    days: dict[str, int] = {}
    for (t,) in con.execute(f"SELECT e.ts_ms FROM entries e WHERE {cond} AND e.kind = 'prompt'", args):
        d = datetime.fromtimestamp(t / 1000).strftime("%Y-%m-%d")
        days[d] = days.get(d, 0) + 1
    return sorted(days.items())


def commits_by_day(ucon: sqlite3.Connection | None, project_names) -> dict:
    """{(project, day): commits} from what gh-traffic already stored (issue #21): a repo counts for a project when its
    name equals the project's folder name. No network call."""
    if ucon is None:
        return {}
    names = {p.lower(): p for p in project_names if p}
    out = {}
    try:
        for day, repo, n in ucon.execute("SELECT day, repo, commits FROM gh_commits"):
            p = names.get(repo.split("/")[-1].lower())
            if p:
                out[(p, day)] = out.get((p, day), 0) + n
    except sqlite3.Error:
        return {}
    return out


# --- Mnemento copy (optional) ---------------------------------------------------------------------------------------

def resolve_mnemento_db(p) -> str:
    return p.mnemento_db or os.environ.get("MNEMENTO_DB", "")


def mnemento_rows(con: sqlite3.Connection, limit: int = MNEMENTO_MAX_ROWS) -> list[tuple[str, dict]]:
    """Entries not yet in Mnemento, oldest first. A prompt waits until its numbers are final, so every point is
    written once and never updated (each batch stays revertible on its own)."""
    out = []
    for r in con.execute(
            f"SELECT e.uuid, e.ts_ms, e.session_id, {PROJ}, e.kind, e.source, e.text, "
            "e.orig_len, e.redacted, s.tokens, s.tools, s.dur_ms, s.final FROM entries e "
            "LEFT JOIN stats s ON s.uuid = e.uuid LEFT JOIN mnemento_sync m ON m.uuid = e.uuid "
            "WHERE m.uuid IS NULL AND (e.kind != 'prompt' OR s.final = 1) "
            # the per-session project name must be known first: a point is written once and never updated
            "AND (e.session_id IS NULL OR e.project IS NULL "
            "OR EXISTS (SELECT 1 FROM session_project sp WHERE sp.session_id = e.session_id)) "
            "ORDER BY e.ts_ms, e.id LIMIT ?", (limit,)):
        uuid, ts_ms, sid, proj, kind, source, text, chars, red, tokens, tools, dur, _ = r
        row = dict(entry_id=uuid,
                   at=datetime.fromtimestamp(ts_ms / 1000, timezone.utc).isoformat(timespec="milliseconds"),
                   session_id=sid, project=proj, kind=kind, source=source, text=text, chars=chars, redacted=red,
                   tokens=tokens, tool_calls=tools, duration_s=round(dur / 1000) if dur is not None else None)
        out.append((uuid, {k: v for k, v in row.items() if v is not None}))
    return out


def _save_meta(con, k: str, v) -> None:
    con.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (k, json.dumps(v)))
    con.commit()


def load_meta(con, k: str):
    r = con.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
    try:
        return json.loads(r[0]) if r else None
    except ValueError:
        return None


def mnemento_due(con, p, now_ms: int) -> bool:
    last = load_meta(con, "mnemento_last") or {}
    return now_ms - int(last.get("at_ms") or 0) >= p.mnemento_every_min * 60_000


def sync_mnemento(con: sqlite3.Connection, p, now_ms: int, writer_run=None) -> dict:
    """One batch into Mnemento, or a reason it was skipped. Never raises and never touches the local rows: the local
    DB is the source of truth. Skips without starting any process when Mnemento is not set up or the type is not
    registered (registering it needs the owner's approval)."""
    from . import gh_traffic
    res = _sync(con, p, now_ms, writer_run, gh_traffic)
    _save_meta(con, "mnemento_last", dict(at_ms=now_ms, **{k: v for k, v in res.items() if k != "detail"}))
    return res


def _sync(con, p, now_ms, writer_run, gh_traffic) -> dict:
    if not p.mnemento:
        return dict(ok=False, code="Disabled")
    db = resolve_mnemento_db(p)
    if not db:
        return dict(ok=False, code="NoDb")
    if not Path(db).is_file():
        return dict(ok=False, code="DbNotFound")
    try:
        state = gh_traffic.registered_types(db, (MNEMENTO_TYPE,))[MNEMENTO_TYPE]
    except sqlite3.Error:
        return dict(ok=False, code="DbUnreadable")
    if state != "ok":
        return dict(ok=False, code="NotRegistered" if state == "missing" else "NotSeries")
    pending = mnemento_rows(con)
    if not pending:
        return dict(ok=True, code="Nothing", inserted=0, rows=0)
    python = gh_traffic.resolve_mnemento_python(p)
    if not python:
        return dict(ok=False, code="MnementoNotInstalled")
    try:
        out = gh_traffic.run_writer(python, dict(mode="write", db=db, by="moni_token", source="moni_token prompt-log",
                                                 batches=[dict(type=MNEMENTO_TYPE, rows=[r for _, r in pending])]),
                                    writer_run)
    except Exception:
        return dict(ok=False, code="WriterError")
    if not out.get("ok"):
        return dict(ok=False, code=str(out.get("code") or "WriterError"), detail=out.get("detail"))
    r = (out.get("results") or [{}])[0]
    batch = r.get("batch_id") or "unchanged"
    con.executemany("INSERT OR IGNORE INTO mnemento_sync VALUES (?,?,?)", [(u, batch, now_ms) for u, _ in pending])
    con.commit()
    return dict(ok=True, code="Written", rows=len(pending), inserted=r.get("inserted", 0),
                unchanged=r.get("unchanged", 0), batch_id=r.get("batch_id"))


def mnemento_status_line(con) -> str:
    last = load_meta(con, "mnemento_last")
    if not last:
        return "mnemento: never tried"
    when = datetime.fromtimestamp(last["at_ms"] / 1000).strftime("%Y-%m-%d %H:%M")
    if last.get("code") == "Written":
        return (f"mnemento {when}: wrote {last.get('rows', 0)} rows (inserted {last.get('inserted', 0)}, "
                f"batch {last.get('batch_id') or '-'})")
    hint = {"NotRegistered": f" - the record type {MNEMENTO_TYPE} is not registered in Mnemento yet (needs the "
                             f"owner's approval; see docs/mnemento-schemas/{MNEMENTO_TYPE}.json)",
            "NoDb": " - no Mnemento DB configured", "Disabled": " - [prompt_log] mnemento = false",
            "Nothing": " - nothing new"}.get(last.get("code"), "")
    return f"mnemento {when}: {'ok' if last.get('ok') else 'skipped'} ({last.get('code')}){hint}"


# --- one run --------------------------------------------------------------------------------------------------------

def run(projects: Path, ucon: sqlite3.Connection | None, now_ms: int, p=None, sync: bool = True,
        writer_run=None, db=None) -> dict | None:
    """Collect new lines, refresh the numbers, and (when due) copy into Mnemento. None while the feature is off:
    then no file is opened or created."""
    if p is None:
        from .settings import load_prompt_log_params
        p = load_prompt_log_params()
    if not p.enabled:
        return None
    con = connect(db)
    try:
        s = collect(con, projects, now_ms)
        refresh_stats(con, ucon, now_ms)
        m = sync_mnemento(con, p, now_ms, writer_run) if sync and p.mnemento and mnemento_due(con, p, now_ms) \
            else None
        return dict(stats=s, mnemento=m)
    finally:
        con.close()
