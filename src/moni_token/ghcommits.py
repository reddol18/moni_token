"""Commit days next to the clone spikes, and clones by the owner's remote Claude Code sessions (issue #21, ADR-0012).

`gh_traffic.fetch_commits` (the only place that may call GitHub for this) reads the repo's commits list since a day,
once per repo per daily run (the default branch only). This module turns the response into two things and drops the rest in memory:
  - commits per UTC day (committer date) -> `gh_commits(day, repo, commits)`. No SHA, message or author is kept.
  - remote sessions: a commit message's `Claude-Session: https://claude.ai/code/session_...` trailer names the
    claude.ai session that made it. When that session is not one this PC's logs belong to (`cc_local_sessions`,
    filled by `ownclones.scan`), it ran elsewhere - a cloud session (claude.ai/code) or another PC - and cloned the
    repo when it started: `own_clones(day, repo, 'remote_session', count)`, once per session and repo, on the UTC day
    of its earliest commit (author date). Only a truncated hash of the session id is kept, to count it once.

The spike/push observation is computed here too (pure). Deterministic rules only, no LLM.
"""
import math
import re
import sqlite3
from datetime import date, timedelta
from statistics import median

from .ownclones import SESSION_RX, session_hash, utc_day

FIRST_DAYS = 14     # the first fetch reaches back this far (GitHub's traffic window)
OVERLAP_DAYS = 2    # later fetches start this many days before the last fetch day
TRAILER_RX = re.compile(r"^Claude-Session:\s*https://claude\.ai/code/(session_01[A-Za-z0-9]{20,40})\s*$", re.M)

# a clone spike: a collected day with at least SPIKE_MIN clones and at least SPIKE_FACTOR x the repo's median day
SPIKE_MIN = 10
SPIKE_FACTOR = 2
PUSH_WINDOW_DAYS = 1   # a spike "follows a push" when the repo has commits on the spike day or the day before


def since_day(state: tuple[str, str] | None, today: str) -> str:
    """The `since` day of the next fetch: 14 days back the first time, else the last fetch day minus the overlap."""
    t = date.fromisoformat(today)
    if state is None:
        return (t - timedelta(days=FIRST_DAYS)).isoformat()
    last = min(date.fromisoformat(state[1]), t)
    return (last - timedelta(days=OVERLAP_DAYS)).isoformat()


def from_api(items, since: str, truncated: bool) -> dict:
    """{days: {day: n}, complete_from: day, sessions: {hash: earliest day}} from the commits list. Only commits on or
    after `since` count. When the page cap cut the list (newest first), the oldest day seen may be partial, so the
    complete range starts the day after it."""
    days: dict[str, int] = {}
    sessions: dict[str, str] = {}
    for it in items if isinstance(items, list) else []:
        c = it.get("commit") if isinstance(it, dict) else None
        if not isinstance(c, dict):
            continue
        cday = utc_day((c.get("committer") or {}).get("date")) if isinstance(c.get("committer"), dict) else None
        if not cday or cday < since:
            continue
        days[cday] = days.get(cday, 0) + 1
        msg = c.get("message")
        if isinstance(msg, str) and "Claude-Session:" in msg:
            aday = (utc_day(c["author"].get("date")) if isinstance(c.get("author"), dict) else None) or cday
            for sid in TRAILER_RX.findall(msg):
                if SESSION_RX.fullmatch(sid):
                    h = session_hash(sid)
                    sessions[h] = min(sessions.get(h, aday), aday)
        del msg
    complete = since
    if truncated and days:
        complete = (date.fromisoformat(min(days)) + timedelta(days=1)).isoformat()
    return dict(days={d: n for d, n in days.items() if d >= complete}, complete_from=complete, sessions=sessions)


def fetch_state(con: sqlite3.Connection, repo: str) -> tuple[str, str] | None:
    return con.execute("SELECT covered_from, fetched_on FROM gh_commit_fetch WHERE repo=?", (repo,)).fetchone()


def store(con: sqlite3.Connection, repo: str, res: dict, today: str) -> int:
    """Replace the repo's commit days from `complete_from` on, extend the covered range, and count the remote sessions
    not seen before. Returns the number of new remote-session clones."""
    lo = res["complete_from"]
    con.execute("DELETE FROM gh_commits WHERE repo=? AND day>=?", (repo, lo))
    con.executemany("INSERT INTO gh_commits VALUES (?,?,?)", [(d, repo, n) for d, n in sorted(res["days"].items())])
    old = fetch_state(con, repo)
    cov = lo
    if old and date.fromisoformat(lo) <= date.fromisoformat(old[1]) + timedelta(days=1):
        cov = min(old[0], lo)   # no gap between the old range and this one
    con.execute("INSERT OR REPLACE INTO gh_commit_fetch VALUES (?,?,?)", (repo, cov, today))
    local = {h for (h,) in con.execute("SELECT h FROM cc_local_sessions")}
    new = 0
    for h, day in sorted(res["sessions"].items()):
        if h in local:
            continue
        if con.execute("INSERT OR IGNORE INTO own_clone_seen VALUES (?)", (f"remote:{h}:{repo}",)).rowcount:
            new += 1
            con.execute("INSERT INTO own_clones VALUES (?,?,'remote_session',1) ON CONFLICT(day, repo, kind) "
                        "DO UPDATE SET count = count + 1", (day, repo))
    con.commit()
    return new


def load(con: sqlite3.Connection) -> dict:
    """{days: {(day, repo): n}, covered: {repo: covered_from}} for the page."""
    return dict(days={(d, r): n for d, r, n in con.execute("SELECT day, repo, commits FROM gh_commits")},
                covered={r: c for r, c in con.execute("SELECT repo, covered_from FROM gh_commit_fetch")})


# --- the observation (pure) -----------------------------------------------------------------------------------------

def spikes(series: list[dict], commit_days: dict[str, int], covered_from: str | None) -> dict | None:
    """Clone spikes in `series` (the page's days: day, have, clones) and how many came within a day after a push.
    A spike whose push window reaches before the commit data's coverage is left out (unknown). None when the repo has
    no commit data or no collected day."""
    if covered_from is None:
        return None
    have = [x["clones"] for x in series if x["have"]]
    if not have:
        return None
    threshold = max(SPIKE_MIN, math.ceil(SPIKE_FACTOR * median(have)))   # clones are whole: >= ceil(x) == >= x
    out = []
    for x in series:
        if not x["have"] or x["clones"] < threshold:
            continue
        d = date.fromisoformat(x["day"])
        window = [(d - timedelta(days=k)).isoformat() for k in range(PUSH_WINDOW_DAYS + 1)]
        if min(window) < covered_from:
            continue
        out.append(dict(day=x["day"], after_push=any(commit_days.get(w, 0) for w in window)))
    return dict(threshold=threshold, spikes=len(out), after=sum(s["after_push"] for s in out), days=out)
