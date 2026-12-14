"""SQLite schema. Numbers and metadata only — no message text is ever stored (CLAUDE.md rule 1)."""
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    offset INTEGER NOT NULL,
    -- per-file parse state carried between incremental runs
    pending_trigger TEXT,
    pending_result_bytes INTEGER NOT NULL DEFAULT 0,
    pending_result_image INTEGER NOT NULL DEFAULT 0,
    pending_attach_bytes INTEGER NOT NULL DEFAULT 0,
    last_msg_id TEXT,
    pending_results_json TEXT
);
CREATE TABLE IF NOT EXISTS calls (
    msg_id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,            -- ISO-8601 UTC as logged
    ts_ms INTEGER NOT NULL,      -- epoch milliseconds
    session_id TEXT,
    project_dir TEXT NOT NULL,
    project TEXT,                -- last folder name of the logged cwd (display only)
    agent_id TEXT,
    is_sidechain INTEGER NOT NULL,
    entrypoint TEXT,
    model TEXT,
    input INTEGER NOT NULL,
    output INTEGER NOT NULL,
    cache_read INTEGER NOT NULL,
    cache_5m INTEGER NOT NULL,
    cache_1h INTEGER NOT NULL,
    thinking INTEGER NOT NULL,
    web_search_n INTEGER NOT NULL,
    web_fetch_n INTEGER NOT NULL,
    stop_reason TEXT,
    trigger TEXT,                -- human | tool_result | other
    prev_result_bytes INTEGER NOT NULL,
    prev_result_image INTEGER NOT NULL,
    prev_attach_bytes INTEGER NOT NULL,
    cwd TEXT                     -- session working directory = project root of the agent map (ADR-0004)
);
CREATE INDEX IF NOT EXISTS calls_ts ON calls(ts_ms);
CREATE INDEX IF NOT EXISTS calls_session ON calls(session_id, ts_ms);
-- known 5-hour/weekly window resets: from logs (quotaLimits), statusline recorder, or manual input
CREATE TABLE IF NOT EXISTS limit_obs (
    ts_ms INTEGER NOT NULL,
    source TEXT NOT NULL,        -- log | statusline | manual
    kind TEXT NOT NULL,          -- five_hour | seven_day | ...
    resets_at_ms INTEGER NOT NULL,
    status TEXT,
    used_pct REAL,
    PRIMARY KEY (source, kind, resets_at_ms, ts_ms)
);
-- 5-minute aggregates in usage units (list-price USD)
CREATE TABLE IF NOT EXISTS buckets (
    t5_ms INTEGER NOT NULL,
    project_dir TEXT NOT NULL,
    session_id TEXT NOT NULL,
    calls INTEGER NOT NULL,
    input INTEGER NOT NULL, output INTEGER NOT NULL, cache_read INTEGER NOT NULL,
    cache_5m INTEGER NOT NULL, cache_1h INTEGER NOT NULL,
    usd REAL NOT NULL,
    sidechain_calls INTEGER NOT NULL,
    PRIMARY KEY (t5_ms, project_dir, session_id)
);
CREATE TABLE IF NOT EXISTS alerts (
    kind TEXT NOT NULL,
    scope TEXT NOT NULL,
    start_ms INTEGER NOT NULL,
    alerted_ms INTEGER NOT NULL,
    delivered INTEGER NOT NULL,
    PRIMARY KEY (kind, scope, start_ms)
);
-- incidents with their evidence; text columns hold template sentences only, never log content
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,          -- rate | cache_write | manual
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    created_ms INTEGER NOT NULL,
    usd REAL NOT NULL,
    baseline_usd REAL,
    ratio REAL,
    headline TEXT NOT NULL,
    causes_json TEXT NOT NULL,
    sessions_json TEXT NOT NULL,
    agents_json TEXT,
    spike_json TEXT,
    note TEXT,
    UNIQUE (kind, start_ms, end_ms)
);
-- user-observed limit usage, e.g. "15:06~15:56 used 5%"
CREATE TABLE IF NOT EXISTS calib_manual (
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    pct REAL NOT NULL,
    created_ms INTEGER NOT NULL,
    PRIMARY KEY (start_ms, end_ms)
);
-- each tool result's size, and the call that first carried it to the API (no content)
CREATE TABLE IF NOT EXISTS tool_results (
    tool_use_id TEXT PRIMARY KEY,
    msg_id TEXT NOT NULL,        -- consuming call
    bytes INTEGER NOT NULL,
    image INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS tool_results_msg ON tool_results(msg_id);
CREATE TABLE IF NOT EXISTS compactions (
    session_id TEXT,
    agent_id TEXT,
    ts_ms INTEGER NOT NULL,
    PRIMARY KEY (session_id, agent_id, ts_ms)
);
CREATE TABLE IF NOT EXISTS call_tools (
    msg_id TEXT NOT NULL,
    tool_use_id TEXT NOT NULL,
    name TEXT NOT NULL,
    path TEXT,                   -- target path relative to cwd, only inside the project (ADR-0004); no other input
    PRIMARY KEY (msg_id, tool_use_id)
);
CREATE INDEX IF NOT EXISTS calls_agent ON calls(session_id, agent_id, ts_ms);
-- ADR-0005: subagent kind and completion from agent-*.meta.json (no description text)
CREATE TABLE IF NOT EXISTS agent_meta (
    session_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    project_dir TEXT NOT NULL,
    agent_type TEXT,
    finished INTEGER NOT NULL,
    mtime REAL NOT NULL,
    PRIMARY KEY (session_id, agent_id)
);
-- ADR-0005: checklist counts of contract documents, recorded by `check` when they change (no item text)
CREATE TABLE IF NOT EXISTS checklist_snaps (
    root TEXT NOT NULL,
    doc TEXT NOT NULL,           -- path relative to root
    ts_ms INTEGER NOT NULL,
    done INTEGER NOT NULL,
    total INTEGER NOT NULL,
    PRIMARY KEY (root, doc, ts_ms)
);
-- issue #9: the forecasts the map showed live, one per call count reached, scored once the run finishes (numbers only)
CREATE TABLE IF NOT EXISTS forecast_snaps (
    session_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    project_dir TEXT NOT NULL,
    agent_type TEXT,
    ts_ms INTEGER NOT NULL,
    calls INTEGER NOT NULL,
    elapsed_ms INTEGER NOT NULL,
    calls_p50 INTEGER NOT NULL,
    calls_p85 INTEGER NOT NULL,
    remain_ms_p50 INTEGER NOT NULL,
    remain_ms_p85 INTEGER NOT NULL,
    n INTEGER NOT NULL,
    scope TEXT,
    PRIMARY KEY (session_id, agent_id, calls)
);
-- issue #20 (ADR-0011): the owner's own fetches of their GitHub repos, counted from the logs. Only these four values;
-- the command a count came from is matched in memory and dropped.
CREATE TABLE IF NOT EXISTS own_clones (
    day TEXT NOT NULL,           -- UTC calendar day (GitHub's traffic days are UTC)
    repo TEXT NOT NULL,          -- owner/name, one of the owner's tracked repos
    kind TEXT NOT NULL,          -- clone | fetch | plugin_add | plugin_update | plugin_install | pip | remote_session
    count INTEGER NOT NULL,
    PRIMARY KEY (day, repo, kind)
);
-- issue #21 (ADR-0012): commits per UTC day on each tracked repo's default branch, from `gh api repos/{o}/{r}/commits`.
-- Only the day and the count: no SHA, message or author
CREATE TABLE IF NOT EXISTS gh_commits (
    day TEXT NOT NULL,           -- UTC calendar day of the committer date
    repo TEXT NOT NULL,
    commits INTEGER NOT NULL,
    PRIMARY KEY (day, repo)
);
-- what the commit fetches cover: days from `covered_from` on are complete as of `fetched_on` (both UTC days)
CREATE TABLE IF NOT EXISTS gh_commit_fetch (
    repo TEXT PRIMARY KEY,
    covered_from TEXT NOT NULL,
    fetched_on TEXT NOT NULL
);
-- issue #21: claude.ai session ids this PC's logs belong to, as truncated SHA-256 hashes only. A commit whose
-- `Claude-Session:` trailer names another session was made in a remote (cloud) session: kind remote_session above
-- ADR-0013: each listed repo's privacy and its open issue / open PR counts (issues without PRs), the latest
-- `gh repo list` only. Numbers and the repo name; no titles
CREATE TABLE IF NOT EXISTS gh_repo_meta (
    repo TEXT PRIMARY KEY,
    private INTEGER NOT NULL,    -- 1 = private repo
    open_issues INTEGER,         -- open issues, PRs not included; NULL when gh gave no count
    open_prs INTEGER,
    snapshot_on TEXT NOT NULL,   -- local day of the run
    created_on TEXT              -- issue #22: the repo's creation day (UTC) from `gh api repos/{repo}`; NULL until seen
);
CREATE TABLE IF NOT EXISTS cc_local_sessions (
    h TEXT PRIMARY KEY
);
-- the scan's own read position per log file, and the ids of tool calls already counted (a resumed session copies
-- earlier lines into a new file); no content
CREATE TABLE IF NOT EXISTS own_clone_files (
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    offset INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS own_clone_seen (
    id TEXT PRIMARY KEY
);
-- issue #25 (ADR-0016): the launcher page's recent launches. Folder names under the root and new/continue per
-- project; no message text
CREATE TABLE IF NOT EXISTS launches (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,          -- the workspace file's name (sanitized); the owner may rename the entry's label
    label TEXT NOT NULL,
    root TEXT NOT NULL,          -- the launcher root when the entry was made
    projects_json TEXT NOT NULL, -- [{"name": folder under root, "mode": "new" | "continue"}]
    workspace TEXT NOT NULL,     -- path of the .code-workspace file
    created_ms INTEGER NOT NULL,
    last_ms INTEGER NOT NULL     -- last opened or changed
);
"""


SCHEMA_VERSION = 7
# user input cannot be rebuilt from the logs: kept across schema rebuilds
PRESERVE = {"calib_manual": "1=1", "limit_obs": "source IN ('usage', 'manual')",
            "checklist_snaps": "1=1",   # snapshots are history: the logs cannot rebuild them
            "forecast_snaps": "1=1",
            # issue #20: Claude Code deletes old logs, so these counts may no longer be rebuildable; their offsets and
            # seen ids stay with them so a rebuild does not count the same lines twice
            "own_clones": "1=1", "own_clone_files": "1=1", "own_clone_seen": "1=1",
            # issue #21: GitHub keeps only what `since` reaches; the local session hashes outlive the deleted logs
            "gh_commits": "1=1", "gh_commit_fetch": "1=1", "cc_local_sessions": "1=1",
            "gh_repo_meta": "1=1",   # ADR-0013: cheap to refetch, kept so the page keeps its badges meanwhile
            "launches": "1=1"}   # issue #25: the owner's launch history cannot be rebuilt from the logs
# (table, [(column, type)]) added after the table first shipped: an existing DB gets them by ALTER TABLE in `connect`
ADDED_COLUMNS = [("gh_repo_meta", [("created_on", "TEXT")])]   # issue #22


def connect(path: Path | str) -> sqlite3.Connection:
    """Open the DB. Everything in it is derived from the logs, so a schema change simply rebuilds it
    (the next `collect` re-reads the logs from offset 0)."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    (ver,) = con.execute("PRAGMA user_version").fetchone()
    kept: dict[str, list] = {}
    if ver != SCHEMA_VERSION:
        tables = [n for (n,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        for name, where in PRESERVE.items():
            if name in tables:
                cur = con.execute(f'SELECT * FROM "{name}" WHERE {where}')
                kept[name] = ([d[0] for d in cur.description], cur.fetchall())
        for name in tables:
            con.execute(f'DROP TABLE "{name}"')
        con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    con.executescript(SCHEMA)
    for table, cols in ADDED_COLUMNS:   # columns added later to a kept table: a guarded ALTER, no rebuild
        have = {r[1] for r in con.execute(f'PRAGMA table_info("{table}")')}
        for col, typ in cols:
            if col not in have:
                con.execute(f'ALTER TABLE "{table}" ADD COLUMN {col} {typ}')
    for name, (cols, rows) in kept.items():
        if rows:   # by column name, so rows kept from an older layout still fit
            now = {r[1] for r in con.execute(f'PRAGMA table_info("{name}")')}
            idx = [i for i, c in enumerate(cols) if c in now]
            names = ",".join(f'"{cols[i]}"' for i in idx)
            con.executemany(f'INSERT OR IGNORE INTO "{name}" ({names}) VALUES ({",".join("?" * len(idx))})',
                            [tuple(r[i] for i in idx) for r in rows])
    con.commit()
    return con
