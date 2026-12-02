"""Issue #20 (ADR-0011): our own clones, counted from synthetic log lines, the outside estimate on /github, and the
GitHub traffic on/off switch (dashboard and CLI). No network: `gh` is never started here."""
import json
import sqlite3
import threading
from datetime import date
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest

from conftest import SECRET
from moni_token import gh_traffic as g
from moni_token import ghpage, mapserver, ownclones
from moni_token.db import connect
from moni_token.ownclones import Known, estimate, match
from moni_token.settings import load_gh_traffic_params, set_gh_traffic_enabled
from test_gh_traffic import fake_mnemento_db, home, on   # noqa: F401  (fixtures)

KNOWN = Known(["reddol18/demo", "reddol18/moni_token", "reddol18/Other.Repo"])


# --- URL -> repo, and the kinds -------------------------------------------------------------------------------------

@pytest.mark.parametrize("cmd, want", [
    ("git clone https://github.com/reddol18/demo.git", [("reddol18/demo", "clone")]),
    ("git clone --depth 1 https://github.com/reddol18/demo /tmp/x", [("reddol18/demo", "clone")]),
    ("git -C E:/w clone git@github.com:reddol18/moni_token.git", [("reddol18/moni_token", "clone")]),
    ('cd E:\\w; git clone "https://github.com/REDDOL18/other.repo"', [("reddol18/Other.Repo", "clone")]),
    ("gh repo clone reddol18/demo", [("reddol18/demo", "clone")]),
    ("git pull https://github.com/reddol18/demo main", [("reddol18/demo", "fetch")]),
    ("git fetch git@github.com:reddol18/demo.git", [("reddol18/demo", "fetch")]),
    ("git pull", []),                                                   # no URL: no repo
    ("claude plugin marketplace add reddol18/moni_token", [("reddol18/moni_token", "plugin_add")]),
    ("claude plugin marketplace add https://github.com/reddol18/moni_token.git", [("reddol18/moni_token", "plugin_add")]),
    ("claude plugin marketplace add ./", []),                           # a local folder is not a GitHub fetch
    ("claude plugin marketplace update moni_token", [("reddol18/moni_token", "plugin_update")]),
    ("claude plugin install moni-token@moni_token", [("reddol18/moni_token", "plugin_install")]),
    ("uv pip install git+https://github.com/reddol18/demo@main", [("reddol18/demo", "pip")]),
    ("uv tool install git+https://github.com/reddol18/demo", [("reddol18/demo", "pip")]),
    ("pip install git+https://github.com/someone/else", []),            # not one of ours: dropped
    ("git clone https://github.com/someone/demo", []),                  # same name, another owner
    ("git clone https://gitlab.com/reddol18/demo", []),
    ('git commit -m "how to clone https://github.com/reddol18/demo"', []),   # `clone` is not the subcommand
    ("curl https://github.com/reddol18/demo", []),                      # a page view, not a fetch
    ("git clone https://github.com/reddol18/demo && git -C demo pull https://github.com/reddol18/demo",
     [("reddol18/demo", "clone"), ("reddol18/demo", "fetch")]),
    (None, []), ("", []),
])
def test_match_maps_urls_to_our_repos_only(cmd, want):
    assert match(cmd, KNOWN) == want


def test_nothing_matches_without_a_repo_list():
    assert match("git clone https://github.com/reddol18/demo", Known([])) == []


# --- the scan: counts only ------------------------------------------------------------------------------------------

def shell(logs, msg_id, ts, cmd, name="Bash"):
    d = logs.assistant(msg_id, ts, tools=[name])
    d["message"]["content"][1]["input"] = {"command": f"{cmd} # {SECRET}", "description": SECRET}
    return d


def slash(logs, ts, args):
    d = logs.human(ts, text=f"<command-name>/plugin</command-name>\n<command-args>{args}</command-args> {SECRET}")
    return d


def test_scan_stores_only_day_repo_kind_count(logs, tmp_path):
    p1 = logs.path(session="s1")
    lines = [shell(logs, "m1", "2026-12-01T23:59:00.000Z", "git clone https://github.com/reddol18/demo"),
             shell(logs, "m2", "2026-12-02T00:01:00.000Z", "git clone https://github.com/reddol18/demo", "PowerShell"),
             shell(logs, "m3", "2026-12-02T01:00:00.000Z", "git clone https://github.com/someone/secret-repo"),
             shell(logs, "m4", "2026-12-02T02:00:00.000Z", "git pull https://github.com/reddol18/demo"),
             logs.human("2026-12-02T03:00:00.000Z"),
             slash(logs, "2026-12-02T04:00:00.000Z", "marketplace add reddol18/moni_token")]
    logs.write(p1, *lines)
    logs.write(logs.path(session="s2"), lines[0], lines[1])   # a resumed session copies earlier lines
    con = connect(tmp_path / "u.db")
    s = ownclones.scan(con, logs.root, KNOWN)
    assert s["new"] == 4 and s["hits"] == 6
    assert ownclones.load(con) == {("2026-12-01", "reddol18/demo"): {"clone": 1},
                                   ("2026-12-02", "reddol18/demo"): {"clone": 1, "fetch": 1},
                                   ("2026-12-02", "reddol18/moni_token"): {"plugin_add": 1}}
    assert ownclones.scan(con, logs.root, KNOWN)["read"] == 0          # incremental: nothing new to read
    logs.write(p1, shell(logs, "m5", "2026-12-02T05:00:00.000Z", "gh repo clone reddol18/demo"))
    ownclones.scan(con, logs.root, KNOWN)
    assert ownclones.load(con)[("2026-12-02", "reddol18/demo")] == {"clone": 2, "fetch": 1}
    # the stored table has exactly the four allowed columns and only allowed values
    cols = [r[1] for r in con.execute("PRAGMA table_info(own_clones)")]
    assert cols == ["day", "repo", "kind", "count"]
    for day, repo, kind, n in con.execute("SELECT * FROM own_clones"):
        assert len(day) == 10 and repo in KNOWN.full.values() and kind in ownclones.KINDS and isinstance(n, int)
    con.close()
    raw = (tmp_path / "u.db").read_bytes() + b"".join(f.read_bytes() for f in tmp_path.glob("u.db-*"))
    for bad in (SECRET, "secret-repo", "someone", "git clone", "marketplace add", "github.com"):
        assert bad.encode() not in raw, bad


def test_scan_without_a_repo_list_reads_nothing_and_keeps_offsets(logs, tmp_path):
    logs.write(logs.path(), shell(logs, "m1", "2026-12-01T10:00:00.000Z", "git clone https://github.com/reddol18/demo"))
    con = connect(tmp_path / "u.db")
    assert ownclones.scan(con, logs.root, Known([]))["read"] == 0
    assert con.execute("SELECT COUNT(*) FROM own_clone_files").fetchone()[0] == 0
    assert ownclones.scan(con, logs.root, KNOWN)["new"] == 1             # a later run still sees the line


def test_counts_survive_a_schema_rebuild(logs, tmp_path):
    logs.write(logs.path(), shell(logs, "m1", "2026-12-01T10:00:00.000Z", "git clone https://github.com/reddol18/demo"))
    con = connect(tmp_path / "u.db")
    ownclones.scan(con, logs.root, KNOWN)
    con.execute("PRAGMA user_version = 1")
    con.commit()
    con.close()
    con = connect(tmp_path / "u.db")   # rebuilds everything that the logs can rebuild
    assert ownclones.load(con) == {("2026-12-01", "reddol18/demo"): {"clone": 1}}
    assert ownclones.scan(con, logs.root, KNOWN)["new"] == 0


# --- the estimate -----------------------------------------------------------------------------------------------------

def test_estimate_math():
    assert estimate(10, 5, {"clone": 2, "fetch": 7}) == dict(ours=2, activity=9, outside=8, outside_uniques=4, bot=False)
    assert estimate(1, 1, {"clone": 3})["outside"] == 0                  # never below zero
    assert estimate(1, 1, {"clone": 3})["outside_uniques"] == 0
    assert estimate(6, 3, {"fetch": 4})["outside_uniques"] == 3          # fetches do not count as a cloner
    assert estimate(6, 3, None) == dict(ours=0, activity=0, outside=6, outside_uniques=3, bot=False)
    assert estimate(0, 0, {"plugin_add": 1, "pip": 1})["ours"] == 2
    assert estimate(31, 2, None)["bot"] and not estimate(206, 85, None)["bot"] and not estimate(11, 2, None)["bot"]


# --- /github with and without our counts --------------------------------------------------------------------------

def test_page_shows_total_ours_and_outside(home, tmp_path):
    db = fake_mnemento_db(tmp_path / "m.db")   # reddol18/demo: 2 clones (1 unique) on 2026-12-01
    p = on(mnemento_db=str(db))
    without = ghpage.build(p, date(2026, 12, 4))
    assert without["own"] is False and without["repos"][0]["est"] is None
    html = ghpage.render(without, "en")
    assert "Clones: total, ours and the outside estimate" in html and "No own-clone counts yet" in html
    own = {("2026-12-01", "reddol18/demo"): {"clone": 1, "fetch": 2}, ("2026-12-01", "someone/else"): {"clone": 5}}
    d = ghpage.build(p, date(2026, 12, 4), own=own)
    x = d["repos"][0]["est"]
    assert (x["ours"], x["outside"], x["fetches"]) == (1, 1, 2)
    assert x["days"][0]["day"] == "2026-12-01" and x["days"][0]["outside_uniques"] == 0
    for lang, words in (("en", ("ours", "outside", "≈ 1", "estimate", "Method:", "Not seen:", "Outside unique")),
                        ("ko", ("내 것", "외부", "추정", "방법:", "못 보는 것"))):
        html = ghpage.render(d, lang)
        assert all(w in html for w in words), (lang, [w for w in words if w not in html])
        assert "someone/else" not in html


def test_page_while_off_says_data_is_kept_and_shows_none(home, tmp_path):
    db = fake_mnemento_db(tmp_path / "m.db")
    d = ghpage.build(on(enabled=False, mnemento_db=str(db)), date(2026, 12, 4))
    html = ghpage.render(d, "en")
    assert d["repos"] == [] and "reddol18/demo" not in html and "is kept" in html and 'href="/usage#gh"' in html


# --- config: only the enabled line changes ---------------------------------------------------------------------------

CONFIG = """lang = "ko"   # keep me

[cloud]   # AWS
enabled = true
aws_profile = "p"

[gh_traffic]
# my notes
enabled = true    # on since 12-03
mnemento_db = "C:/x/m.db"
repos = ["reddol18/x"]

[map]
uia = true
"""


def test_switch_keeps_every_other_line(tmp_path):
    f = tmp_path / "config.toml"
    f.write_text(CONFIG, encoding="utf-8")
    set_gh_traffic_enabled(False, f)
    assert f.read_text(encoding="utf-8") == CONFIG.replace("enabled = true    # on", "enabled = false    # on")
    assert load_gh_traffic_params(f).enabled is False and load_gh_traffic_params(f).mnemento_db == "C:/x/m.db"
    set_gh_traffic_enabled(True, f)
    assert f.read_text(encoding="utf-8") == CONFIG
    g2 = tmp_path / "c2.toml"
    g2.write_text('[gh_traffic]\nmnemento_db = "a"\n\n[cloud]\nenabled = true\n', encoding="utf-8")
    set_gh_traffic_enabled(True, g2)
    assert g2.read_text(encoding="utf-8") == '[gh_traffic]\nenabled = true\nmnemento_db = "a"\n\n[cloud]\nenabled = true\n'
    g3 = tmp_path / "c3.toml"
    set_gh_traffic_enabled(True, g3)
    assert load_gh_traffic_params(g3).enabled is True
    with pytest.raises(ValueError):
        set_gh_traffic_enabled("yes", g3)


# --- the dashboard switch ---------------------------------------------------------------------------------------------

@pytest.fixture
def server(home, logs, monkeypatch):
    calls = []

    def fake_check(p, exe=None, run=None):
        calls.append(p)
        ok = bool(p.mnemento_db)
        return dict(ok=ok, calls=1, repos=[], steps=[dict(id="gh", ok=True, code=None),
                                                     dict(id="db", ok=ok, code=None if ok else "NoDb")])
    monkeypatch.setattr(g, "check", fake_check)
    srv = ThreadingHTTPServer((mapserver.HOST, 0), mapserver.make_handler(home / "u.db", logs.root, "en"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def req(method, path, body=None, headers=None):
        c = HTTPConnection("127.0.0.1", port, timeout=10)
        c.request(method, path, body=json.dumps(body) if body is not None else None,
                  headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
        r = c.getresponse()
        return r.status, r.read().decode("utf-8")

    def post(path, body, token=None, origin=None):
        h = {"Content-Type": "application/json", "Origin": origin or f"http://127.0.0.1:{port}"}
        if token is not False:
            h["X-Moni-Token"] = token or srv.RequestHandlerClass.token
        s, d = req("POST", path, body, h)
        return s, json.loads(d) if d.startswith("{") else d
    yield req, post, calls
    srv.shutdown()
    srv.server_close()


def test_switch_endpoints_refuse_without_token_or_with_a_foreign_origin(server, home):
    req, post, calls = server
    for path, body in (("/api/gh/check", {}), ("/api/gh/settings", {"enabled": True})):
        assert post(path, body, token=False)[0] == 403
        assert post(path, body, token="wrong")[0] == 403
        assert post(path, body, origin="http://evil.example")[0] == 403
    assert calls == [] and not (home / "config.toml").exists()
    assert post("/api/gh/check", {"enabled": True})[0] == 400                 # check takes no fields
    assert post("/api/gh/settings", {"enabled": True, "gh_path": "x"})[0] == 400
    assert post("/api/gh/settings", {"enabled": "yes"})[0] == 400


def test_turning_on_needs_a_passed_check_and_off_keeps_the_rest(server, home):
    req, post, calls = server
    st, html = req("GET", "/usage")
    assert st == 200 and "function ghForm" in html and "GitHub traffic (optional)" in html
    (home / "config.toml").write_text('[gh_traffic]\nmnemento_db = "C:/x/m.db"\n\n[map]\nuia = true\n', encoding="utf-8")
    s, j = post("/api/gh/settings", {"enabled": True})
    assert s == 409 and j["error"] == "check_first" and not load_gh_traffic_params().enabled
    s, j = post("/api/gh/check", {})
    assert s == 200 and j["check"]["ok"] and j["view"]["check"]["matches"]
    s, j = post("/api/gh/settings", {"enabled": True})
    assert s == 200 and j["view"]["enabled"] and load_gh_traffic_params().enabled
    assert 'href="/github' in req("GET", "/usage")[1]
    s, j = post("/api/gh/settings", {"enabled": False})
    assert s == 200 and not j["view"]["enabled"]
    text = (home / "config.toml").read_text(encoding="utf-8")
    assert 'mnemento_db = "C:/x/m.db"' in text and "[map]\nuia = true" in text
    st, html = req("GET", "/github")
    assert st == 200 and "is off" in html and 'href="/github' not in html


def test_cli_enable_runs_check_first(home, monkeypatch, capsys):
    from moni_token.cli import main
    monkeypatch.setattr(g, "check", lambda p, exe=None, run=None: dict(ok=False, calls=0, repos=[], steps=[
        dict(id="gh", ok=False, code="GhNotFound")]))
    assert main(["gh-traffic", "enable"]) == 1 and not load_gh_traffic_params().enabled
    monkeypatch.setattr(g, "check", lambda p, exe=None, run=None: dict(ok=True, calls=1, repos=[], steps=[]))
    assert main(["gh-traffic", "enable"]) == 0 and load_gh_traffic_params().enabled
    assert main(["gh-traffic", "disable"]) == 0 and not load_gh_traffic_params().enabled
    assert "kept" in capsys.readouterr().out


def test_disabled_daily_run_starts_nothing(home):
    assert g.collect(on(enabled=False), 0, exe=["gh"], run=lambda *a, **k: pytest.fail("ran")) == \
        dict(ok=False, code="Disabled", calls=0)


def test_ownclones_module_reads_logs_read_only():
    import ast
    import inspect
    src = inspect.getsource(ownclones)
    assert 'open(path, "rb")' in src and "write" not in [n.attr for n in ast.walk(ast.parse(src))
                                                         if isinstance(n, ast.Attribute)]
