"""Issue #19 (ADR-0010): GitHub repo traffic into Mnemento. No network here: an in-process fake answers for `gh`
with synthetic samples shaped like the REST traffic API. The Mnemento write path runs against a temporary database
with Mnemento's own interpreter, and is skipped where Mnemento is not installed."""
import ast
import json
import os
import sqlite3
import subprocess
import sys
import threading
from datetime import date
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from moni_token import gh_traffic as g
from moni_token import ghpage, mapserver
from moni_token.settings import GhTrafficParams, load_gh_traffic_params
from moni_token.ui import shell_html

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "moni_token"
SCHEMAS = ROOT / "docs" / "mnemento-schemas"
NOW = 1_796_342_400_000   # 2026-12-04 00:00 UTC (09:00 KST)
DAY = 86_400_000


def mnemento_python() -> str | None:
    c = os.environ.get("MONI_TEST_MNEMENTO_PYTHON") or str(ROOT.parent / "mnemento-runtime" / ".venv" / "Scripts" /
                                                             "python.exe")
    if not Path(c).is_file():
        return None
    r = subprocess.run([c, "-I", "-c", "import mnemento.series"], capture_output=True)
    return c if r.returncode == 0 else None


MPY = mnemento_python()
needs_mnemento = pytest.mark.skipif(MPY is None, reason="Mnemento is not installed next to this repo")


# --- synthetic samples (the shape of GitHub's REST traffic responses) ------------------------------------------

def views(days=("2026-11-30", "2026-12-01", "2026-12-02"), base=10):
    vs = [{"timestamp": f"{d}T00:00:00Z", "count": base + i, "uniques": 1 + i} for i, d in enumerate(days)]
    return {"count": sum(v["count"] for v in vs), "uniques": 3, "views": vs}


def clones(days=("2026-12-01",)):
    cs = [{"timestamp": f"{d}T00:00:00Z", "count": 2, "uniques": 1} for d in days]
    return {"count": len(cs) * 2, "uniques": 1, "clones": cs}


REFERRERS = [{"referrer": "github.com", "count": 40, "uniques": 9}, {"referrer": "Google", "count": 12, "uniques": 5}]
PATHS = [{"path": "/reddol18/demo", "title": "reddol18/demo: a demo", "count": 30, "uniques": 8},
         {"path": "/reddol18/demo/blob/main/README.md", "title": "README", "count": 5, "uniques": 2}]
REPO = {"full_name": "reddol18/demo", "stargazers_count": 7, "watchers_count": 7, "subscribers_count": 2,
        "forks_count": 1, "open_issues_count": 3, "created_at": "2025-03-14T23:30:00Z"}
LISTED = [{"nameWithOwner": "reddol18/demo", "isPrivate": False, "issues": {"totalCount": 2},
           "pullRequests": {"totalCount": 1}},
          {"nameWithOwner": "reddol18/other", "isPrivate": False, "issues": {"totalCount": 0},
           "pullRequests": {"totalCount": 0}}]
SECRET = {"nameWithOwner": "reddol18/secret", "isPrivate": True, "issues": {"totalCount": 4},
          "pullRequests": {"totalCount": 0}}


class FakeGh:
    """In-process stand-in for subprocess.run: records argv, answers like `gh`."""

    def __init__(self, answers=None, fail=None, listed=None):
        self.calls, self.fail = [], fail or {}
        self.answers = answers or {}
        self.listed = LISTED if listed is None else listed

    def __call__(self, cmd, **kw):
        assert kw.get("timeout") and kw.get("capture_output") and "shell" not in kw
        assert kw["env"]["GH_PROMPT_DISABLED"] == "1" and kw["env"]["GH_NO_UPDATE_NOTIFIER"] == "1"
        args = cmd[1:]
        self.calls.append(args)
        key = "list" if args[:2] == ["repo", "list"] else args[1]
        for k, err in self.fail.items():
            if k == key or (k != "list" and key.startswith(k)):
                return subprocess.CompletedProcess(cmd, 1, b"", err.encode())
        if key == "list":   # like gh: `--visibility public` leaves the private ones out
            ls = [x for x in self.listed if "--visibility" not in args or x.get("isPrivate") is False]
            return subprocess.CompletedProcess(cmd, 0, json.dumps(ls).encode(), b"")
        if "/commits?" in key:
            repo = "/".join(key.removeprefix("repos/").split("/")[:2])
            ans = self.answers.get((repo, "commits"), [])
            return subprocess.CompletedProcess(cmd, 0, json.dumps(ans).encode(), b"")
        repo = "/".join(key.removeprefix("repos/").split("/")[:2])
        rest = key.split("/traffic/")[1] if "/traffic/" in key else "repo"
        ans = self.answers.get((repo, rest)) or {"views": views(), "clones": clones(), "popular/referrers": REFERRERS,
                                                 "popular/paths": PATHS, "repo": {**REPO, "full_name": repo}}[rest]
        return subprocess.CompletedProcess(cmd, 0, json.dumps(ans).encode(), b"")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MONI_TOKEN_HOME", str(tmp_path))
    monkeypatch.delenv("MNEMENTO_DB", raising=False)
    return tmp_path


def on(**kw):
    return GhTrafficParams(**{**dict(enabled=True), **kw})


# --- the allowlist ------------------------------------------------------------------------------------------------

def test_guard_allows_only_repo_list_and_the_read_paths():
    assert g.guard(["repo", "list", "--visibility", "public", "--source", "--no-archived", "--json", g.LIST_JSON,
                    "--limit", "50"]) == "repo list"
    for ok in ("repos/reddol18/moni_token", "repos/reddol18/moni_token/traffic/views",
               "repos/reddol18/x.y/traffic/clones", "repos/a-b/c_d/traffic/popular/referrers",
               "repos/a/b/traffic/popular/paths"):
        assert g.guard(["api", ok]) == "api", ok
    for bad in (["api", "repos/a/b", "-X", "DELETE"], ["api", "-X", "POST", "repos/a/b"], ["api", "repos/a/b/issues"],
                ["api", "repos/a/b/traffic/views?per=week"], ["api", "user"], ["api", "graphql"],
                ["api", "repos/a/../traffic/views"], ["api", "repos/a/b/traffic/views", "-f", "x=1"],
                ["api", "repos/a/b/collaborators"], ["repo", "list", "--visibility", "private"],
                ["repo", "list", "--source"], ["repo", "list", "--visibility", "public", "--json", "sshUrl"],
                ["repo", "delete", "a/b"], ["auth", "token"], ["auth", "status"], ["repo", "view", "a/b"],
                ["api", "repos/a/b", "--method", "PATCH"], ["api"], [], ["api", 1], "api repos/a/b"):
        with pytest.raises(g.NotAllowed):
            g.guard(bad)


def test_guard_repo_list_forms_with_and_without_private():
    """ADR-0013: the public-only form and the form with private repos; nothing else."""
    tail = ["--source", "--no-archived", "--json", g.LIST_JSON, "--limit", "50"]
    assert g.guard(["repo", "list", *tail]) == "repo list"                              # include_private = true
    assert g.guard(["repo", "list", "--visibility", "public", *tail]) == "repo list"    # the default
    assert g.guard(["repo", "list", "--limit", "9", "--json", g.LIST_JSON, "--no-archived", "--source"]) == "repo list"
    for bad in (["repo", "list", "--visibility", "private", *tail], ["repo", "list", "--visibility", "internal", *tail],
                ["repo", "list", "--visibility", "all", *tail],
                ["repo", "list", "--no-archived", "--json", g.LIST_JSON, "--limit", "50"],     # forks too
                ["repo", "list", "--source", "--json", g.LIST_JSON, "--limit", "50"],          # archived too
                ["repo", "list", "--source", "--no-archived", "--limit", "50"],                # gh's default text
                ["repo", "list", "--source", "--no-archived", "--json", g.LIST_JSON],          # no limit
                ["repo", "list", "--source", "--no-archived", "--json", "nameWithOwner", "--limit", "50"],
                ["repo", "list", "--source", "--no-archived", "--json", g.LIST_JSON + ",sshUrl", "--limit", "50"],
                ["repo", "list", "--source", "--no-archived", "--json", "nameWithOwner,isPrivate,issues", "--limit",
                 "50"], ["repo", "list", *tail, "--fork"], ["repo", "list", *tail, "--source"],
                ["repo", "list", "someone", *tail], ["repo", "list", *tail, "--jq", ".[]"],
                ["repo", "list", "--source", "--no-archived", "--json", g.LIST_JSON, "--limit", "1000"]):
        with pytest.raises(g.NotAllowed):
            g.guard(bad)


def test_repo_meta_counts_from_sample_json():
    """gh's open counts: `issues` has no PRs in it. Odd values become None; unknown privacy counts as private."""
    sample = json.loads('[{"isPrivate":false,"issues":{"totalCount":2},"nameWithOwner":"reddol18/moni_token",'
                        '"pullRequests":{"totalCount":1}},{"isPrivate":true,"issues":{"totalCount":19},'
                        '"nameWithOwner":"reddol18/map2022","pullRequests":{"totalCount":0}}]')
    assert [g.repo_meta(x) for x in sample] == [dict(private=False, open_issues=2, open_prs=1),
                                                dict(private=True, open_issues=19, open_prs=0)]
    assert g.repo_meta({"nameWithOwner": "a/b", "issues": {"totalCount": -1}, "pullRequests": 3}) == \
        dict(private=True, open_issues=None, open_prs=None)


def test_include_private_off_leaves_private_repos_out(home):
    run = FakeGh(listed=[*LISTED, SECRET])
    meta: dict = {}
    assert g.list_repos(g.Gh(["gh"], run), on(), meta) == ["reddol18/demo", "reddol18/other"]
    assert "--visibility" in run.calls[0] and "reddol18/secret" not in meta
    # even if gh answered with a private repo, the second lock drops it
    gh =g.Gh(["gh"], lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, json.dumps([SECRET]).encode(), b""))
    assert g.list_repos(gh, on()) == []
    # on: one call without --visibility, the private repo is listed and marked
    run = FakeGh(listed=[*LISTED, SECRET])
    meta = {}
    assert g.list_repos(g.Gh(["gh"], run), on(include_private=True), meta) == ["reddol18/demo", "reddol18/other",
                                                                                "reddol18/secret"]
    assert "--visibility" not in run.calls[0] and len(run.calls) == 1
    assert meta["reddol18/secret"] == dict(private=True, open_issues=4, open_prs=0)
    assert meta["reddol18/demo"] == dict(private=False, open_issues=2, open_prs=1)


def test_include_private_setting(home):
    assert load_gh_traffic_params().include_private is False
    (home / "config.toml").write_text('[gh_traffic]\nenabled = true\ninclude_private = "yes"\n', encoding="utf-8")
    assert load_gh_traffic_params().include_private is False   # only a real true
    (home / "config.toml").write_text('[gh_traffic]\nenabled = true\ninclude_private = true\n', encoding="utf-8")
    p = load_gh_traffic_params()
    assert p.include_private is True and g.settings_key(p) != g.settings_key(on())
    assert g.settings_key(on()) == g.settings_key(GhTrafficParams(enabled=True))   # old passed checks stay valid


def test_a_refused_call_never_starts_a_process():
    run = FakeGh()
    gh = g.Gh(["gh"], run)
    for bad in (["api", "repos/a/b", "-X", "DELETE"], ["auth", "token"]):
        with pytest.raises(g.NotAllowed):
            gh.call(bad)
    assert run.calls == [] and gh.calls == 0


def test_every_gh_call_site_in_the_code_is_on_the_allowlist():
    """Fails if any code path could run another gh command, or start a process outside the two known places."""
    tree = ast.parse((SRC / "gh_traffic.py").read_text(encoding="utf-8"))
    sites = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "call"]
    assert len(sites) == 4   # repo list, repo, traffic, commits (issue #21)
    for n in sites:
        lst = n.args[0]
        assert isinstance(lst, ast.List), ast.dump(n)
        head = lst.elts[0].value
        assert head in ("repo", "api")
        if head == "repo":
            assert lst.elts[1].value == "list"
        else:
            assert len(lst.elts) == 2 and isinstance(lst.elts[1], ast.JoinedStr)
            assert lst.elts[1].values[0].value == "repos/"
    runs = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr in ("run", "Popen", "call",
                                                                                      "check_output")
            and isinstance(n.value, ast.Name) and n.value.id == "subprocess"]
    assert len(runs) == 1   # _default_run, reached only from Gh.call after guard() and from run_writer


def test_error_codes_never_carry_the_message():
    assert g.error_code(b"To get started with GitHub CLI, please run:  gh auth login") == "NotLoggedIn"
    assert g.error_code("HTTP 403: API rate limit exceeded for user ID 1234") == "RateLimited"
    assert g.error_code("HTTP 403: Must have push access to repository (https://api.github.com/...)") == "Forbidden"
    assert g.error_code("HTTP 404: Not Found (https://api.github.com/repos/a/b)") == "NotFound"
    assert g.error_code("error connecting to api.github.com") == "NoNetwork"
    assert g.error_code("something secret-ish") == "Error"


# --- responses -> rows ------------------------------------------------------------------------------------------

def test_traffic_rows_merge_views_and_clones_by_utc_day():
    rows = g.traffic_rows("reddol18/demo", views(), clones())
    assert rows == [
        dict(repo="reddol18/demo", day="2026-11-30", views=10, view_uniques=1, clones=0, clone_uniques=0),
        dict(repo="reddol18/demo", day="2026-12-01", views=11, view_uniques=2, clones=2, clone_uniques=1),
        dict(repo="reddol18/demo", day="2026-12-02", views=12, view_uniques=3, clones=0, clone_uniques=0)]
    assert g.traffic_rows("a/b", {"views": [{"timestamp": "bad", "count": 1, "uniques": 1},
                                            {"timestamp": "2026-12-01T00:00:00Z", "count": -1, "uniques": 1},
                                            {"timestamp": "2026-12-01T00:00:00Z", "count": True, "uniques": 1}]},
                          None) == []
    assert g.traffic_rows("a/b", None, {"message": "Must have push access"}) == []


def test_snapshot_rows():
    on_ = "2026-12-04"
    assert g.popular_rows("r/x", REFERRERS, "referrer", on_, 200) == [
        dict(repo="r/x", referrer="github.com", snapshot_on=on_, count_14d=40, uniques_14d=9),
        dict(repo="r/x", referrer="Google", snapshot_on=on_, count_14d=12, uniques_14d=5)]
    paths = g.popular_rows("r/x", PATHS, "path", on_, 400)
    assert [p["path"] for p in paths] == ["/reddol18/demo", "/reddol18/demo/blob/main/README.md"]
    assert all("title" not in p for p in paths)
    # watchers_count is the star count; watchers are subscribers
    assert g.stats_row("r/x", REPO, on_) == [dict(repo="r/x", snapshot_on=on_, stars=7, forks=1, watchers=2,
                                                  open_issues=3)]
    assert g.stats_row("r/x", {}, on_) == [] and g.popular_rows("r/x", {"x": 1}, "path", on_, 400) == []


def test_repo_list_exclude_and_extra():
    p = on(exclude=("other",), repos=("someone/shared",))
    assert g.pick_repos(["reddol18/demo", "reddol18/other"], p) == ["reddol18/demo", "someone/shared"]
    assert g.pick_repos(["reddol18/demo"], on(exclude=("reddol18/demo",))) == []
    assert len(g.pick_repos([f"o/r{i}" for i in range(9)], on(max_repos=3))) == 3


def test_settings_parse_and_reject_bad_repo_names(home):
    (home / "config.toml").write_text('[gh_traffic]\nenabled = true\nrepos = ["a/b", "../x", "a/..", 3]\n'
                                      'exclude = ["c"]\nmax_repos = 9999\nmnemento_db = " x.db "\n', encoding="utf-8")
    p = load_gh_traffic_params()
    assert p.enabled and p.repos == ("a/b",) and p.exclude == ("c",) and p.max_repos == 500 and p.mnemento_db == "x.db"


# --- off by default ---------------------------------------------------------------------------------------------

def test_disabled_means_zero_subprocesses(home, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a process was started while the feature is off")
    for name in ("run", "Popen", "call", "check_output"):
        monkeypatch.setattr(subprocess, name, boom)
    assert load_gh_traffic_params().enabled is False   # no config at all
    assert g.collect(now_ms=NOW) == dict(ok=False, code="Disabled", calls=0)
    (home / "config.toml").write_text('[gh_traffic]\nenabled = false\n', encoding="utf-8")
    assert g.collect(now_ms=NOW)["code"] == "Disabled"
    assert not (home / "gh_traffic.json").exists()
    from moni_token.cli import main
    assert main(["gh-traffic", "collect"]) == 0 and main(["gh-traffic", "status"]) == 0
    d = ghpage.build(load_gh_traffic_params(), date(2026, 12, 4))
    html = ghpage.render(d, "en")
    assert d["state"] == "off" and "collection is off" in html and 'href="/github' not in html
    assert 'href="/github' not in shell_html("usage", "", "en")


# --- collect with a fake gh -------------------------------------------------------------------------------------

def test_dry_run_fetches_and_converts_but_writes_nothing(home):
    run = FakeGh()
    r = g.collect(GhTrafficParams(), NOW, dry_run=True, exe=["gh"], run=run)   # a dry run works while off
    assert r["ok"] and r["repos"] == 2 and r["calls"] == 1 + 2 * 6 == len(run.calls)   # 5 traffic + 1 commits
    assert r["counts"] == dict(gh_repo_traffic=6, gh_repo_referrer=4, gh_repo_path=4, gh_repo_stats=2)
    assert r["rows"]["gh_repo_stats"][0]["snapshot_on"] == g.local_day(NOW)
    assert not (home / "gh_traffic.json").exists()


def test_not_logged_in_skips_the_whole_run(home, tmp_path):
    db = tmp_path / "m.db"
    db.write_bytes(b"")
    p = on(mnemento_db=str(db), mnemento_python=sys.executable)
    r = g.collect(p, NOW, exe=["gh"], run=FakeGh(fail={"list": "please run: gh auth login"}),
                  writer_run=lambda *a, **k: pytest.fail("writer must not run"))
    assert r == dict(ok=False, code="NotLoggedIn", calls=1)
    assert "skipped (NotLoggedIn)" in g.status_line(g.load_state())


def test_missing_db_or_mnemento_fails_before_calling_github(home, tmp_path):
    run = FakeGh()
    assert g.collect(on(), NOW, exe=["gh"], run=run)["code"] == "NoDb"
    assert g.collect(on(mnemento_db=str(tmp_path / "nope.db")), NOW, exe=["gh"], run=run)["code"] == "DbNotFound"
    db = tmp_path / "m.db"
    db.write_bytes(b"")
    r = g.collect(on(mnemento_db=str(db), mnemento_dir=str(tmp_path / "no-mnemento")), NOW, exe=["gh"], run=run)
    assert r["code"] == "MnementoNotInstalled" and run.calls == []


def test_a_forbidden_repo_is_skipped_the_rest_is_written(home, tmp_path):
    db = tmp_path / "m.db"
    db.write_bytes(b"")
    sent = []

    def writer(cmd, **kw):
        sent.append(json.loads(kw["input"]))
        assert cmd[1:3] == ["-I", "-X"] and cmd[-1].endswith("mnemento_writer.py")
        res = [dict(type=b["type"], batch_id="batch_x", inserted=len(b["rows"]), updated=0, unchanged=0)
               for b in sent[-1]["batches"]]
        return subprocess.CompletedProcess(cmd, 0, json.dumps(dict(ok=True, results=res)).encode(), b"")

    p = on(mnemento_db=str(db), mnemento_python=sys.executable)
    r = g.collect(p, NOW, exe=["gh"], run=FakeGh(fail={"repos/reddol18/other": "HTTP 403: Must have push access"}),
                  writer_run=writer)
    assert r["ok"] and r["repo_errors"] == {"reddol18/other": "Forbidden"}
    assert {row["repo"] for b in sent[0]["batches"] for row in b["rows"]} == {"reddol18/demo"}
    assert sent[0]["db"] == str(db) and sent[0]["by"] == "moni_token gh-traffic"
    st = g.load_state()
    assert st["last_batches"] == ["batch_x"] * 4 and "1 repo(s) failed" in g.status_line(st)


# --- the real Mnemento write path, on a temporary database ------------------------------------------------------

def _mnemento(script: str, *args) -> str:
    r = subprocess.run([MPY, "-I", "-X", "utf8", "-c", script, *map(str, args)], capture_output=True)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    return r.stdout.decode("utf-8")


def make_db(path: Path, register=True) -> Path:
    _mnemento("import sys; from mnemento import Ledger; l = Ledger.open(sys.argv[1]);"
              + (" l.schemas.load_dir(sys.argv[2]);" if register else "") + " l.close()", path, SCHEMAS)
    return path


@needs_mnemento
def test_the_proposed_schemas_are_valid_series_types(tmp_path):
    out = _mnemento("import sys, json; from mnemento import Ledger; l = Ledger.open(':memory:');"
                    "s = l.schemas.load_dir(sys.argv[1]); print(json.dumps({x.name: [x.kind, list(x.series_key), "
                    "x.time_field, x.granularity, list(x.measures)] for x in s}))", SCHEMAS)
    out = {k: v for k, v in json.loads(out).items() if k in g.TYPES}   # cc_prompt_log: test_prompt_log.py
    assert out == {
        "gh_repo_path": ["series", ["repo", "path"], "snapshot_on", "day", ["count_14d", "uniques_14d"]],
        "gh_repo_referrer": ["series", ["repo", "referrer"], "snapshot_on", "day", ["count_14d", "uniques_14d"]],
        "gh_repo_stats": ["series", ["repo"], "snapshot_on", "day", ["stars", "forks", "watchers", "open_issues"]],
        "gh_repo_traffic": ["series", ["repo"], "day", "day", ["views", "view_uniques", "clones", "clone_uniques"]]}


@needs_mnemento
def test_overlapping_days_update_and_a_second_run_is_unchanged(home, tmp_path):
    db = make_db(tmp_path / "m.db")
    p = on(mnemento_db=str(db), mnemento_python=MPY)
    r1 = g.collect(p, NOW, exe=["gh"], run=FakeGh())
    assert r1["ok"], r1
    by = {x["type"]: x for x in r1["result"]}
    assert by["gh_repo_traffic"]["inserted"] == 6 and all(x["batch_id"] for x in r1["result"])
    first_batches = g.load_state()["last_batches"]
    assert len(first_batches) == 4

    r2 = g.collect(p, NOW, exe=["gh"], run=FakeGh())   # the same day again: nothing changes, no new batch
    assert r2["ok"] and all(x["inserted"] == x["updated"] == 0 and x["batch_id"] is None for x in r2["result"])
    assert sum(x["unchanged"] for x in r2["result"]) == 16
    assert g.load_state()["last_batches"] == first_batches

    # next day: the window moved by one day, 12-02 grew, 12-03 is new; 11-30 left the window and stays stored
    moved = {"count": 30, "uniques": 7, "views": [
        {"timestamp": "2026-12-01T00:00:00Z", "count": 11, "uniques": 2},     # same as stored
        {"timestamp": "2026-12-02T00:00:00Z", "count": 15, "uniques": 4},     # yesterday's partial day grew
        {"timestamp": "2026-12-03T00:00:00Z", "count": 4, "uniques": 1}]}     # new
    nxt = {(r, "views"): moved for r in ("reddol18/demo", "reddol18/other")}
    r3 = g.collect(p, NOW + DAY, exe=["gh"], run=FakeGh(answers=nxt))
    t = {x["type"]: x for x in r3["result"]}["gh_repo_traffic"]
    assert (t["inserted"], t["updated"], t["unchanged"]) == (2, 2, 2)   # per repo: 12-03 new, 12-02 grew, 12-01 same
    con = sqlite3.connect(db)
    pts = {tt: json.loads(d)["views"] for tt, d in con.execute(
        "SELECT t, doc FROM series_points WHERE type = 'gh_repo_traffic' AND key = ?", ('["reddol18/demo"]',))}
    con.close()
    assert pts == {"2026-11-30": 10, "2026-12-01": 11, "2026-12-02": 15, "2026-12-03": 4}

    # the run can be undone batch by batch with Mnemento's own revert
    last = g.load_state()["last_batches"]
    _mnemento("import sys; from mnemento import Ledger; from mnemento.series import revert_batch;"
              "l = Ledger.open(sys.argv[1]); [revert_batch(l, b) for b in sys.argv[2:]]; l.close()", db, *last)

    # a deterministic Mnemento query (QuerySpec, no LLM: a scripted interpreter) returns the stored points
    out = _mnemento(
        "import sys, json; from datetime import datetime; from mnemento import Ledger;"
        "from mnemento.keeper import Keeper, ScriptedLLM; l = Ledger.open(sys.argv[1]); k = Keeper(l, ScriptedLLM());"
        "k.pipeline.query_log = None;"
        "a = k.ask('demo views per day', spec={'source': 'series', 'entity_type': 'gh_repo_traffic', 'mode': 'list',"
        " 'limit': 50, 'filters': [{'field': 'repo', 'op': 'eq', 'value': 'reddol18/demo'}]},"
        " now=datetime.fromisoformat('2026-12-05T09:00:00+09:00'));"
        "print(json.dumps([a.status, [(r['day'], r['views']) for r in a.result['rows']]]))", db)
    status, rows = json.loads(out)
    assert status == "answered" and rows == [["2026-11-30", 10], ["2026-12-01", 11], ["2026-12-02", 12]]


@needs_mnemento
def test_unregistered_types_write_nothing(home, tmp_path):
    db = make_db(tmp_path / "m.db", register=False)
    p = on(mnemento_db=str(db), mnemento_python=MPY)
    chk = g.check(p, exe=["gh"], run=FakeGh())
    types = next(s for s in chk["steps"] if s["id"] == "types")
    assert not chk["ok"] and types["code"] == "NotRegistered" and set(types["value"].values()) == {"missing"}
    assert chk["calls"] == 1 and chk["repos"] == ["reddol18/demo", "reddol18/other"]
    r = g.collect(p, NOW, exe=["gh"], run=FakeGh())
    assert r["ok"] is False and r["code"] == "NotRegistered" and sorted(r["detail"]) == sorted(g.TYPES)
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM series_points").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM ingest_batches").fetchone()[0] == 0


@needs_mnemento
def test_check_reads_the_db_without_changing_it(home, tmp_path):
    db = make_db(tmp_path / "m.db")
    before = db.read_bytes()
    chk = g.check(on(mnemento_db=str(db), mnemento_python=MPY), exe=["gh"], run=FakeGh())
    assert chk["ok"] and db.read_bytes() == before


@needs_mnemento
def test_the_writer_refuses_a_missing_db(tmp_path):
    r = g.run_writer(MPY, dict(mode="write", db=str(tmp_path / "new.db"), batches=[]))
    assert r == dict(ok=False, code="DbNotFound") and not (tmp_path / "new.db").exists()


# --- the /github page -------------------------------------------------------------------------------------------

def fake_mnemento_db(path: Path, types=g.TYPES) -> Path:
    """The two Mnemento tables the page reads, in their real layout; no Mnemento needed."""
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE schemas (name TEXT, version INTEGER, definition TEXT, json_schema TEXT, "
                      "created_at TEXT); CREATE TABLE series_points (type TEXT, key TEXT, t TEXT, doc TEXT, "
                      "batch_id TEXT, PRIMARY KEY (type, key, t));")
    for x in types:
        con.execute("INSERT INTO schemas VALUES (?, 1, ?, '{}', '')", (x, json.dumps({"kind": "series"})))
    rows = {"gh_repo_traffic": g.traffic_rows("reddol18/demo", views(), clones()),
            "gh_repo_referrer": g.popular_rows("reddol18/demo", REFERRERS, "referrer", "2026-12-03", 200),
            "gh_repo_path": g.popular_rows("reddol18/demo", PATHS, "path", "2026-12-03", 400),
            "gh_repo_stats": g.stats_row("reddol18/demo", {**REPO, "stargazers_count": 5}, "2026-12-02")
            + g.stats_row("reddol18/demo", REPO, "2026-12-03")}
    keys = {"gh_repo_traffic": ("repo",), "gh_repo_stats": ("repo",), "gh_repo_referrer": ("repo", "referrer"),
            "gh_repo_path": ("repo", "path")}
    tfield = {"gh_repo_traffic": "day"}
    for x in types:
        for r in rows[x]:
            con.execute("INSERT INTO series_points VALUES (?, ?, ?, ?, 'b')",
                        (x, json.dumps([r[k] for k in keys[x]]), r[tfield.get(x, "snapshot_on")], json.dumps(r)))
    con.commit()
    con.close()
    return path


def test_page_enabled_shows_traffic_referrers_paths_and_stats(home, tmp_path):
    db = fake_mnemento_db(tmp_path / "m.db")
    before = db.read_bytes()
    p = on(mnemento_db=str(db), mnemento_python=sys.executable)
    d = ghpage.build(p, date(2026, 12, 4))
    assert d["state"] == "ok" and [r["repo"] for r in d["repos"]] == ["reddol18/demo"]
    r = d["repos"][0]
    assert r["views"] == 33 and r["clones"] == 2 and r["stats"]["stars"] == 7 and r["prev_stats"]["stars"] == 5
    assert [x["referrer"] for x in r["referrers"]] == ["github.com", "Google"]
    for lang, words in (("en", ("GitHub repo traffic", "Top referrers", "Stars", "(+2)")),
                        ("ko", ("GitHub 저장소 트래픽", "주요 유입 경로", "스타"))):
        html = ghpage.render(d, lang)
        assert all(w in html for w in words), lang
        assert "github.com" in html and "/reddol18/demo/blob/main/README.md" in html and "<svg" in html
    assert db.read_bytes() == before


def _with_secret(db: Path) -> Path:
    con = sqlite3.connect(db)
    for r in g.traffic_rows("reddol18/secret", views(base=1), clones()):
        con.execute("INSERT INTO series_points VALUES ('gh_repo_traffic', ?, ?, ?, 'b')",
                    (json.dumps([r["repo"]]), r["day"], json.dumps(r)))
    con.commit()
    con.close()
    return db


META = {"reddol18/demo": dict(private=False, open_issues=2, open_prs=1, snapshot_on="2026-12-03"),
        "reddol18/secret": dict(private=True, open_issues=4, open_prs=0, snapshot_on="2026-12-03")}


def test_page_private_badge_filter_and_split_counts(home, tmp_path):
    """ADR-0013: a private badge, all / public / private links, open issues and open PRs apart."""
    db = _with_secret(fake_mnemento_db(tmp_path / "m.db"))
    p = on(mnemento_db=str(db), mnemento_python=sys.executable, include_private=True)
    d = ghpage.build(p, date(2026, 12, 4), meta=META)
    assert [(r["repo"], r["private"]) for r in d["repos"]] == [("reddol18/demo", False), ("reddol18/secret", True)]
    for lang, words in (("en", ('class="badge private">private<', "Open issues", "Open PRs", ">All <", ">Public <",
                                ">Private <")),
                        ("ko", ('class="badge private">비공개<', "열린 이슈", "열린 PR", ">전체 <", ">공개 <"))):
        html = ghpage.render(d, lang)
        assert all(w in html for w in words), lang
        assert html.count('class="badge private"') == 1 and "reddol18/demo" in html and "reddol18/secret" in html
        assert f'href="/github?vis=private&amp;lang={lang}"' in html and 'href="/github?vis=all' not in html
    en = ghpage.render(d, "en")
    assert ">Open issues + PRs<" not in en   # the mixed REST count gives way to the split one
    assert ">Open issues</span> <b>2</b>" in en and ">Open PRs</span> <b>1</b>" in en
    pub, priv = ghpage.render(d, "en", "public"), ghpage.render(d, "en", "private")
    assert "reddol18/demo" in pub and "reddol18/secret</span>" not in pub
    assert "reddol18/secret</span>" in priv and 'mono">reddol18/demo</span>' not in priv
    assert ghpage.render(d, "en", "<x>") == en   # anything else is "all"
    # off: the private repo is left out and there is no filter; without meta, the REST count as before
    off = ghpage.build(on(mnemento_db=str(db), mnemento_python=sys.executable), date(2026, 12, 4), meta=META)
    html = ghpage.render(off, "en")
    assert [r["repo"] for r in off["repos"]] == ["reddol18/demo"] and "reddol18/secret" not in html \
        and "?vis=" not in html
    assert ">Open issues + PRs<" in ghpage.render(ghpage.build(p, date(2026, 12, 4)), "en")


def test_collect_stores_privacy_and_counts_locally(home, tmp_path):
    from moni_token.db import connect
    run = FakeGh(listed=[*LISTED, SECRET])
    db = tmp_path / "m.db"
    db.write_bytes(b"")
    ok = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, b'{"ok": true, "results": []}\n', b"")
    r = g.collect(on(mnemento_db=str(db), mnemento_python=sys.executable, include_private=True), NOW, exe=["gh"],
                  run=run, writer_run=ok, usage_db=tmp_path / "u.db")
    assert r["ok"] and r["repos"] == 3 and r["private"] == 1 and r["calls"] == 1 + 3 * 6
    con = connect(tmp_path / "u.db")
    try:
        meta = g.load_meta(con)
    finally:
        con.close()
    assert meta["reddol18/secret"] == dict(private=True, open_issues=4, open_prs=0, snapshot_on=g.local_day(NOW),
                                           created_on="2025-03-14")
    assert meta["reddol18/demo"]["open_prs"] == 1 and "(1 private)" in g.status_line(g.load_state())


# --- issue #22: creation day, sort by open issues, creation-date filter -------------------------------------------

def test_created_day_only_the_utc_date():
    assert g.created_day({"created_at": "2025-03-14T23:30:00Z", "name": "x"}) == "2025-03-14"
    assert g.created_day({"created_at": "2025-03-14T23:30:00+09:00"}) == "2025-03-14"
    assert g.created_day({}) is None and g.created_day({"created_at": "nope"}) is None and g.created_day([]) is None


def test_collect_stores_created_on_with_no_extra_call(home, tmp_path):
    from moni_token.db import connect
    ok = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, b'{"ok": true, "results": []}\n', b"")
    p = on(mnemento_db=str(tmp_path / "m.db"), mnemento_python=sys.executable, include_private=True)
    (tmp_path / "m.db").write_bytes(b"")
    run = FakeGh(listed=[*LISTED, SECRET], answers={
        ("reddol18/other", "repo"): {**REPO, "full_name": "reddol18/other", "created_at": "2026-11-20T01:00:00Z"},
        ("reddol18/secret", "repo"): {k: v for k, v in REPO.items() if k != "created_at"}})
    r = g.collect(p, NOW, exe=["gh"], run=run, writer_run=ok, usage_db=tmp_path / "u.db")
    assert r["ok"] and r["calls"] == 1 + 3 * 6 and r["created_on"] == 2   # the same calls as before
    assert sum(1 for c in run.calls if c[:2] == ["api", "repos/reddol18/demo"]) == 1
    con = connect(tmp_path / "u.db")
    try:
        meta = g.load_meta(con)
        assert {k: m["created_on"] for k, m in meta.items()} == {
            "reddol18/demo": "2025-03-14", "reddol18/other": "2026-11-20", "reddol18/secret": None}
        cols = [x[1] for x in con.execute("PRAGMA table_info(gh_repo_meta)")]
        assert cols == ["repo", "private", "open_issues", "open_prs", "snapshot_on", "created_on"]
        # a later run that does not see the day keeps the stored one; the counts are still refreshed
        g.store_meta(con, {"reddol18/other": dict(private=False, open_issues=9, open_prs=0)}, "2026-12-05")
        assert g.load_meta(con)["reddol18/other"] == dict(private=False, open_issues=9, open_prs=0,
                                                          snapshot_on="2026-12-05", created_on="2026-11-20")
    finally:
        con.close()


@pytest.mark.parametrize("same_version", [True, False])
def test_existing_gh_repo_meta_gets_created_on(tmp_path, same_version):
    """An old DB (gh_repo_meta without created_on) keeps its rows: ALTER TABLE when the schema version is the same,
    a by-name copy when it is rebuilt."""
    from moni_token import db as dbm
    path = tmp_path / "u.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE gh_repo_meta (repo TEXT PRIMARY KEY, private INTEGER NOT NULL, open_issues INTEGER, "
                "open_prs INTEGER, snapshot_on TEXT NOT NULL)")
    con.execute("INSERT INTO gh_repo_meta VALUES ('reddol18/demo', 0, 2, 1, '2026-12-03')")
    con.execute(f"PRAGMA user_version = {dbm.SCHEMA_VERSION if same_version else dbm.SCHEMA_VERSION - 1}")
    con.commit()
    con.close()
    con = dbm.connect(path)
    try:
        assert g.load_meta(con) == {"reddol18/demo": dict(private=False, open_issues=2, open_prs=1,
                                                          snapshot_on="2026-12-03", created_on=None)}
    finally:
        con.close()
    dbm.connect(path).close()   # a second open changes nothing


def test_select_sorts_stably_and_filters_by_creation_day():
    rs = [dict(repo="a", open_issues=1, created_on="2026-12-01"), dict(repo="b", open_issues=None, created_on=None),
          dict(repo="c", open_issues=3, created_on="2026-01-10"), dict(repo="d", open_issues=1, created_on="2026-09-20")]
    names = lambda **kw: [r["repo"] for r in ghpage.select(rs, ghpage.view_opts(**kw), "2026-12-04")]
    assert names() == ["a", "b", "c", "d"]
    assert names(sort="issues") == ["c", "a", "d", "b"]        # ties keep the default order, no count goes last
    assert names(sort="issues_asc") == ["a", "d", "c", "b"]
    assert names(created="30d") == ["a", "b"]                  # no creation day yet: kept
    assert names(created="90d") == ["a", "b", "d"] and names(created="365d") == ["a", "b", "c", "d"]
    assert names(created="since", since="2026-09-20", sort="issues") == ["a", "d", "b"]
    assert ghpage.view_opts(created="since", since="2026-13-01") == ghpage.view_opts()   # a bad day: no filter
    assert ghpage.view_opts(sort="<x>", created="7d", vis="?") == ghpage.view_opts()
    assert ghpage.cutoff(ghpage.view_opts(created="30d"), "2026-12-04") == "2026-11-05"


def test_page_sort_and_created_filter_combine_with_vis(home, tmp_path):
    db = _with_secret(fake_mnemento_db(tmp_path / "m.db"))
    p = on(mnemento_db=str(db), mnemento_python=sys.executable, include_private=True)
    meta = {"reddol18/demo": {**META["reddol18/demo"], "created_on": "2026-10-01"},
            "reddol18/secret": {**META["reddol18/secret"], "created_on": None}}
    d = ghpage.build(p, date(2026, 12, 4), meta=meta)
    assert [r["repo"] for r in d["repos"]] == ["reddol18/demo", "reddol18/secret"]
    pos = lambda html, name: html.find(f'mono">{name}</span>')
    html = ghpage.render(d, "en", sort="issues")
    assert 0 < pos(html, "reddol18/secret") < pos(html, "reddol18/demo")
    assert '<b class="on">Open issues, most first</b>' in html and "created 2026-10-01" in html
    # each control's links keep the other controls' state
    assert 'href="/github?vis=private&amp;sort=issues&amp;lang=en"' in html
    assert 'href="/github?sort=issues&amp;created=90d&amp;lang=en"' in html
    assert '<input type="hidden" name="sort" value="issues">' in html
    html = ghpage.render(d, "en", "all", "issues_asc")
    assert 0 < pos(html, "reddol18/demo") < pos(html, "reddol18/secret")
    html = ghpage.render(d, "en", "private", "issues_asc", "90d")
    assert pos(html, "reddol18/demo") < 0 and pos(html, "reddol18/secret") > 0
    assert 'href="/github?vis=public&amp;sort=issues_asc&amp;created=90d&amp;lang=en"' in html
    assert 'href="/github?vis=private&amp;created=90d&amp;lang=en"' in html   # back to the default sort
    # created in the last 30 days: demo (2026-10-01) leaves, secret (no day yet) stays with a note
    html = ghpage.render(d, "en", created="30d")
    assert pos(html, "reddol18/demo") < 0 and pos(html, "reddol18/secret") > 0
    assert "not collected yet" in html and "1 repo(s) have no creation date yet" in html
    assert ">Public <span class=\"k\">0</span>" in html   # the vis counts follow the date filter
    html = ghpage.render(d, "ko", "public", created="since", since="2026-10-02")
    assert pos(html, "reddol18/demo") < 0 and "이 조건에 맞는 저장소가 없습니다" in html
    assert 'name="since" value="2026-10-02"' in html and '<b class="on">이 날짜 이후</b>' in html
    assert 'href="/github?vis=public&amp;lang=ko"' in html   # "any time" drops created and since
    html = ghpage.render(d, "en", created="since", since="2026-10-01")
    assert pos(html, "reddol18/demo") > 0


def test_page_says_plainly_what_is_missing(home, tmp_path):
    db = fake_mnemento_db(tmp_path / "m.db", types=("gh_repo_traffic",))
    d = ghpage.build(on(mnemento_db=str(db), mnemento_dir=str(tmp_path / "none")), date(2026, 12, 4))
    html = ghpage.render(d, "en")
    assert d["state"] == "not_registered" and "gh_repo_stats" in html and "not registered yet" in html
    assert "Mnemento is not installed" in html and "reddol18/demo" in html   # stored data is still shown
    assert ghpage.build(on(), date(2026, 12, 4))["state"] == "no_db"
    assert "not found" in ghpage.render(ghpage.build(on(mnemento_db=str(tmp_path / "x.db")), date(2026, 12, 4)), "en")


@pytest.fixture
def server(logs, tmp_path):
    from moni_token.db import connect
    db = tmp_path / "usage.db"
    connect(db).close()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), mapserver.make_handler(db, logs.root, "en"))
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield srv.server_address[1]
    srv.shutdown()


def get(port, path):
    c = HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
    r = c.getresponse()
    return r.status, r.read().decode("utf-8")


def test_server_page_and_nav_link_follow_the_setting(home, tmp_path, server):
    st, html = get(server, "/github")
    assert st == 200 and "collection is off" in html and 'href="/github' not in html
    assert 'href="/github' not in get(server, "/accuracy")[1]
    db = fake_mnemento_db(tmp_path / "m.db")
    (home / "config.toml").write_text(f'[gh_traffic]\nenabled = true\nmnemento_db = {json.dumps(str(db))}\n',
                                      encoding="utf-8")
    st, html = get(server, "/github?lang=ko")
    assert st == 200 and "reddol18/demo" in html and 'href="/github?lang=ko" aria-current=page' in html
    assert 'href="/github' in get(server, "/accuracy")[1]


def test_status_line_never_shows_github():
    """Owner's decision (2026-12-03): GitHub metrics live on /github only, never in the status line."""
    text = (SRC / "statusline.py").read_text(encoding="utf-8").lower()
    assert "gh_traffic" not in text and "ghpage" not in text and "github" not in text
