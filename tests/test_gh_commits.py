"""issue #21 (ADR-0012): commit days from `gh api repos/{o}/{r}/commits`, the spike/push observation and the clones
made by the owner's remote Claude Code sessions. No network: gh is faked, samples are synthetic."""
import json
import subprocess
import sys
from datetime import date, datetime, timezone

import pytest

from moni_token import gh_traffic as g
from moni_token import ghcommits as c
from moni_token import ghpage, ownclones
from moni_token.db import connect
from test_gh_traffic import FakeGh, fake_mnemento_db, home, on   # noqa: F401  (fixtures)

NOW = int(datetime(2026, 12, 4, 3, 0, tzinfo=timezone.utc).timestamp() * 1000)
LOCAL_SID = "session_01AAAAAAAAAAAAAAAAAAAAAAAA"
REMOTE_SID = "session_01BBBBBBBBBBBBBBBBBBBBBBBB"
SECRET_MSG = "fix: secret-message-text"


def commit(cdate, adate=None, sid=None, sha="deadbeefcafe1234", who="Secret Author"):
    """One item of GitHub's commits list, with the fields that must never be stored."""
    msg = SECRET_MSG + (f"\n\nCo-Authored-By: Claude <noreply@anthropic.com>\nClaude-Session: "
                        f"https://claude.ai/code/{sid}" if sid else "")
    return {"sha": sha, "html_url": f"https://github.com/o/r/commit/{sha}",
            "author": {"login": "secret-login"}, "committer": {"login": "web-flow"},
            "commit": {"message": msg, "author": {"name": who, "email": "secret@example.com", "date": adate or cdate},
                       "committer": {"name": who, "email": "secret@example.com", "date": cdate}}}


def path(repo, since, page=None):
    return f"repos/{repo}/commits?since={since}T00:00:00Z&per_page=100" + (f"&page={page}" if page else "")


# --- the allowlist ------------------------------------------------------------------------------------------------

def test_guard_accepts_only_the_commits_form():
    for ok in (path("reddol18/demo", "2026-11-20"), path("a-b/c.d", "2026-01-31", 2), path("a/b", "2026-12-01", 3)):
        assert g.guard(["api", ok]) == "api", ok
    for bad in ([path("a/b", "2026-11-20", 4)], [path("a/b", "2026-11-20", 1)], [path("a/b", "2026-13-01")],
                ["repos/a/b/commits"], ["repos/a/b/commits?since=2026-11-20T00:00:00Z"],
                ["repos/a/b/commits?since=2026-11-20T05:00:00Z&per_page=100"],
                ["repos/a/b/commits?since=2026-11-20T00:00:00Z&per_page=50"],
                ["repos/a/b/commits?per_page=100&since=2026-11-20T00:00:00Z"],
                [path("a/b", "2026-11-20") + "&sha=main"], [path("a/b", "2026-11-20") + "&author=x"],
                ["repos/a/b/commits/abc123"], ["repos/a/b/commits?since=2026-11-20T00:00:00Z&per_page=100#x"],
                [path("a/..", "2026-11-20")], ["repos/a/b/pulls?since=2026-11-20T00:00:00Z&per_page=100"],
                [path("a/b", "2026-11-20"), "-X", "POST"], ["-X", "GET", path("a/b", "2026-11-20")],
                [path("a/b", "2026-11-20"), "-f", "since=x"], [path("a/b", "2026-11-20"), "--paginate"],
                ["repos/a/b/traffic/views?since=2026-11-20T00:00:00Z&per_page=100"]):
        with pytest.raises(g.NotAllowed):
            g.guard(["api", *bad])


def test_other_modules_never_build_the_commits_path():
    from pathlib import Path
    src = Path(g.__file__).parent
    for f in src.glob("*.py"):
        if f.name != "gh_traffic.py":
            assert "/commits?since=" not in f.read_text(encoding="utf-8"), f.name


def test_fetch_pages_only_when_full_and_caps_them():
    full = [commit("2026-12-01T10:00:00Z")] * 100
    run = FakeGh(answers={("o/r", "commits"): full})
    items, cut = g.fetch_commits(g.Gh(["gh"], run), "o/r", "2026-11-20")
    assert cut and len(items) == 300 and len(run.calls) == g.COMMIT_PAGES == 3
    assert run.calls[2] == ["api", path("o/r", "2026-11-20", 3)]
    run = FakeGh(answers={("o/r", "commits"): full[:7]})
    items, cut = g.fetch_commits(g.Gh(["gh"], run), "o/r", "2026-11-20")
    assert not cut and len(items) == 7 and run.calls == [["api", path("o/r", "2026-11-20")]]
    assert g.error_code("HTTP 409: Git Repository is empty.") == "Empty"


# --- response -> rows -----------------------------------------------------------------------------------------------

def test_since_day_first_run_and_overlap():
    assert c.since_day(None, "2026-12-04") == "2026-11-20"
    assert c.since_day(("2026-11-20", "2026-12-03"), "2026-12-04") == "2026-12-01"
    assert c.since_day(("2026-11-20", "2026-12-09"), "2026-12-04") == "2026-12-02"   # a clock set back


def test_from_api_keeps_only_day_counts_and_session_hashes():
    items = [commit("2026-12-02T23:30:00-02:00"),                 # 12-03 in UTC
             commit("2026-12-03T01:00:00Z", adate="2026-11-30T20:00:00Z", sid=REMOTE_SID),
             commit("2026-12-01T09:00:00Z", sid=REMOTE_SID), commit("2026-12-01T10:00:00Z", sid=LOCAL_SID),
             commit("2026-11-19T10:00:00Z"),                       # before since
             {"commit": "bad"}, {"commit": {"committer": {"date": "nope"}}}, "junk"]
    r = c.from_api(items, "2026-11-20", False)
    assert r["days"] == {"2026-12-03": 2, "2026-12-01": 2} and r["complete_from"] == "2026-11-20"
    assert r["sessions"] == {ownclones.session_hash(REMOTE_SID): "2026-11-30", ownclones.session_hash(LOCAL_SID):
                             "2026-12-01"}
    blob = json.dumps(r)
    for s in (SECRET_MSG, "deadbeef", "Secret Author", "secret@", "secret-login", "session_01"):
        assert s not in blob
    assert c.from_api(None, "2026-11-20", False) == dict(days={}, complete_from="2026-11-20", sessions={})
    cut = c.from_api([commit("2026-12-03T01:00:00Z"), commit("2026-12-01T01:00:00Z")], "2026-11-20", True)
    assert cut["complete_from"] == "2026-12-02" and cut["days"] == {"2026-12-03": 1}   # the oldest day may be partial
    # a trailer in the middle of a line, or a look-alike URL, does not count
    odd = commit("2026-12-03T01:00:00Z")
    odd["commit"]["message"] = f"see Claude-Session: https://claude.ai/code/{REMOTE_SID}\nClaude-Session: https://x/{REMOTE_SID}"
    assert c.from_api([odd], "2026-11-20", False)["sessions"] == {}


def test_store_replaces_the_overlap_extends_coverage_and_counts_remote_sessions_once(tmp_path):
    con = connect(tmp_path / "u.db")
    con.execute("INSERT INTO cc_local_sessions VALUES (?)", (ownclones.session_hash(LOCAL_SID),))
    items = [commit("2026-12-01T09:00:00Z", sid=REMOTE_SID), commit("2026-12-01T10:00:00Z", sid=LOCAL_SID),
             commit("2026-12-02T10:00:00Z")]
    assert c.store(con, "o/r", c.from_api(items, "2026-11-20", False), "2026-12-04") == 1
    # next day: since = 12-02; the 12-02 commit was rewritten away, a new one on 12-04; the remote session again
    items2 = [commit("2026-12-04T01:00:00Z"), commit("2026-12-03T01:00:00Z", adate="2026-12-01T05:00:00Z",
                                                     sid=REMOTE_SID)]
    assert c.store(con, "o/r", c.from_api(items2, c.since_day(c.fetch_state(con, "o/r"), "2026-12-05"), False),
                   "2026-12-05") == 0
    assert con.execute("SELECT * FROM gh_commits ORDER BY day").fetchall() == [
        ("2026-12-01", "o/r", 2), ("2026-12-03", "o/r", 1), ("2026-12-04", "o/r", 1)]
    assert c.fetch_state(con, "o/r") == ("2026-11-20", "2026-12-05")
    assert ownclones.load(con) == {("2026-12-01", "o/r"): {"remote_session": 1}}
    assert con.execute("SELECT * FROM gh_commits").description and \
        [d[0] for d in con.execute("SELECT * FROM gh_commits").description] == ["day", "repo", "commits"]
    con.close()
    raw = (tmp_path / "u.db").read_bytes()
    for s in (SECRET_MSG.encode(), b"deadbeef", b"Secret Author", b"session_01"):
        assert s not in raw


def test_a_gap_restarts_the_coverage(tmp_path):
    con = connect(tmp_path / "u.db")
    c.store(con, "o/r", c.from_api([], "2026-11-01", False), "2026-11-05")
    c.store(con, "o/r", c.from_api([commit("2026-12-03T01:00:00Z")] * 2, "2026-11-20", True), "2026-12-04")
    assert c.fetch_state(con, "o/r") == ("2026-12-04", "2026-12-04")
    con.close()


def test_remote_session_is_subtracted_as_ours():
    e = ownclones.estimate(30, 10, {"remote_session": 2, "fetch": 3})
    assert e["ours"] == 2 and e["outside"] == 28 and e["outside_uniques"] == 9


def test_local_session_ids_come_only_from_the_two_structured_places(tmp_path):
    att = {"type": "attachment", "attachment": {"type": "remote_session_change",
                                                "url": f"https://claude.ai/code/{LOCAL_SID}"}}
    bridge = {"type": "system", "subtype": "bridge_status", "url": f"https://claude.ai/code/{REMOTE_SID}"}
    text = {"type": "user", "message": {"content": f"look at https://claude.ai/code/{REMOTE_SID}"}}
    assert ownclones.local_session_ids(att) == [LOCAL_SID]
    assert ownclones.local_session_ids(bridge) == [REMOTE_SID]
    assert ownclones.local_session_ids(text) == []
    proj = tmp_path / "projects" / "p"
    proj.mkdir(parents=True)
    (proj / "s.jsonl").write_text(json.dumps({**att, "timestamp": "2026-12-01T00:00:00Z"}) + "\n" +
                                  json.dumps(text) + "\n", encoding="utf-8")
    con = connect(tmp_path / "u.db")
    con.execute("INSERT INTO own_clone_files VALUES (?, 1, 1, 99999)", (str(proj / "old.jsonl"),))
    s = ownclones.scan(con, tmp_path / "projects", ownclones.Known(["o/r"]))
    assert s["sessions"] == 1
    hs = {h for (h,) in con.execute("SELECT h FROM cc_local_sessions")}
    assert hs == {ownclones.session_hash(LOCAL_SID), ownclones.BACKFILL}
    assert con.execute("SELECT count(*) FROM own_clone_files WHERE path LIKE '%old.jsonl'").fetchone() == (0,)
    assert ownclones.scan(con, tmp_path / "projects", ownclones.Known(["o/r"]))["sessions"] == 0
    con.close()


# --- the daily run ----------------------------------------------------------------------------------------------------

def _writer(cmd, **kw):
    res = [dict(type=b["type"], batch_id="b", inserted=len(b["rows"]), updated=0, unchanged=0)
           for b in json.loads(kw["input"])["batches"]]
    return subprocess.CompletedProcess(cmd, 0, json.dumps(dict(ok=True, results=res)).encode(), b"")


def test_collect_fetches_commits_once_per_repo_and_stores_day_counts(home, tmp_path):
    db = tmp_path / "m.db"
    db.write_bytes(b"")
    p = on(mnemento_db=str(db), mnemento_python=sys.executable)
    run = FakeGh(answers={("reddol18/demo", "commits"): [commit("2026-12-03T10:00:00Z", sid=REMOTE_SID)]},
                 fail={"repos/reddol18/other/commits": "HTTP 409: Git Repository is empty."})
    r = g.collect(p, NOW, exe=["gh"], run=run, writer_run=_writer, usage_db=tmp_path / "u.db")
    assert r["ok"] and r["calls"] == 1 + 2 * 6 and r["remote_sessions_new"] == 1 and r["repo_errors"] == {}
    assert [a for a in run.calls if "/commits?" in a[1]] == [["api", path("reddol18/demo", "2026-11-20")],
                                                             ["api", path("reddol18/other", "2026-11-20")]]
    run2 = FakeGh()
    g.collect(p, NOW + 86400_000, exe=["gh"], run=run2, writer_run=_writer, usage_db=tmp_path / "u.db")
    assert ["api", path("reddol18/demo", "2026-12-02")] in run2.calls
    con = connect(tmp_path / "u.db")
    assert con.execute("SELECT * FROM gh_commits").fetchall() == []   # the 12-03 commit is gone in the second answer
    assert c.load(con)["covered"] == {"reddol18/demo": "2026-11-20", "reddol18/other": "2026-11-20"}
    assert ownclones.load(con) == {("2026-12-03", "reddol18/demo"): {"remote_session": 1}}
    con.close()
    assert "new remote-session clone" not in g.status_line(g.load_state())   # the second run found none
    assert "commits for 2 repos" in g.status_line(g.load_state())


def test_a_commits_error_keeps_the_traffic(home, tmp_path):
    db = tmp_path / "m.db"
    db.write_bytes(b"")
    p = on(mnemento_db=str(db), mnemento_python=sys.executable)
    r = g.collect(p, NOW, exe=["gh"], run=FakeGh(fail={"repos/reddol18/other/commits": "HTTP 500"}),
                  writer_run=_writer, usage_db=tmp_path / "u.db")
    assert r["ok"] and r["repo_errors"] == {"reddol18/other": "commits:Error"} and r["counts"]["gh_repo_traffic"] == 6


# --- the observation and the page --------------------------------------------------------------------------------------

def series(clones_by_day: dict, days=("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05")):
    return [dict(day=d, have=d in clones_by_day, clones=clones_by_day.get(d, 0)) for d in days]


def test_spike_and_push_matching():
    s = series({"2026-12-01": 2, "2026-12-02": 30, "2026-12-03": 3, "2026-12-04": 40, "2026-12-05": 4})
    # median 4 -> threshold max(10, 8) = 10; spikes 12-02 and 12-04; push on 12-01 (day before 12-02) only
    x = c.spikes(s, {"2026-12-01": 1}, "2026-11-20")
    assert x["threshold"] == 10 and x["spikes"] == 2 and x["after"] == 1
    assert [d["after_push"] for d in x["days"]] == [True, False]
    assert c.spikes(s, {"2026-12-04": 2}, "2026-11-20")["after"] == 1            # the same day counts
    assert c.spikes(s, {"2026-12-05": 2}, "2026-11-20")["after"] == 0            # a push after the spike does not
    assert c.spikes(s, {}, "2026-12-02")["spikes"] == 1                          # 12-02's window starts before coverage
    assert c.spikes(s, {}, None) is None and c.spikes(series({}), {}, "2026-11-20") is None
    big = series({"2026-12-01": 20, "2026-12-02": 30, "2026-12-03": 21, "2026-12-04": 45})
    assert c.spikes(big, {}, "2026-11-01")["threshold"] == 51                    # 2 x median 25.5, rounded up


def test_page_with_and_without_commit_data(home, tmp_path):
    db = fake_mnemento_db(tmp_path / "m.db")
    p = on(mnemento_db=str(db), mnemento_python=sys.executable)
    plain = ghpage.build(p, date(2026, 12, 4), days=5)
    r = plain["repos"][0]
    assert r["push"] is None and not r["has_commits"] and all(x["commits"] is None for x in r["series"])
    for lang in ("en", "ko"):
        html = ghpage.render(plain, lang)
        assert 'class="cm"' not in html and 'class="obs"' not in html
    commits = dict(days={("2026-12-01", "reddol18/demo"): 3, ("2026-12-01", "someone/else"): 9},
                   covered={"reddol18/demo": "2026-11-20"})
    d = ghpage.build(p, date(2026, 12, 4), days=5, own={("2026-12-01", "reddol18/demo"): {"remote_session": 1}},
                     commits=commits)
    r = d["repos"][0]
    assert [x["commits"] for x in r["series"]] == [0, 3, 0, 0, 0]   # 11-30 .. 12-04
    assert r["push"]["spikes"] == 0 and r["est"]["remote"] == 1 and r["est"]["ours"] == 1
    en, ko = ghpage.render(d, "en"), ghpage.render(d, "ko")
    assert 'class="cm"' in en and "2026-12-01: 3 commit(s)" in en and "Commit day" in en
    assert "observation" in en and "No clone spikes" in en and "incl. 1 by remote sessions" in en
    assert "관찰" in ko and "커밋한 날" in ko and "원격 세션 1 포함" in ko
    # a spike after a push: the template line with N of M
    d["repos"][0]["push"] = c.spikes([dict(day="2026-12-02", have=True, clones=50), *[
        dict(day=f"2026-12-0{i}", have=True, clones=1) for i in (3, 4)]], {"2026-12-01": 3}, "2026-11-20")
    assert "1 of 1 clone spikes came within 1 day after a push" in ghpage.render(d, "en")
    assert "클론 급증 1번 중 1번이 푸시 후 1일 안에" in ghpage.render(d, "ko")
