"""issue #23 (ADR-0015): the owner's prompt log. Synthetic logs only: the real logs are never read by tests."""
import json
import socket
import sqlite3
import subprocess
import threading
import time
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from moni_token import mapserver, promptlog as pl, promptpage
from moni_token.collector import collect as collect_usage
from moni_token.db import connect as connect_usage
from moni_token.redact import redact
from moni_token.settings import PromptLogParams, load_prompt_log_params, set_prompt_log_enabled

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "docs" / "mnemento-schemas"
NOW = 1_797_000_000_000   # 2026-12-11
KEEP = "KEEP-ME-PROMPT-"           # text that must be stored
DROP = "MUST-NOT-BE-STORED-"       # text that must never reach promptlog.db


class Log:
    def __init__(self, root: Path):
        self.root, self.n = root, 0

    def path(self, project="E--proj", session="s1", agent=None) -> Path:
        p = self.root / project / (f"{session}/subagents/agent-{agent}.jsonl" if agent else f"{session}.jsonl")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def uid(self):
        self.n += 1
        return f"00000000-0000-0000-0000-{self.n:012d}"

    def user(self, ts, content, session="s1", origin="human", source="typed", **extra):
        d = {"type": "user", "uuid": self.uid(), "timestamp": ts, "sessionId": session, "cwd": "E:\\work\\proj",
             "isSidechain": False, "userType": "external", "message": {"role": "user", "content": content}}
        if origin is not None:
            d["origin"] = {"kind": origin}
        if source:
            d["promptSource"] = source
        d.update(extra)
        return d

    def assistant(self, msg_id, ts, session="s1", tools=(), out=100, cr=5000):
        return {"type": "assistant", "uuid": self.uid(), "timestamp": ts, "sessionId": session, "cwd": "E:\\work\\proj",
                "isSidechain": False, "message": {"id": msg_id, "model": "claude-opus-5", "role": "assistant",
                "content": [{"type": "text", "text": DROP + "answer"}] + [
                    {"type": "tool_use", "id": f"t_{msg_id}_{i}", "name": n, "input": {"command": DROP + "cmd"}}
                    for i, n in enumerate(tools)],
                "usage": {"input_tokens": 10, "output_tokens": out, "cache_read_input_tokens": cr,
                          "cache_creation_input_tokens": 0}}}

    def write(self, path, *recs):
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MONI_TOKEN_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MNEMENTO_DB", raising=False)
    return tmp_path / "home"


@pytest.fixture
def log(tmp_path):
    return Log(tmp_path / "projects")


def enable(home: Path, extra: str = ""):
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text("[prompt_log]\nenabled = true\n" + extra, encoding="utf-8")


def dump(con) -> str:
    return "\n".join(con.iterdump())


def every_kind(log: Log) -> Path:
    """One file with each kind of line the filter must keep or drop."""
    p = log.path()
    log.write(p,
              log.user("2026-12-10T01:00:00.000Z", KEEP + "typed"),
              log.assistant("m1", "2026-12-10T01:00:05.000Z", tools=["Read", "Grep"]),
              log.user("2026-12-10T01:00:06.000Z", [{"type": "tool_result", "tool_use_id": "t_m1_0",
                                                     "content": DROP + "tool-result"}], origin=None, source=None,
                       toolUseResult={"stdout": DROP + "stdout"}, sourceToolAssistantUUID="x"),
              log.user("2026-12-10T01:00:07.000Z", "<system-reminder>" + DROP + "reminder</system-reminder>",
                       origin=None, source=None, isMeta=True),
              log.user("2026-12-10T01:00:08.000Z", "<command-message>loop</command-message>\n<command-name>/loop"
                       "</command-name>\n<command-args>30m " + KEEP + "slash</command-args>", source=None),
              log.user("2026-12-10T01:00:08.500Z", DROP + "skill body the harness injected", origin=None,
                       source=None, isMeta=True),
              log.user("2026-12-10T01:00:08.700Z", "<command-name>/foo</command-name><command-args>" + DROP
                       + "peer-args</command-args>", origin="peer", source="system"),
              log.user("2026-12-10T01:00:09.000Z", "<local-command-stdout>" + DROP + "local-out</local-command-stdout>",
                       origin=None, source=None),
              log.user("2026-12-10T01:00:10.000Z", "<bash-input>" + DROP + "bash</bash-input>", origin=None, source=None),
              log.user("2026-12-10T01:00:11.000Z", "<task-notification>" + DROP + "task</task-notification>",
                       origin="task-notification", source="system"),
              log.user("2026-12-10T01:00:12.000Z", DROP + "peer message", origin="peer", source="system", isMeta=True),
              log.user("2026-12-10T01:00:13.000Z", "<user-prompt-submit-hook>" + DROP + "hook</user-prompt-submit-hook>",
                       source=None),
              log.user("2026-12-10T01:00:14.000Z", [{"type": "text", "text": "[Request interrupted by user]"}],
                       origin=None, source=None),
              log.user("2026-12-10T01:00:15.000Z", DROP + "skill body", origin=None, source=None, isMeta=True,
                       sourceToolUseID="toolu_1"),
              log.user("2026-12-10T01:00:16.000Z", DROP + "sidechain", isSidechain=True),
              {"type": "ai-title", "sessionId": "s1", "aiTitle": "First title"},
              log.user("2026-12-10T02:00:00.000Z", KEEP + "queued", source="queued"),
              {"type": "ai-title", "sessionId": "s1", "aiTitle": "First title"},
              {"type": "ai-title", "sessionId": "s1", "aiTitle": "Second title"},
              log.user("2026-12-10T03:00:00.000Z", KEEP + "summary of the session", origin=None, source=None,
                       isCompactSummary=True, isVisibleInTranscriptOnly=True),
              {"type": "custom-title", "sessionId": "s1", "customTitle": "My own title"},
              {"type": "pr-link", "sessionId": "s1", "prNumber": 7, "prRepository": "reddol18/proj",
               "prUrl": "https://github.com/reddol18/proj/pull/7", "timestamp": "2026-12-10T03:30:00.000Z"},
              log.user("2026-12-10T04:00:00.000Z", [{"type": "text", "text": KEEP + "with image"},
                                                    {"type": "image", "source": {"type": "base64", "data": "AAAA"}}]),
              log.assistant("m2", "2026-12-10T04:00:03.000Z", tools=["Edit"]))
    sub = log.path(agent="a1")   # a subagent's prompt was written by Claude, not by the human
    log.write(sub, log.user("2026-12-10T01:00:20.000Z", DROP + "agent prompt", origin=None, source=None,
                            isSidechain=True, agentId="a1"))
    return p


# --- what is stored -------------------------------------------------------------------------------------------------

def test_only_human_prompts_and_claude_codes_own_summaries_are_stored(home, log):
    every_kind(log)
    con = pl.connect(home / "promptlog.db")
    s = pl.collect(con, log.root, NOW)
    assert s.new == {"prompt": 4, "ai_title": 2, "custom_title": 1, "compact_summary": 1, "pr_link": 1}
    kinds = dict(con.execute("SELECT kind, COUNT(*) FROM entries GROUP BY kind").fetchall())
    assert kinds == s.new
    sources = sorted(r[0] for r in con.execute("SELECT source FROM entries WHERE kind='prompt'"))
    assert sources == ["queued", "slash_command", "typed", "typed"]
    assert con.execute("SELECT text FROM entries WHERE source='slash_command'").fetchone() == (f"/loop 30m {KEEP}slash",)
    assert con.execute("SELECT images FROM entries WHERE text LIKE '%with image'").fetchone() == (1,)
    assert con.execute("SELECT project FROM entries WHERE kind='prompt' LIMIT 1").fetchone() == ("proj",)
    text = dump(con)
    assert DROP not in text, "an excluded entry reached the prompt log"
    assert text.count(KEEP) >= 4
    pr = con.execute("SELECT text, meta FROM entries WHERE kind='pr_link'").fetchone()
    assert pr[0] == "https://github.com/reddol18/proj/pull/7" and json.loads(pr[1]) == {"repo": "reddol18/proj",
                                                                                      "number": 7}
    con.close()


def test_extract_rejects_each_excluded_shape():
    base = {"type": "user", "uuid": "u", "timestamp": "2026-12-10T01:00:00Z", "sessionId": "s",
            "origin": {"kind": "human"}, "message": {"content": "hello"}}
    assert pl.extract(base)["kind"] == "prompt"
    bad = [{**base, "isMeta": True}, {**base, "isSidechain": True}, {**base, "agentId": "a"},
           {**base, "origin": {"kind": "peer"}}, {**base, "origin": {"kind": "coordinator"}},
           {**base, "origin": {"kind": "task-notification"}}, {**base, "origin": "human"},
           {**base, "toolUseResult": {}}, {**base, "sourceToolUseID": "t"},
           {**base, "message": {"content": [{"type": "tool_result", "content": "x"}]}},
           {**base, "origin": {"kind": "peer"}, "message": {"content": "<command-name>/x</command-name>"}},
           {**base, "isMeta": True, "message": {"content": "<command-name>/x</command-name>"}},
           {**base, "message": {"content": "<command-name>not a name!</command-name>"}},
           {**base, "message": {"content": "<command-message>x</command-message>"}},
           {**base, "message": {"content": "<local-command-caveat>x</local-command-caveat>"}},
           {**base, "message": {"content": "<local-command-stdout>x</local-command-stdout>"}},
           {**base, "message": {"content": "  "}}, {**base, "type": "assistant"}, {**base, "type": "attachment"},
           {**{k: v for k, v in base.items() if k != "origin"}, "message": {"content": "[Request interrupted by user]"}}]
    for d in bad:
        assert pl.extract(d) is None, d
    old = {k: v for k, v in base.items() if k != "origin"}   # logs from before `origin` existed
    assert pl.extract(old)["source"] == "unknown"
    assert pl.extract({**base, "message": {"content": "<div>html I typed</div>"}})["kind"] == "prompt"


def test_slash_commands_keep_only_name_and_arguments():
    base = {"type": "user", "uuid": "u", "timestamp": "2026-12-10T01:00:00Z", "sessionId": "s",
            "origin": {"kind": "human"}}
    cases = {
        "<command-message>loop</command-message>\n<command-name>/loop</command-name>\n"
        "<command-args>30m 대기 처리</command-args>": "/loop 30m 대기 처리",
        "<command-message>review</command-message>\n<command-name>/review</command-name>": "/review",
        "<command-name>/clear</command-name>\n<command-message>clear</command-message>\n"
        "<command-args></command-args>": "/clear",
        "<command-message>p:skill</command-message><command-name>p:skill</command-name>"
        "<command-args>  a b  </command-args>\n" + DROP + "anything else in the line": "/p:skill a b",
    }
    for content, want in cases.items():
        e = pl.extract({**base, "message": {"content": content}})
        assert e and e["kind"] == "prompt" and e["source"] == "slash_command" and e["text"] == want, content
    old = {k: v for k, v in base.items() if k != "origin"}   # before `origin`: still the human's command
    assert pl.extract({**old, "message": {"content": "<command-name>/model</command-name>"}})["text"] == "/model"


def test_one_project_name_per_session_from_its_first_cwd(home, log):
    p = log.path(session="s9")
    a = log.user("2026-12-10T01:00:00.000Z", KEEP + "one", session="s9")
    b = log.user("2026-12-10T01:01:00.000Z", KEEP + "two", session="s9")
    a["cwd"], b["cwd"] = "E:\\work\\alpha", "E:\\work\\alpha\\sub"
    log.write(p, {"type": "file-history-snapshot", "messageId": "x"}, a, b)
    con = pl.connect(home / "promptlog.db")
    pl.collect(con, log.root, NOW)
    # entries keep the line's own folder (append-only), every read shows the session's starting folder
    assert sorted(r[0] for r in con.execute("SELECT project FROM entries")) == ["alpha", "sub"]
    assert pl.projects(con) == [("alpha", 2)]
    cond, args = pl.where(con, "alpha")
    assert [r["project"] for r in pl.rows(con, cond, args)] == ["alpha", "alpha"]
    assert pl.total(con, *pl.where(con, "sub")) == 0
    con.close()


def test_existing_rows_get_the_session_name_and_mnemento_waits_for_it(home, log):
    p = log.path(session="s8")
    a = log.user("2026-12-10T01:00:00.000Z", KEEP + "one", session="s8")
    b = log.user("2026-12-10T01:01:00.000Z", KEEP + "two", session="s8")
    a["cwd"], b["cwd"] = "E:\\work\\beta", "E:\\work\\other"
    log.write(p, a, b)
    con = pl.connect(home / "promptlog.db")
    pl.collect(con, log.root, NOW)
    con.execute("INSERT OR REPLACE INTO stats SELECT uuid, 0, 0, 0, 0, 0, NULL, 1, 0 FROM entries")   # final
    con.execute("DELETE FROM session_project")   # a DB from before the mapping existed
    con.commit()
    assert {r[0] for r in pl.projects(con)} == {"beta", "other"}
    assert pl.mnemento_rows(con) == []           # never sent with a per-line name
    pl.collect(con, log.root, NOW)               # the file is unchanged, the name is settled anyway
    assert pl.projects(con) == [("beta", 2)]
    assert [r["project"] for _, r in pl.mnemento_rows(con)] == ["beta", "beta"]
    p.unlink()                                   # the log is gone: the earliest row's folder is used
    con.execute("DELETE FROM session_project")
    con.commit()
    pl.collect(con, log.root, NOW)
    assert pl.projects(con) == [("beta", 2)]
    con.close()


def test_slash_commands_backfilled_once_without_duplicates_or_deleted_ones(home, log):
    p = log.path()
    slash = [log.user(f"2026-12-10T01:00:0{i}.000Z", f"<command-message>c{i}</command-message><command-name>/c{i}"
                      f"</command-name><command-args>{KEEP}{i}</command-args>", source=None) for i in range(3)]
    log.write(p, log.user("2026-12-10T00:59:00.000Z", KEEP + "typed"), *slash)
    con = pl.connect(home / "promptlog.db")
    pl.collect(con, log.root, NOW)
    # pretend an older version read the file: slash commands were not kept, one of them was "deleted" since
    con.executescript("DROP TRIGGER entries_append_only;")
    con.execute("DELETE FROM entries WHERE source = 'slash_command'")
    con.executescript(pl.SCHEMA)
    con.execute("INSERT INTO deleted VALUES (?, 0)", (slash[1]["uuid"],))
    con.execute("UPDATE meta SET v = '1' WHERE k = 'extract_version'")
    con.commit()
    s = pl.collect(con, log.root, NOW)
    assert s.new == {"prompt": 2} and s.skipped_deleted == 1 and s.duplicates == 1
    assert sorted(r[0] for r in con.execute("SELECT text FROM entries WHERE source='slash_command'")) == \
        [f"/c0 {KEEP}0", f"/c2 {KEEP}2"]
    s = pl.collect(con, log.root, NOW)           # once only
    assert s.files_read == 0 and not s.new
    con.close()


def test_append_only_and_no_duplicates_on_re_read(home, log):
    p = every_kind(log)
    con = pl.connect(home / "promptlog.db")
    pl.collect(con, log.root, NOW)
    n = con.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    s = pl.collect(con, log.root, NOW)            # unchanged file: not even read
    assert s.files_read == 0 and not s.new
    con.execute("DELETE FROM files")              # forget the offsets: everything is read again
    s = pl.collect(con, log.root, NOW)
    assert not s.new and s.duplicates == n + 1    # + the repeated "First title" line
    log.write(p, {"type": "ai-title", "sessionId": "s1", "aiTitle": "Second title"},
              log.user("2026-12-10T05:00:00.000Z", KEEP + "later"))
    s = pl.collect(con, log.root, NOW)            # only the new lines; a repeated title adds nothing
    assert s.new == {"prompt": 1} and con.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == n + 1
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("UPDATE entries SET text = 'x'")
    con.close()


def test_title_history_is_kept(home, log):
    every_kind(log)
    con = pl.connect(home / "promptlog.db")
    pl.collect(con, log.root, NOW)
    sid = "s1"
    m = pl.sessions_meta(con, [sid])[sid]
    assert [x["text"] for x in m["titles"]] == ["First title", "Second title", "My own title"]
    assert m["title"]["text"] == "My own title"   # the user's own title wins
    ts = [x["ts_ms"] for x in m["titles"]]
    assert ts == sorted(ts) and ts[0] == pl.ts_to_ms("2026-12-10T01:00:16.000Z")   # last time logged before it
    con.close()


def test_survives_deletion_of_the_source_jsonl(home, log):
    p = every_kind(log)
    con = pl.connect(home / "promptlog.db")
    pl.collect(con, log.root, NOW)
    before = dump(con).count(KEEP)
    p.unlink()
    for sub in log.root.rglob("*.jsonl"):
        sub.unlink()
    s = pl.collect(con, log.root, NOW)
    assert not s.new and dump(con).count(KEEP) == before
    con.close()


def test_explicit_delete_leaves_a_tombstone(home, log):
    every_kind(log)
    con = pl.connect(home / "promptlog.db")
    pl.collect(con, log.root, NOW)
    (u,) = con.execute("SELECT uuid FROM entries WHERE text LIKE '%queued'").fetchone()
    assert pl.delete(con, uuids=[u], now_ms=NOW) == 1
    con.execute("DELETE FROM files")
    s = pl.collect(con, log.root, NOW)            # a re-read does not bring it back
    assert s.skipped_deleted == 1 and not s.new
    assert con.execute("SELECT COUNT(*) FROM entries WHERE uuid=?", (u,)).fetchone()[0] == 0
    assert pl.delete(con, session="s1", now_ms=NOW) == 8
    assert con.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM entries_fts WHERE entries_fts MATCH '\"KEEP\"'").fetchone()[0] == 0
    con.close()


# --- secrets --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("secret,kind", [
    ("sk-ant-api03-" + "A" * 40, "anthropic_key"),
    ("sk-proj-" + "b" * 40, "openai_key"),
    ("AKIAIOSFODNN7EXAMPLE", "aws_access_key"),
    ("ghp_" + "c" * 36, "github_token"),
    ("github_pat_" + "d" * 40, "github_token"),
    ("xoxb-1234567890-abcdefghij", "slack_token"),
    ("AIza" + "e" * 35, "google_api_key"),
    ("hf_" + "f" * 34, "huggingface_token"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U", "jwt"),
])
def test_known_secret_shapes_are_masked(secret, kind):
    out, n = redact(f"please use {secret} for this")
    assert secret not in out and n == {kind: 1} and f"[REDACTED:{kind}]" in out and out.startswith("please use ")


def test_masking_keeps_the_sentence_and_counts():
    text = ("aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\n"
            "curl -H 'Authorization: Bearer abcdefghijklmnop1234567890' https://user:hunter2pass@example.com/x\n"
            "password=SuperSecret99 and api_key: 'k-1234567890'\n"
            "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nIBAAK\n-----END RSA PRIVATE KEY-----\nend")
    out, n = redact(text)
    for s in ("wJalrXUtnFEMI", "abcdefghijklmnop1234567890", "hunter2pass", "SuperSecret99", "k-1234567890", "MIIEow"):
        assert s not in out, s
    assert n == {"aws_secret_key": 1, "bearer_token": 1, "url_password": 1, "secret_assignment": 2, "private_key": 1}
    assert "https://user:[REDACTED:url_password]@example.com/x" in out and out.endswith("end")
    assert redact("an ordinary prompt about tokens: 3 and a path docs/adr/0015-prompt-log.md")[1] == {}


def test_secrets_are_masked_before_storing_and_counted(home, log):
    p = log.path()
    log.write(p, log.user("2026-12-10T01:00:00.000Z", "deploy with sk-ant-api03-" + "Z" * 40 + " and ghp_" + "Y" * 36))
    con = pl.connect(home / "promptlog.db")
    s = pl.collect(con, log.root, NOW)
    assert s.redactions == {"anthropic_key": 1, "github_token": 1}
    assert "Z" * 40 not in dump(con) and "Y" * 36 not in dump(con)
    r = con.execute("SELECT redacted, redactions, orig_len FROM entries").fetchone()
    assert r[0] == 2 and json.loads(r[1]) == {"anthropic_key": 1, "github_token": 1} and r[2] > 80
    assert pl.counts(con)["redactions"] == {"anthropic_key": 1, "github_token": 1}
    con.close()


# --- linkage to moni_token's numbers --------------------------------------------------------------------------------

def test_numbers_until_the_next_prompt(home, log, tmp_path):
    p = log.path()
    log.write(p, log.user("2026-12-10T01:00:00.000Z", KEEP + "one"),
              log.assistant("m1", "2026-12-10T01:00:05.000Z", tools=["Read", "Grep"], out=100, cr=1000),
              log.assistant("m2", "2026-12-10T01:01:05.000Z", tools=["Edit"], out=50, cr=2000),
              log.user("2026-12-10T01:10:00.000Z", KEEP + "two"),
              log.assistant("m3", "2026-12-10T01:10:03.000Z", out=10, cr=500))
    ucon = connect_usage(tmp_path / "usage.db")
    collect_usage(ucon, log.root)
    con = pl.connect(home / "promptlog.db")
    pl.collect(con, log.root, NOW)
    now = pl.ts_to_ms("2026-12-10T01:20:00.000Z")
    pl.refresh_stats(con, ucon, now)
    st = {t: (c, tok, tools, dur, final) for t, c, tok, tools, dur, final in con.execute(
        "SELECT e.text, s.calls, s.tokens, s.tools, s.dur_ms, s.final FROM entries e JOIN stats s ON s.uuid = e.uuid")}
    assert st[KEEP + "one"] == (2, (10 + 100 + 1000) + (10 + 50 + 2000), 3, 65_000, 0)
    assert st[KEEP + "two"] == (1, 10 + 10 + 500, 0, 3000, 0)
    pl.refresh_stats(con, ucon, now + 2 * 86_400_000)   # later: both final, frozen
    assert {f for (f,) in con.execute("SELECT final FROM stats")} == {1}
    ucon.execute("DELETE FROM calls")                   # usage.db rebuilt from fewer logs: numbers are kept
    con.execute("UPDATE stats SET final = 0")
    pl.refresh_stats(con, ucon, now + 3 * 86_400_000)
    assert con.execute("SELECT calls FROM stats JOIN entries USING (uuid) WHERE text = ?", (KEEP + "one",)
                       ).fetchone() == (2,)
    con.close()
    ucon.close()


# --- off by default -------------------------------------------------------------------------------------------------

def test_off_by_default_opens_nothing(home, log, tmp_path, monkeypatch):
    from moni_token import alerts
    from moni_token.cli import main
    every_kind(log)
    home.mkdir(parents=True)
    assert load_prompt_log_params().enabled is False
    assert pl.run(log.root, None, NOW) is None
    monkeypatch.setattr(alerts, "desktop_notify", lambda t, b: True)
    assert main(["--db", str(tmp_path / "u.db"), "--projects", str(log.root), "check"]) == 0
    assert not (home / "promptlog.db").exists()


def test_enable_disable_rewrites_only_its_line(home):
    home.mkdir(parents=True)
    (home / "config.toml").write_text('[spike]\nfloor_usd = 12.14   # keep\n\n[gh_traffic]\nenabled = true\n'
                                      'mnemento_db = "C:/m.db"\n', encoding="utf-8")
    set_prompt_log_enabled(True)
    p = load_prompt_log_params()
    assert p.enabled and p.mnemento_db == "C:/m.db"   # falls back to [gh_traffic]'s Mnemento settings
    set_prompt_log_enabled(False)
    text = (home / "config.toml").read_text(encoding="utf-8")
    assert "floor_usd = 12.14   # keep" in text and "[prompt_log]" in text and not load_prompt_log_params().enabled


# --- no network, no LLM ---------------------------------------------------------------------------------------------

@pytest.fixture
def no_network(monkeypatch):
    def guard(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket, "create_connection", guard)
    monkeypatch.setattr(socket, "getaddrinfo", guard)
    monkeypatch.setattr(subprocess, "run", guard)
    monkeypatch.setattr(subprocess, "Popen", guard)


def test_collector_and_cli_work_offline_and_start_no_process(home, log, tmp_path, capsys, no_network):
    from moni_token.cli import main
    every_kind(log)
    enable(home, 'mnemento = false\n')
    args = ["--db", str(tmp_path / "u.db"), "--projects", str(log.root), "prompts"]
    for action in (["collect"], ["status"], ["list", "--search", "queued"], ["list", "--project", "proj"],
                   ["delete", "--session", "s1"], ["sync-mnemento"]):
        rc = main(args + action)
        assert rc in (0, 1), action
    out = capsys.readouterr().out
    assert "prompt 4" in out and "1 matching" in out and "would be deleted" in out
    assert pl.run(log.root, None, NOW) is not None


def test_new_modules_name_no_llm_path():
    src = ROOT / "src" / "moni_token"
    for name in ("promptlog.py", "promptpage.py", "redact.py"):
        text = (src / name).read_text(encoding="utf-8")
        for bad in ("import anthropic", "api.anthropic.com", "claude -p", "ingest_preview", "ingest_apply", "Keeper", "record_series", "import subprocess",
                    "urllib.request", "http.client"):
            assert bad not in text, (name, bad)


# --- Mnemento copy --------------------------------------------------------------------------------------------------

def fake_mnemento_db(path: Path, types=()) -> Path:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE schemas (name TEXT, version INTEGER, definition TEXT)")
    for t in types:
        con.execute("INSERT INTO schemas VALUES (?, 1, ?)", (t, json.dumps({"kind": "series"})))
    con.commit()
    con.close()
    return path


class Writer:
    """Stands in for Mnemento's interpreter running mnemento_writer.py."""

    def __init__(self, reply=None, boom=False):
        self.calls, self.reply, self.boom = [], reply, boom

    def __call__(self, cmd, **kw):
        if self.boom:
            raise OSError("cannot start")
        payload = json.loads(kw["input"])
        self.calls.append(payload)
        rows = payload["batches"][0]["rows"]
        out = self.reply or {"ok": True, "results": [{"type": "cc_prompt_log", "batch_id": f"batch_{len(self.calls)}",
                                                      "inserted": len(rows), "updated": 0, "unchanged": 0}]}
        return subprocess.CompletedProcess(cmd, 0, (json.dumps(out) + "\n").encode(), b"")


def params(db, **kw):
    return PromptLogParams(**{**dict(enabled=True, mnemento_db=str(db), mnemento_python=__import__("sys").executable),
                              **kw})


def test_mnemento_skipped_cleanly_when_the_type_is_not_registered(home, log, tmp_path):
    every_kind(log)
    db = fake_mnemento_db(tmp_path / "m.db", types=("gh_repo_traffic",))
    w = Writer()
    r = pl.run(log.root, None, NOW, p=params(db), writer_run=w, db=home / "promptlog.db")
    assert r["mnemento"]["code"] == "NotRegistered" and w.calls == []          # no process started
    con = pl.connect(home / "promptlog.db")
    assert con.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 9         # the local write happened
    assert "not registered" in pl.mnemento_status_line(con)
    con.close()
    assert pl.sync_mnemento(pl.connect(home / "promptlog.db"), params(tmp_path / "none.db"), NOW)["code"] == "DbNotFound"
    assert pl.sync_mnemento(pl.connect(home / "promptlog.db"), params(""), NOW)["code"] == "NoDb"


def test_mnemento_copy_once_with_stable_ids(home, log, tmp_path):
    every_kind(log)
    db = fake_mnemento_db(tmp_path / "m.db", types=("cc_prompt_log",))
    w = Writer()
    con = pl.connect(home / "promptlog.db")
    pl.collect(con, log.root, NOW)
    # prompts wait for final numbers (none yet: no stats); titles, summaries and PR links go now
    r = pl.sync_mnemento(con, params(db), NOW, writer_run=w)
    assert r["code"] == "Written" and len(w.calls) == 1
    rows = w.calls[0]["batches"][0]["rows"]
    assert {x["kind"] for x in rows} == {"ai_title", "custom_title", "compact_summary", "pr_link"}
    assert all(x["entry_id"] and x["at"].endswith("+00:00") and None not in x.values() for x in rows)
    pl.refresh_stats(con, connect_usage(tmp_path / "u.db"), NOW + 30 * 86_400_000)   # prompts become final
    r = pl.sync_mnemento(con, params(db), NOW, writer_run=w)
    rows2 = w.calls[1]["batches"][0]["rows"]
    assert {x["kind"] for x in rows2} == {"prompt"} and len(rows2) == 4
    assert not ({x["entry_id"] for x in rows} & {x["entry_id"] for x in rows2})   # nothing sent twice
    r = pl.sync_mnemento(con, params(db), NOW, writer_run=w)
    assert r["code"] == "Nothing" and len(w.calls) == 2                           # no empty batch, no process
    con.close()


def test_local_write_is_unaffected_by_a_mnemento_failure(home, log, tmp_path):
    every_kind(log)
    db = fake_mnemento_db(tmp_path / "m.db", types=("cc_prompt_log",))
    for w in (Writer(boom=True), Writer(reply={"ok": False, "code": "Rejected"})):
        r = pl.run(log.root, None, NOW, p=params(db, mnemento_every_min=0), writer_run=w, db=home / "promptlog.db")
        assert r["mnemento"]["ok"] is False
    con = pl.connect(home / "promptlog.db")
    assert con.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 9
    assert con.execute("SELECT COUNT(*) FROM mnemento_sync").fetchone()[0] == 0   # retried next time
    con.close()


def _mnemento_python():
    from test_gh_traffic import MPY
    return MPY


@pytest.mark.skipif(_mnemento_python() is None, reason="Mnemento is not installed next to this repo")
def test_real_mnemento_temp_db_skip_then_write_then_no_duplicates(home, log, tmp_path):
    """Against a temporary Mnemento DB (never the live one): unregistered -> nothing; registered -> one batch;
    a second copy of the same entries changes nothing."""
    from test_gh_traffic import _mnemento
    mpy = _mnemento_python()
    every_kind(log)
    con = pl.connect(home / "promptlog.db")
    pl.collect(con, log.root, NOW)
    bare = tmp_path / "bare.db"
    _mnemento("import sys; from mnemento import Ledger; Ledger.open(sys.argv[1]).close()", bare)
    p = params(bare, mnemento_python=mpy)
    assert pl.sync_mnemento(con, p, NOW)["code"] == "NotRegistered"
    reg = tmp_path / "reg.db"
    _mnemento("import sys, json; from mnemento import Ledger; l = Ledger.open(sys.argv[1]);"
              "l.schemas.register(json.load(open(sys.argv[2], encoding='utf-8'))); l.close()", reg,
              SCHEMAS / "cc_prompt_log.json")
    p = params(reg, mnemento_python=mpy)
    r = pl.sync_mnemento(con, p, NOW)
    assert r["code"] == "Written" and r["inserted"] == 5 and r["batch_id"], r
    con.execute("DELETE FROM mnemento_sync")      # pretend the local record of the copy was lost
    r = pl.sync_mnemento(con, p, NOW)
    assert r["code"] == "Written" and r["inserted"] == 0 and r["batch_id"] is None   # unchanged: no batch
    m = sqlite3.connect(reg)
    assert m.execute("SELECT COUNT(*) FROM series_points WHERE type='cc_prompt_log'").fetchone()[0] == 5
    assert m.execute("SELECT COUNT(*) FROM ingest_batches").fetchone()[0] == 1
    m.close()
    con.close()


# --- the page -------------------------------------------------------------------------------------------------------

@pytest.fixture
def server(home, log, tmp_path):
    srv = ThreadingHTTPServer((mapserver.HOST, 0), mapserver.make_handler(tmp_path / "u.db", log.root, "en"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def req(method, path, body=None, headers=None):
        c = HTTPConnection("127.0.0.1", port, timeout=10)
        h = {"Host": f"127.0.0.1:{port}"}
        h.update(headers or {})
        c.request(method, path, json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        return r.status, r.read().decode("utf-8")

    def post(body, token=None):
        h = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}",
             "X-Moni-Token": srv.RequestHandlerClass.token if token is None else token}
        s, d = req("POST", "/api/prompts/delete", body, h)
        return s, json.loads(d) if d.startswith("{") else d
    yield req, post
    srv.shutdown()
    srv.server_close()


def test_page_off_shows_how_to_enable_and_no_tab(server, home, log):
    req, post = server
    every_kind(log)
    s, html = req("GET", "/prompts?lang=en")
    assert s == 200 and "The prompt log is off." in html and 'href="/prompts' not in html.split("</nav>")[0]
    assert not (home / "promptlog.db").exists()
    assert post({"uuid": "x"})[0] == 409


def test_page_timeline_filters_search_and_delete(server, home, log):
    req, post = server
    every_kind(log)
    enable(home)
    s, html = req("GET", "/prompts?lang=en")
    assert s == 200 and 'href="/prompts?lang=en" aria-current=page' in html
    assert html.count('class="row"') == 5 and "My own title" in html and "title history (3)" in html
    assert "vscode://anthropic.claude-code/open?session=s1" in html and "#7" in html
    assert "compaction summary" in html and "<svg" in html and DROP not in html
    s, html = req("GET", "/prompts?lang=en&q=queued")
    assert s == 200 and html.count('class="row"') == 1
    s, html = req("GET", "/prompts?lang=en&q=" + "%ED%94%84%EB%A1%AC")   # a Korean term with no match
    assert s == 200 and html.count('class="row"') == 0
    s, html = req("GET", "/prompts?lang=en&project=proj&from=2026-12-10&to=2026-12-10")
    assert s == 200 and html.count('class="row"') == 5
    s, html = req("GET", "/prompts?lang=en&from=2026-12-11")
    assert html.count('class="row"') == 0
    s, html = req("GET", "/prompts?lang=ko&from=bad&offset=-5")
    assert s == 200 and "프롬프트 기록" in html
    # deleting needs the page's token
    con = pl.connect(home / "promptlog.db")
    (u,) = con.execute("SELECT uuid FROM entries WHERE text LIKE '%queued'").fetchone()
    con.close()
    assert post({"uuid": u}, token="wrong")[0] == 403
    assert post({"uuid": u, "session": "s1"})[0] == 400
    assert post({"uuid": 5})[0] == 400
    s, d = post({"uuid": u})
    assert s == 200 and d == {"deleted": 1}
    assert post({"uuid": u})[0] == 404
    s, html = req("GET", "/prompts?lang=en&q=queued")
    assert html.count('class="row"') == 0


def test_page_renders_without_data():
    html = promptpage.render(promptpage.off(), "en")
    assert "prompt log" in html.lower()


@pytest.mark.skipif(_mnemento_python() is None, reason="Mnemento is not installed next to this repo")
def test_the_proposed_schema_is_a_valid_series_type():
    from test_gh_traffic import _mnemento
    out = _mnemento("import sys, json; from mnemento import Ledger; l = Ledger.open(':memory:');"
                    "s = l.schemas.register(json.load(open(sys.argv[1], encoding='utf-8')));"
                    "print(json.dumps([s.kind, list(s.series_key), s.time_field, s.granularity, list(s.measures)]))",
                    SCHEMAS / "cc_prompt_log.json")
    assert json.loads(out) == ["series", ["entry_id"], "at", "instant", ["chars", "tokens", "tool_calls", "duration_s"]]
