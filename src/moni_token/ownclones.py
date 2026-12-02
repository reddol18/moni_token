"""The owner's own fetches of their GitHub repos, counted from the Claude Code logs (issue #20, ADR-0011).

GitHub's traffic API gives only daily totals (`count`, `uniques`), so the owner's own clones cannot be taken out
exactly. This module counts, per UTC day and repo, the commands in the logs that fetch one of the owner's tracked
repos from GitHub, so `/github` can show an *estimate* of the outside clones.

What is read: the `command` of Bash/PowerShell tool calls, and the arguments of the `/plugin` slash command. Each is
matched here, in memory, and then dropped. Only `(day, repo, kind, count)` is stored (CLAUDE.md rule 1); the read
position per log file and the ids of the calls already counted are kept so no line is counted twice. A repo that is
not one of the owner's tracked repos is never stored. Deterministic regular expressions only, no LLM (rule 2). The
log files are opened read-only.

Kinds:
  clone           `git clone <url>`, `gh repo clone owner/name`
  fetch           `git fetch|pull <url>` with the URL written in the command (a bare `git pull` names no repo)
  plugin_add      `claude plugin marketplace add <owner/name or url>`, `/plugin marketplace add ...`
  plugin_update   `... marketplace update <name>`: the marketplace name, mapped when it equals one repo's name
  plugin_install  `... plugin install <plugin>@<marketplace>`: mapped the same way
  pip             `uv` / `uvx` / `pip` / `pipx` with a `git+https://github.com/...` requirement
  remote_session  a Claude Code remote (cloud) session that committed to the repo (issue #21, ADR-0012): not counted
                  here but by `ghcommits.store` from the commits' `Claude-Session:` trailers
Which kinds GitHub counts as a clone is in ADR-0011; `SUBTRACT` holds them.

The scan also notes which claude.ai sessions this PC's logs belong to (issue #21): the session id in the
`remote_session_change` attachment and the `bridge_status` line. Only a truncated SHA-256 of the id is stored.
"""
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

KINDS = ("clone", "fetch", "plugin_add", "plugin_update", "plugin_install", "pip", "remote_session")
# GitHub counts full clones, not fetches (ADR-0011): a pull, a fetch and a marketplace update (a pull in the cached
# clone) do not add to GitHub's count. A fresh marketplace add clones; uv/pip clone a git requirement into a cache.
# A remote session clones the repo into its cloud container when it starts (ADR-0012).
SUBTRACT = ("clone", "plugin_add", "pip", "remote_session")
SHELL_TOOLS = ("Bash", "PowerShell")
SESSION_RX = re.compile(r"\bsession_01[A-Za-z0-9]{20,40}\b")
BACKFILL = "*backfilled"   # a row in cc_local_sessions: the logs were re-read once for session ids

_URL = re.compile(r"(?:git\+)?(?:https?://|ssh://git@|git://|git@)?(?:www\.)?github\.com[:/]+"
                  r"([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})", re.I)
_SHORT = r"['\"]?([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})['\"]?(?=\s|$)"
_SPLIT = re.compile(r"\r?\n|;|&&|\|\||\|")
_GIT = r"\bgit(?:\.exe)?(?:\s+-[Cc]\s+(?:\"[^\"]*\"|'[^']*'|\S+)|\s+-c\s+\S+|\s+--?[\w-]+(?:=\S+)?)*\s+"
_CLONE = re.compile(_GIT + r"clone\b", re.I)
_GH_CLONE = re.compile(r"\bgh(?:\.exe)?\s+repo\s+clone\s+" + _SHORT, re.I)
_FETCH = re.compile(_GIT + r"(?:fetch|pull)\b", re.I)
_MP_ADD = re.compile(r"\bplugin\s+marketplace\s+add\b", re.I)
_MP_ADD_SHORT = re.compile(r"\bplugin\s+marketplace\s+add\s+" + _SHORT, re.I)
_MP_UPDATE = re.compile(r"\bplugin\s+marketplace\s+update\s+['\"]?([A-Za-z0-9._-]{1,100})", re.I)
_INSTALL = re.compile(r"\bplugin\s+install\s+['\"]?[A-Za-z0-9._-]{1,100}@([A-Za-z0-9._-]{1,100})", re.I)
_PIP = re.compile(r"\b(?:uv|uvx|pip3?|pipx)(?:\.exe)?\b", re.I)
_SLASH = re.compile(r"<command-name>/plugin</command-name>\s*<command-args>([^<]{0,500})</command-args>")


def _strip_git(name: str) -> str:
    return name[:-4] if name.lower().endswith(".git") else name


class Known:
    """The owner's tracked repos. Lookup is case-insensitive and returns the canonical `owner/name`."""

    def __init__(self, repos):
        self.full = {r.lower(): r for r in repos if isinstance(r, str) and r.count("/") == 1}
        names: dict[str, list[str]] = {}
        for r in self.full.values():
            names.setdefault(r.split("/")[1].lower(), []).append(r)
        self.by_name = {k: v[0] for k, v in names.items() if len(v) == 1}   # an ambiguous name maps to nothing

    def __bool__(self):
        return bool(self.full)

    def repo(self, owner: str, name: str) -> str | None:
        return self.full.get(f"{owner}/{_strip_git(name).rstrip('.')}".lower())

    def name(self, name: str) -> str | None:
        return self.by_name.get(_strip_git(name).lower())


def _urls(seg: str, known: Known) -> list[str]:
    return [r for m in _URL.finditer(seg) if (r := known.repo(m.group(1), m.group(2)))]


def match(cmd: str, known: Known) -> list[tuple[str, str]]:
    """(repo, kind) for each fetch of a tracked repo in one command. The command is not kept."""
    if not isinstance(cmd, str) or not known:
        return []
    out = []
    for seg in _SPLIT.split(cmd):
        if not seg.strip():
            continue
        if _CLONE.search(seg):
            out += [(r, "clone") for r in _urls(seg, known)]
        elif m := _GH_CLONE.search(seg):
            r = known.repo(m.group(1), m.group(2))
            out += [(r, "clone")] if r else []
        elif _FETCH.search(seg):
            out += [(r, "fetch") for r in _urls(seg, known)]
        elif _MP_ADD.search(seg):
            hits = _urls(seg, known)
            if not hits and (m := _MP_ADD_SHORT.search(seg)):
                hits = [r] if (r := known.repo(m.group(1), m.group(2))) else []
            out += [(r, "plugin_add") for r in hits]
        elif m := _MP_UPDATE.search(seg):
            out += [(r, "plugin_update")] if (r := known.name(m.group(1))) else []
        elif m := _INSTALL.search(seg):
            out += [(r, "plugin_install")] if (r := known.name(m.group(1))) else []
        elif "git+" in seg.lower() and _PIP.search(seg):
            out += [(r, "pip") for r in _urls(seg, known)]
    return out


def utc_day(ts: str) -> str | None:
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%d")


def hits_in_line(d: dict, known: Known) -> list[tuple[str, str, str, str]]:
    """(id, day, repo, kind) for one parsed log line. The id is the tool call's id (or the line's uuid for a slash
    command), used only to skip lines a resumed session copied."""
    day = utc_day(d.get("timestamp")) if isinstance(d.get("timestamp"), str) else None
    if not day:
        return []
    msg = d.get("message") or {}
    content = msg.get("content")
    out = []
    if d.get("type") == "assistant" and isinstance(content, list):
        for i, b in enumerate(content):
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in SHELL_TOOLS:
                inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                for j, (repo, kind) in enumerate(match(inp.get("command"), known)):
                    out.append((f"{b.get('id') or d.get('uuid')}#{i}.{j}", day, repo, kind))
    elif d.get("type") == "user":
        text = content if isinstance(content, str) else " ".join(
            b.get("text", "") for b in content or [] if isinstance(b, dict) and isinstance(b.get("text"), str)) \
            if isinstance(content, list) else ""
        if "<command-name>/plugin</command-name>" in text:
            for k, m in enumerate(_SLASH.finditer(text)):
                for j, (repo, kind) in enumerate(match("claude plugin " + m.group(1), known)):
                    out.append((f"{d.get('uuid')}#{k}.{j}", day, repo, kind))
    return out


def session_hash(sid: str) -> str:
    """A claude.ai session id is never stored, only this."""
    return hashlib.sha256(sid.encode("ascii", "replace")).hexdigest()[:24]


def local_session_ids(d: dict) -> list[str]:
    """The claude.ai session id a local log line names in its two structured places (no text is searched)."""
    url = None
    if d.get("type") == "attachment" and isinstance(d.get("attachment"), dict):
        if d["attachment"].get("type") == "remote_session_change":
            url = d["attachment"].get("url")
    elif d.get("type") == "system" and d.get("subtype") == "bridge_status":
        url = d.get("url")
    return SESSION_RX.findall(url) if isinstance(url, str) else []


# cheap byte filters: most lines are skipped without being parsed
_NEEDLES = (b"github.com", b"marketplace", b"plugin install", b"repo clone", b"remote_session_change", b"bridge_status")


def scan(con: sqlite3.Connection, projects: Path, known: Known) -> dict:
    """Incremental, read-only pass over the logs. Returns counts of what it did (no content)."""
    from .collector import log_files   # the same file set the usage collector reads
    stats = dict(files=0, read=0, hits=0, new=0, sessions=0)
    if not known or not projects.is_dir():
        return stats   # nothing to match against: leave the offsets alone so a later run still sees these lines
    if not con.execute("SELECT 1 FROM cc_local_sessions WHERE h=?", (BACKFILL,)).fetchone():
        # issue #21: files read before session ids were noted are read once more; own_clone_seen keeps the clone
        # counts from doubling
        con.execute("DELETE FROM own_clone_files")
        con.execute("INSERT INTO cc_local_sessions VALUES (?)", (BACKFILL,))
        con.commit()
    for path in log_files(projects):
        stats["files"] += 1
        try:
            st = path.stat()
            row = con.execute("SELECT size, mtime, offset FROM own_clone_files WHERE path=?", (str(path),)).fetchone()
            offset = 0
            if row:
                if row[0] == st.st_size and row[1] == st.st_mtime:
                    continue
                offset = row[2] if st.st_size >= row[2] else 0
            stats["read"] += 1
            with open(path, "rb") as fh:   # read-only, never modified
                fh.seek(offset)
                for raw in fh:
                    if not raw.endswith(b"\n"):
                        break
                    offset += len(raw)
                    if not any(n in raw for n in _NEEDLES):
                        continue
                    try:
                        d = json.loads(raw)
                    except ValueError:
                        continue
                    for hid, day, repo, kind in hits_in_line(d, known):
                        stats["hits"] += 1
                        if con.execute("INSERT OR IGNORE INTO own_clone_seen VALUES (?)", (hid,)).rowcount:
                            stats["new"] += 1
                            con.execute("INSERT INTO own_clones VALUES (?,?,?,1) ON CONFLICT(day, repo, kind) "
                                        "DO UPDATE SET count = count + 1", (day, repo, kind))
                    for sid in local_session_ids(d):
                        stats["sessions"] += con.execute("INSERT OR IGNORE INTO cc_local_sessions VALUES (?)",
                                                         (session_hash(sid),)).rowcount
                    del d
            con.execute("INSERT OR REPLACE INTO own_clone_files VALUES (?,?,?,?)",
                        (str(path), st.st_size, st.st_mtime, offset))
            con.commit()
        except OSError:
            continue
    return stats


def load(con: sqlite3.Connection, since: str = "0000") -> dict[tuple[str, str], dict[str, int]]:
    """{(day, repo): {kind: count}} from `since` (a UTC day) on."""
    out: dict[tuple[str, str], dict[str, int]] = {}
    for day, repo, kind, n in con.execute("SELECT day, repo, kind, count FROM own_clones WHERE day >= ?", (since,)):
        out.setdefault((day, repo), {})[kind] = n
    return out


# --- the estimate (pure) --------------------------------------------------------------------------------------------

BOT_MIN_COUNT = 20     # a day with at least this many clones ...
BOT_RATIO = 5          # ... and at least this many clones per unique cloner looks like automation (ADR-0011)


def ours(kinds: dict[str, int] | None) -> int:
    return sum(n for k, n in (kinds or {}).items() if k in SUBTRACT)


def estimate(count: int, uniques: int, kinds: dict[str, int] | None) -> dict:
    """Outside clones on one day. From the totals: count minus our clones. From the uniques: our PC is assumed to be one
    unique cloner on a day we cloned. Both are estimates, never below zero."""
    o = ours(kinds)
    return dict(ours=o, activity=sum((kinds or {}).values()), outside=max(0, count - o),
                outside_uniques=max(0, uniques - 1) if o else uniques,
                bot=count >= BOT_MIN_COUNT and count >= BOT_RATIO * max(uniques, 1))
