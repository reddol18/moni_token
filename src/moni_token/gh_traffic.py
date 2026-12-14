"""GitHub repo traffic into Mnemento (issue #19, ADR-0010). Opt-in: off by default, and while off `collect` starts no
process at all.

GitHub keeps traffic for 14 days only. Once a day this reads, for each of the owner's public repos (and private ones
with `include_private = true`, ADR-0013), the views, clones, top referrers, top paths and the star/fork/watcher counts,
and writes them into Mnemento as series points, so the history outlives the 14-day window. Re-fetched days update the
same point instead of adding one.

Only these `gh` calls may ever run (`guard`), all read-only GETs through the owner's existing `gh` login:
  - `gh repo list [--visibility public] --source --no-archived --json nameWithOwner,isPrivate,issues,pullRequests
    --limit N`: with `--visibility public` unless `include_private = true` (ADR-0013, owner's approval 2026-12-12).
    The same call also gives each repo's privacy and its open issue and open PR counts (`gh_repo_meta`)
  - `gh api repos/{owner}/{name}`
  - `gh api repos/{owner}/{name}/traffic/{views|clones|popular/referrers|popular/paths}`
  - `gh api repos/{owner}/{name}/commits?since=<YYYY-MM-DD>T00:00:00Z&per_page=100[&page=2|3]` (issue #21, ADR-0012,
    owner's approval 2026-12-03): exactly this query, a day at UTC midnight, at most COMMIT_PAGES pages
No method, field, header or flag can be added: `gh api` with anything but the path is refused, and only the commits
path takes a query string. moni_token stores no token and sends no local data. gh's own error text is never kept: only
a code (`NotLoggedIn`, `Forbidden`, ...). From the commits only the day counts and the remote-session hashes are kept
(`ghcommits`); messages, SHAs and authors are dropped in memory.

Writing goes through Mnemento's deterministic series API (`mnemento.series.ingest`, ADR-0016 of Mnemento), never an
LLM path. Mnemento has its own dependencies, so moni_token (which has none) runs it in Mnemento's own interpreter:
`mnemento_writer.py` is fed the rows on stdin. One Mnemento batch per series type and run (Mnemento's batches are per
type); the run's batch ids are kept in ~/.moni_token/gh_traffic.json so the run can be undone with `revert_batch`.
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .settings import GhTrafficParams, load_gh_traffic_params, repo_name_ok

TYPES = ("gh_repo_traffic", "gh_repo_referrer", "gh_repo_path", "gh_repo_stats")
TRAFFIC = ("views", "clones", "popular/referrers", "popular/paths")
API_RX = re.compile(r"repos/([^/]+/[^/]+?)(?:/traffic/(views|clones|popular/referrers|popular/paths))?")
COMMIT_PAGES = 3   # 300 commits since the last fetch day minus the overlap: more is cut (and marked partial)
COMMITS_RX = re.compile(r"repos/([^/?]+/[^/?]+?)/commits\?since=(\d{4}-\d{2}-\d{2})T00:00:00Z&per_page=100"
                        r"(?:&page=([2-9]))?")
LIST_JSON = "nameWithOwner,isPrivate,issues,pullRequests"   # gh counts OPEN issues and OPEN PRs for these two
LIST_FLAGS = {"--source": None, "--no-archived": None, "--visibility": re.compile(r"public"),
              "--json": re.compile(re.escape(LIST_JSON)), "--limit": re.compile(r"[1-9][0-9]{0,2}")}
LIST_REQUIRED = {"--source", "--no-archived", "--json", "--limit"}   # `--visibility public` is the only optional one
TIMEOUT_S = 30
WRITER_TIMEOUT_S = 120
WRITER = Path(__file__).with_name("mnemento_writer.py")
ABORT = {"NotLoggedIn", "RateLimited", "NoNetwork", "GhNotFound", "Timeout"}   # the whole run is skipped


class NotAllowed(Exception):
    """A gh call outside the allowlist was attempted. A bug, never a user error."""


class GhError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def guard(args: list[str]) -> str:
    """The only gate to `gh`. Returns "repo list" or "api"; raises NotAllowed for anything else."""
    if not isinstance(args, list) or len(args) < 2 or not all(isinstance(a, str) for a in args):
        raise NotAllowed("malformed")
    if args[:2] == ["repo", "list"]:
        rest, seen = args[2:], set()
        i = 0
        while i < len(rest):
            flag = rest[i]
            if flag not in LIST_FLAGS or flag in seen:
                raise NotAllowed(f"repo list {flag}")
            seen.add(flag)
            rx = LIST_FLAGS[flag]
            if rx is not None:
                if i + 1 >= len(rest) or not rx.fullmatch(rest[i + 1]):
                    raise NotAllowed(f"repo list {flag}")
                i += 1
            i += 1
        if not LIST_REQUIRED <= seen:   # never forks or archived repos; never another field or an unbounded list
            raise NotAllowed("repo list without " + " ".join(sorted(LIST_REQUIRED - seen)))
        return "repo list"
    if len(args) == 2 and args[0] == "api":
        m = API_RX.fullmatch(args[1])
        if m and repo_name_ok(m.group(1)):
            return "api"
        m = COMMITS_RX.fullmatch(args[1])
        if m and repo_name_ok(m.group(1)) and _iso_day(m.group(2)) and int(m.group(3) or 1) <= COMMIT_PAGES:
            return "api"
    raise NotAllowed(" ".join(args[:2]))


def _iso_day(s: str) -> bool:
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


# --- finding gh (no process is started) --------------------------------------------------------------------------

def gh_name_ok(p: Path) -> bool:
    return p.name.lower() in ("gh.exe", "gh")


def resolve_gh(gh_path: str = "") -> str | None:
    if gh_path:
        p = Path(gh_path)
        return str(p) if p.is_file() and gh_name_ok(p) else None
    w = shutil.which("gh")
    if w and gh_name_ok(Path(w)):
        return w
    cands = []
    if sys.platform == "win32":
        for var in ("ProgramFiles", "ProgramW6432", "LOCALAPPDATA"):
            if os.environ.get(var):
                base = Path(os.environ[var])
                cands += [base / "GitHub CLI" / "gh.exe", base / "Programs" / "GitHub CLI" / "gh.exe"]
    else:
        cands = [Path(p) for p in ("/usr/local/bin/gh", "/opt/homebrew/bin/gh", "/usr/bin/gh")]
    return next((str(c) for c in cands if c.is_file()), None)


# --- calling it ---------------------------------------------------------------------------------------------------

def error_code(stderr) -> str:
    """Only a code survives; gh's message is never stored or printed."""
    s = (stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else str(stderr or "")).lower()
    if "gh auth login" in s or "not logged in" in s or "http 401" in s or "bad credentials" in s:
        return "NotLoggedIn"
    if "rate limit" in s or "http 429" in s:
        return "RateLimited"
    if "http 403" in s or "must have push access" in s:
        return "Forbidden"
    if "http 404" in s or "could not resolve to a repository" in s:
        return "NotFound"
    if "http 409" in s:   # the commits list of a repo with no commits yet
        return "Empty"
    if "error connecting" in s or "no such host" in s or "dial tcp" in s or "connection refused" in s:
        return "NoNetwork"
    return "Error"


def _default_run(cmd, **kw):
    return subprocess.run(cmd, **kw)


class Gh:
    """`exe` is the command prefix: [gh.exe] in use, a fake in tests. `calls` counts the processes started."""

    def __init__(self, exe: list[str], run=None):
        self.exe, self.run, self.calls = list(exe), run or _default_run, 0

    def call(self, args: list[str]):
        guard(args)
        self.calls += 1
        env = {**os.environ, "GH_PAGER": "", "PAGER": "", "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1",
               "GH_SPINNER_DISABLED": "1", "NO_COLOR": "1", "CLICOLOR": "0"}
        try:
            r = self.run([*self.exe, *args], capture_output=True, timeout=TIMEOUT_S, env=env, stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise GhError("Timeout") from None
        except OSError:
            raise GhError("GhNotFound") from None
        if r.returncode != 0:
            raise GhError(error_code(r.stderr))
        try:
            return json.loads(r.stdout or b"null")
        except ValueError:
            raise GhError("BadOutput") from None


def list_repos(gh: Gh, p: GhTrafficParams, meta: dict | None = None) -> list[str]:
    """The owner's public (and with `include_private`, private) non-fork, non-archived repos, minus `exclude`, plus
    `repos`; at most `max_repos`. `meta`, when given, is filled with `repo_meta` per listed repo."""
    d = gh.call(["repo", "list", *(() if p.include_private else ("--visibility", "public")), "--source",
                 "--no-archived", "--json", LIST_JSON, "--limit", str(min(p.max_repos, 999))])
    if not isinstance(d, list):
        raise GhError("BadOutput")
    names = []
    for x in d:
        if not isinstance(x, dict) or not repo_name_ok(x.get("nameWithOwner")):
            continue
        m = repo_meta(x)
        if m["private"] and not p.include_private:   # never, as `--visibility public` was sent; kept as a second lock
            continue
        names.append(x["nameWithOwner"])
        if meta is not None:
            meta[x["nameWithOwner"]] = m
    picked = pick_repos(names, p)
    if meta is not None:
        for k in [k for k in meta if k not in picked]:
            del meta[k]
    return picked


def repo_meta(item: dict) -> dict:
    """One `gh repo list` entry -> privacy and the open counts. gh asks GraphQL for `issues(states: OPEN)` and
    `pullRequests(states: OPEN)`, so `issues` has no PRs in it (unlike the REST `open_issues_count`). A missing or
    odd count is None; anything but `isPrivate: false` counts as private (never shown as public by mistake)."""
    cnt = lambda k: _n((item.get(k) or {}).get("totalCount")) if isinstance(item.get(k), dict) else None
    return dict(private=item.get("isPrivate") is not False, open_issues=cnt("issues"), open_prs=cnt("pullRequests"))


def store_meta(con, meta: dict, on: str) -> None:
    """The latest privacy and open counts per repo into moni_token's DB (`gh_repo_meta`, ADR-0013). Local only.
    `created_on` (issue #22, the creation day only) keeps its stored value when this run did not see it."""
    con.executemany("INSERT INTO gh_repo_meta (repo, private, open_issues, open_prs, snapshot_on, created_on) "
                    "VALUES (?,?,?,?,?,?) ON CONFLICT(repo) DO UPDATE SET private=excluded.private, "
                    "open_issues=excluded.open_issues, open_prs=excluded.open_prs, snapshot_on=excluded.snapshot_on, "
                    "created_on=COALESCE(excluded.created_on, gh_repo_meta.created_on)",
                    [(r, int(m["private"]), m["open_issues"], m["open_prs"], on, m.get("created_on"))
                     for r, m in sorted(meta.items())])
    con.commit()


def created_day(repo_json) -> str | None:
    """issue #22: only the UTC creation day from the `gh api repos/{repo}` answer the collect already fetches."""
    return _day(repo_json.get("created_at")) if isinstance(repo_json, dict) else None


def load_meta(con) -> dict:
    return {r: dict(private=bool(pv), open_issues=i, open_prs=pr, snapshot_on=on, created_on=c)
            for r, pv, i, pr, on, c in con.execute("SELECT repo, private, open_issues, open_prs, snapshot_on, "
                                                   "created_on FROM gh_repo_meta")}


def pick_repos(listed: list[str], p: GhTrafficParams) -> list[str]:
    ex = {e.lower() for e in p.exclude}
    keep = [r for r in listed if r.lower() not in ex and r.split("/")[1].lower() not in ex]
    return sorted(dict.fromkeys([*keep, *p.repos]), key=str.lower)[:p.max_repos]


def fetch_repo(gh: Gh, repo: str) -> dict:
    """The five read calls for one repo. Raises GhError on the first failure."""
    out = {"repo": gh.call(["api", f"repos/{repo}"])}
    for t in TRAFFIC:
        out[t] = gh.call(["api", f"repos/{repo}/traffic/{t}"])
    return out


def fetch_commits(gh: Gh, repo: str, since: str) -> tuple[list, bool]:
    """The repo's default-branch commits since `since` (a UTC day), newest first. One call, a second and third page
    only when the page before was full. Returns (items, truncated). Raises GhError."""
    items: list = []
    for page in range(1, COMMIT_PAGES + 1):
        more = f"&page={page}" if page > 1 else ""
        d = gh.call(["api", f"repos/{repo}/commits?since={since}T00:00:00Z&per_page=100{more}"])
        if not isinstance(d, list):
            raise GhError("BadOutput")
        items += d
        if len(d) < 100:
            return items, False
    return items, True


def utc_today(now_ms: int) -> str:
    return datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


# --- responses -> Mnemento rows (pure) ----------------------------------------------------------------------------

def _n(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10 ** 12 else None


def _day(ts) -> str | None:
    """GitHub aligns traffic timestamps to UTC midnight: the UTC calendar date is the day."""
    if not isinstance(ts, str):
        return None
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%d")


def traffic_rows(repo: str, views, clones) -> list[dict]:
    """One row per day seen in views or clones. Both cover the same 14-day window, so a day missing from one list
    had 0 there."""
    days: dict[str, dict] = {}
    for data, key, count, uniq in ((views, "views", "views", "view_uniques"),
                                   (clones, "clones", "clones", "clone_uniques")):
        for it in (data or {}).get(key) or [] if isinstance(data, dict) else []:
            if not isinstance(it, dict):
                continue
            day, c, u = _day(it.get("timestamp")), _n(it.get("count")), _n(it.get("uniques"))
            if day and c is not None and u is not None:
                row = days.setdefault(day, dict(repo=repo, day=day, views=0, view_uniques=0, clones=0,
                                                clone_uniques=0))
                row[count], row[uniq] = c, u
    return [days[k] for k in sorted(days)]


def popular_rows(repo: str, data, field: str, on: str, max_len: int) -> list[dict]:
    out, seen = [], set()
    for it in data if isinstance(data, list) else []:
        if not isinstance(it, dict):
            continue
        name, c, u = it.get(field), _n(it.get("count")), _n(it.get("uniques"))
        if isinstance(name, str) and 0 < len(name) <= max_len and c is not None and u is not None and name not in seen:
            seen.add(name)
            out.append({"repo": repo, field: name, "snapshot_on": on, "count_14d": c, "uniques_14d": u})
    return out


def stats_row(repo: str, data, on: str) -> list[dict]:
    if not isinstance(data, dict):
        return []
    # `watchers_count` is the star count (a GitHub API legacy); people watching the repo are `subscribers_count`
    vals = dict(stars=_n(data.get("stargazers_count")), forks=_n(data.get("forks_count")),
                watchers=_n(data.get("subscribers_count")), open_issues=_n(data.get("open_issues_count")))
    if all(v is None for v in vals.values()):
        return []
    return [{"repo": repo, "snapshot_on": on, **{k: v for k, v in vals.items() if v is not None}}]


def rows_for(repo: str, raw: dict, on: str) -> dict[str, list[dict]]:
    return {"gh_repo_traffic": traffic_rows(repo, raw.get("views"), raw.get("clones")),
            "gh_repo_referrer": popular_rows(repo, raw.get("popular/referrers"), "referrer", on, 200),
            "gh_repo_path": popular_rows(repo, raw.get("popular/paths"), "path", on, 400),
            "gh_repo_stats": stats_row(repo, raw.get("repo"), on)}


def local_day(now_ms: int) -> str:
    return datetime.fromtimestamp(now_ms / 1000).strftime("%Y-%m-%d")


# --- Mnemento -----------------------------------------------------------------------------------------------------

def resolve_db(p: GhTrafficParams) -> str:
    return p.mnemento_db or os.environ.get("MNEMENTO_DB", "")


def resolve_mnemento_python(p: GhTrafficParams) -> str | None:
    """mnemento_python, else mnemento_dir/.venv, else this interpreter if Mnemento is installed in it."""
    if p.mnemento_python:
        return p.mnemento_python if Path(p.mnemento_python).is_file() else None
    if p.mnemento_dir:
        for rel in (("Scripts", "python.exe"), ("bin", "python")):
            c = Path(p.mnemento_dir, ".venv", *rel)
            if c.is_file():
                return str(c)
        return None
    import importlib.util
    return sys.executable if importlib.util.find_spec("mnemento") else None


def registered_types(db: str, types: tuple[str, ...] = TYPES) -> dict[str, str]:
    """Read-only look at the Mnemento DB: for each of our types "ok", "missing" or "not_series". Opens the file in
    SQLite read-only mode, so nothing (not even a migration) is written. The prompt log (issue #23) asks for its own
    type."""
    uri = Path(db).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        rows = con.execute("SELECT name, definition FROM schemas WHERE name IN (%s) ORDER BY version"
                           % ",".join("?" * len(types)), types).fetchall()
    finally:
        con.close()
    latest = {n: d for n, d in rows}
    out = {}
    for t in types:
        if t not in latest:
            out[t] = "missing"
            continue
        try:
            out[t] = "ok" if json.loads(latest[t]).get("kind") == "series" else "not_series"
        except ValueError:
            out[t] = "not_series"
    return out


def run_writer(python: str, payload: dict, run=None) -> dict:
    """Mnemento's own interpreter, isolated (-I: no PYTHON* env, no script folder on sys.path), rows on stdin."""
    run = run or _default_run
    try:
        r = run([python, "-I", "-X", "utf8", str(WRITER)], input=json.dumps(payload).encode("utf-8"),
                capture_output=True, timeout=WRITER_TIMEOUT_S, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return dict(ok=False, code="WriterTimeout")
    except OSError:
        return dict(ok=False, code="MnementoNotInstalled")
    try:
        out = json.loads((r.stdout or b"").decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return dict(ok=False, code="MnementoNotInstalled" if b"No module named" in (r.stderr or b"") else "WriterError")
    return out if isinstance(out, dict) else dict(ok=False, code="WriterError")


def stored_repos(db: str) -> list[str]:
    """Repos with traffic in Mnemento (read-only)."""
    con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        keys = con.execute("SELECT DISTINCT key FROM series_points WHERE type = 'gh_repo_traffic'").fetchall()
    finally:
        con.close()
    out = []
    for (k,) in keys:
        try:
            r = json.loads(k)[0]
        except (ValueError, IndexError, TypeError):
            continue
        if repo_name_ok(r):
            out.append(r)
    return out


def known_repos(p: GhTrafficParams) -> list[str]:
    """The owner's tracked repos (issue #20): the last run's list, `repos` from the settings and the repos already in
    Mnemento. The own-clone counter drops any other repo."""
    out = [r for r in load_state().get("repos") or [] if repo_name_ok(r)] + list(p.repos)
    db = resolve_db(p)
    if db and Path(db).is_file():
        try:
            out += stored_repos(db)
        except sqlite3.Error:
            pass
    return sorted(dict.fromkeys(out), key=str.lower)


def scan_own_clones(p: GhTrafficParams, usage_db=None, projects=None) -> dict:
    """Count the owner's own fetches from the logs into moni_token's DB (issue #20). Local only: no process, no
    network. Never touches Mnemento."""
    from .db import connect
    from .ownclones import Known, scan
    con = connect(usage_db or config.db_path())
    try:
        return scan(con, Path(projects or config.claude_projects_dir()), Known(known_repos(p)))
    finally:
        con.close()


# --- check result and the dashboard switch (the AWS card's pattern, ADR-0008) ---------------------------------------

def settings_key(p: GhTrafficParams) -> str:
    """A passed check counts only for the settings it ran with."""
    return json.dumps([sorted(p.repos), sorted(p.exclude), resolve_db(p), p.mnemento_dir, p.mnemento_python,
                       p.gh_path, p.max_repos] + ([True] if p.include_private else []))   # old keys stay valid


def save_check(p: GhTrafficParams, res: dict, now_ms: int) -> None:
    st = load_state()
    st["check"] = dict(ok=bool(res.get("ok")), at_ms=now_ms, key=settings_key(p),
                       steps=[dict(id=s["id"], ok=s["ok"], code=s["code"]) for s in res.get("steps") or []])
    save_state(st)


def check_passed(p: GhTrafficParams) -> bool:
    c = load_state().get("check") or {}
    return bool(c.get("ok")) and c.get("key") == settings_key(p)


def view(p: GhTrafficParams, served: bool = False, token: str | None = None) -> dict:
    """The usage page's GitHub traffic card. The static report gets no token."""
    st = load_state()
    c = st.get("check")
    v = dict(served=served, enabled=p.enabled, last=status_line(st), db=resolve_db(p) or None,
             check=dict(ok=c.get("ok"), at_ms=c.get("at_ms"), matches=c.get("key") == settings_key(p),
                        steps=c.get("steps")) if isinstance(c, dict) else None)
    if served:
        v["token"] = token
    return v


# --- state --------------------------------------------------------------------------------------------------------

def state_path() -> Path:
    return config.data_dir() / "gh_traffic.json"


def load_state() -> dict:
    try:
        st = json.loads(state_path().read_text(encoding="utf-8"))
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(st: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st), encoding="utf-8")
    tmp.replace(p)


def status_line(st: dict) -> str:
    """The one-line status of the last run."""
    last = st.get("last")
    if not isinstance(last, dict):
        return "gh-traffic: never run"
    when = datetime.fromtimestamp(last.get("at_ms", 0) / 1000).strftime("%Y-%m-%d %H:%M")
    if not last.get("ok"):
        return f"gh-traffic {when}: skipped ({last.get('code')}), {last.get('calls', 0)} gh calls"
    res = last.get("result") or []
    tot = {k: sum(r.get(k, 0) for r in res) for k in ("inserted", "updated", "unchanged")}
    errs = last.get("repo_errors") or {}
    return (f"gh-traffic {when}: {last.get('repos', 0)} repos"
            + (f" ({last['private']} private)" if last.get("private") else "")
            + f", {last.get('calls', 0)} gh calls, "
            f"inserted {tot['inserted']}, updated {tot['updated']}, unchanged {tot['unchanged']}"
            + (f", commits for {len(last['commits'])} repos" if last.get("commits") else "")
            + (f", {last['remote_sessions_new']} new remote-session clone(s)" if last.get("remote_sessions_new") else "")
            + (f", {len(errs)} repo(s) failed" if errs else ""))


# --- the two commands -----------------------------------------------------------------------------------------------

def check(p: GhTrafficParams, exe: list[str] | None = None, run=None) -> dict:
    """`moni-token gh-traffic check`: gh found, logged in (one `gh repo list`), the repo list, the target Mnemento DB
    and whether the four series types are registered there. Writes nothing (the DB is opened read-only)."""
    steps = []
    path = resolve_gh(p.gh_path) if exe is None else " ".join(exe)
    steps.append(dict(id="gh", ok=path is not None, code=None if path else "GhNotFound", value=path))
    gh, repos = Gh(exe or [path or "gh"], run), []
    if path:
        try:
            repos = list_repos(gh, p)
            steps.append(dict(id="login", ok=True, code=None))
            steps.append(dict(id="repos", ok=bool(repos), code=None if repos else "NoRepos", value=repos))
        except GhError as e:
            steps += [dict(id="login", ok=False, code=e.code), dict(id="repos", ok=False, code="Skipped")]
    else:
        steps += [dict(id="login", ok=False, code="Skipped"), dict(id="repos", ok=False, code="Skipped")]
    db = resolve_db(p)
    if not db:
        steps.append(dict(id="db", ok=False, code="NoDb", value=None))
    elif not Path(db).is_file():
        steps.append(dict(id="db", ok=False, code="DbNotFound", value=db))
    else:
        steps.append(dict(id="db", ok=True, code=None, value=db))
        try:
            types = registered_types(db)
            steps.append(dict(id="types", ok=all(v == "ok" for v in types.values()),
                              code=None if all(v == "ok" for v in types.values()) else "NotRegistered", value=types))
        except sqlite3.Error:
            steps.append(dict(id="types", ok=False, code="DbUnreadable", value=None))
    mp = resolve_mnemento_python(p)
    steps.append(dict(id="mnemento", ok=mp is not None, code=None if mp else "MnementoNotInstalled", value=mp))
    steps.append(dict(id="enabled", ok=p.enabled, code=None if p.enabled else "Disabled"))
    ok = all(s["ok"] for s in steps if s["id"] != "enabled")
    return dict(ok=ok, steps=steps, calls=gh.calls, repos=repos)


def collect(p: GhTrafficParams | None = None, now_ms: int = 0, dry_run: bool = False, exe: list[str] | None = None,
            run=None, writer_run=None, usage_db=None) -> dict:
    """One daily run. Disabled (and not a dry run): returns at once and starts no process. A dry run fetches and
    converts but writes nothing (no Mnemento, no moni_token DB, no state file; commits since the first-run window)."""
    p = p or load_gh_traffic_params()
    if not p.enabled and not dry_run:
        return dict(ok=False, code="Disabled", calls=0)
    ucon = None
    if not dry_run:   # issue #21: commit days and remote-session clones go to moni_token's own DB
        from .db import connect
        ucon = connect(usage_db or config.db_path())
    try:
        res = _collect(p, now_ms, dry_run, exe, run, writer_run, ucon)
    finally:
        if ucon is not None:
            ucon.close()
    if not dry_run:
        st = load_state()
        st["last"] = {k: v for k, v in res.items() if k != "rows"}
        st["last"]["at_ms"] = now_ms
        if res.get("ok") and any(r.get("batch_id") for r in res.get("result") or []):
            st["last_batches"] = [r["batch_id"] for r in res["result"] if r.get("batch_id")]
        save_state(st)
    return res


def _commits(gh: Gh, repo: str, ucon, today: str) -> dict:
    """One repo's commit fetch, converted (issue #21). Raises GhError; an empty repo is zero commits."""
    from . import ghcommits
    since = ghcommits.since_day(ghcommits.fetch_state(ucon, repo) if ucon is not None else None, today)
    try:
        items, truncated = fetch_commits(gh, repo, since)
    except GhError as e:
        if e.code != "Empty":
            raise
        items, truncated = [], False
    return ghcommits.from_api(items, since, truncated)


def _collect(p, now_ms, dry_run, exe, run, writer_run, ucon=None) -> dict:
    db, python = resolve_db(p), None
    if not dry_run:   # fail before calling GitHub when the write cannot happen
        if not db:
            return dict(ok=False, code="NoDb", calls=0)
        if not Path(db).is_file():
            return dict(ok=False, code="DbNotFound", calls=0)
        python = resolve_mnemento_python(p)
        if python is None:
            return dict(ok=False, code="MnementoNotInstalled", calls=0)
    path = resolve_gh(p.gh_path) if exe is None else "x"
    if path is None:
        return dict(ok=False, code="GhNotFound", calls=0)
    gh = Gh(exe or [path], run)
    on = local_day(now_ms)
    rows: dict[str, list[dict]] = {t: [] for t in TYPES}
    errors: dict[str, str] = {}
    commits: dict[str, dict] = {}
    today = utc_today(now_ms)
    meta: dict[str, dict] = {}
    try:
        repos = list_repos(gh, p, meta)
        for repo in repos:
            try:
                raw = fetch_repo(gh, repo)
            except GhError as e:
                if e.code in ABORT:
                    raise
                errors[repo] = e.code       # e.g. Forbidden: no push access to a repo added in settings
                continue
            if repo in meta:   # issue #22: the creation day from the answer above; no extra call
                meta[repo]["created_on"] = created_day(raw.get("repo"))
            for t, rs in rows_for(repo, raw, on).items():
                rows[t] += rs
            try:
                commits[repo] = _commits(gh, repo, ucon, today)
            except GhError as e:
                if e.code in ABORT:
                    raise
                errors[repo] = "commits:" + e.code   # the traffic rows are still written
    except GhError as e:
        return dict(ok=False, code=e.code, calls=gh.calls)
    remote = 0
    if ucon is not None:
        from .ghcommits import store
        for repo, c in commits.items():
            remote += store(ucon, repo, c, today)
        store_meta(ucon, meta, on)   # ADR-0013: privacy and open issue / PR counts, from the list call above
    base = dict(repos=len(repos), private=sum(1 for m in meta.values() if m["private"]),
                created_on=sum(1 for m in meta.values() if m.get("created_on")), calls=gh.calls, repo_errors=errors, counts={t: len(v) for t, v in rows.items()},
                commits={repo: dict(days=len(c["days"]), commits=sum(c["days"].values()), sessions=len(c["sessions"]))
                         for repo, c in commits.items()}, remote_sessions_new=remote)
    if not dry_run:   # issue #20: the own-clone counter matches only these repos
        st = load_state()
        st["repos"] = list(repos)
        save_state(st)
    if dry_run:
        return dict(ok=True, dry_run=True, rows=rows, **base)
    payload = dict(mode="write", db=db, by="moni_token gh-traffic",
                   source=f"GitHub traffic API via gh ({on})",
                   batches=[dict(type=t, rows=rows[t]) for t in TYPES if rows[t]])
    if not payload["batches"]:
        return dict(ok=True, result=[], **base)
    out = run_writer(python, payload, writer_run)
    if not out.get("ok"):
        return dict(ok=False, code=out.get("code") or "WriterError", detail=out.get("detail"), **base)
    return dict(ok=True, result=out.get("results") or [], **base)
