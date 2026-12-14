"""issue #25 (ADR-0016): the launcher page — path guard, workspace file, the one process it starts, history, root."""
import ast
import json
import os
import subprocess
import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from moni_token import launcher as ln
from moni_token import launchpage, mapserver
from moni_token.db import connect
from moni_token.settings import load_launcher_params, set_launcher_root

SRC = Path(__file__).resolve().parents[1] / "src" / "moni_token"
NOW = 1_797_200_000_000
CODE = ["C:/VS/Code.exe", "C:/VS/abc/resources/app/out/cli.js"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MONI_TOKEN_HOME", str(h))
    return h


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "base"
    for n in ("alpha", "beta", "gamma", ".hidden"):
        (r / n).mkdir(parents=True)
    (r / "notes.txt").write_text("x")
    (tmp_path / "outside").mkdir()
    return r


class Runs:
    """A fake subprocess.run: records argv and keyword arguments, starts nothing."""

    def __init__(self, rc=0):
        self.calls, self.rc = [], rc

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, self.rc)


def _junction(link: Path, target: Path) -> bool:
    if sys.platform != "win32":
        try:
            link.symlink_to(target, target_is_directory=True)
            return True
        except OSError:
            return False
    import _winapi
    try:
        _winapi.CreateJunction(str(target), str(link))
        return True
    except OSError:
        return False


# --- the path guard ---------------------------------------------------------------------------------------------------

def test_root_accepts_a_local_folder_and_refuses_the_rest(root, tmp_path):
    assert ln.check_root(str(root)) == root.resolve()
    assert ln.check_root(str(root).replace("\\", "/") + "/") == root.resolve()
    for bad, code in (("relative/path", "root"), ("", "root"), (None, "root"), (str(tmp_path / "nope"), "root_missing"),
                      (str(root / "notes.txt"), "root_missing"), ("\\\\server\\share", "root_unc"),
                      ("//server/share", "root_unc"), (str(root) + "'; calc", "root"), (str(root) + "\n", "root"),
                      ("x" * 300, "root")):
        with pytest.raises(ln.LaunchError) as e:
            ln.check_root(bad)
        assert e.value.code == code, bad


def test_project_must_be_an_immediate_real_child_of_the_root(root, tmp_path):
    r = ln.check_root(str(root))
    assert ln.project_path(r, "alpha") == (root / "alpha").resolve()
    for bad in ("..", ".", "alpha/../beta", "alpha\\..\\beta", "../outside", str(tmp_path / "outside"), "C:/Windows",
                "\\\\server\\share", "/etc", "alpha/sub", "-rf", "bad'name", "a;b", "a$b", "", None, 5, "alpha.",
                "alpha "):
        with pytest.raises(ln.LaunchError) as e:
            ln.project_path(r, bad)
        assert e.value.code in ("name", "missing"), bad
    with pytest.raises(ln.LaunchError) as e:
        ln.project_path(r, "delta")
    assert e.value.code == "missing"


def test_links_are_refused_even_when_they_point_inside(root, tmp_path):
    r = ln.check_root(str(root))
    if not _junction(root / "jout", tmp_path / "outside") or not _junction(root / "jin", root / "alpha"):
        pytest.skip("cannot create a junction or symlink here")
    for name in ("jout", "jin"):
        with pytest.raises(ln.LaunchError) as e:
            ln.project_path(r, name)
        assert e.value.code == "link"
    listed = {p["name"]: p for p in ln.list_projects(r)}
    assert listed["jout"]["ok"] is False and listed["jout"]["why"] == "link"
    with pytest.raises(ln.LaunchError):
        ln.workspace_doc(r, [("alpha", "new"), ("jout", "new")])


def test_root_through_a_link_is_resolved_and_children_checked_against_it(root, tmp_path):
    link = tmp_path / "rootlink"
    if not _junction(link, root):
        pytest.skip("cannot create a junction or symlink here")
    r = ln.check_root(str(link))
    assert r == root.resolve() and ln.project_path(r, "beta") == (root / "beta").resolve()


def test_request_items_are_strict():
    assert ln.parse_items([{"name": "alpha", "mode": "continue"}, {"name": "beta"}]) == [("alpha", "continue"),
                                                                                          ("beta", "new")]
    for bad in ([], None, "alpha", [{"name": "alpha", "mode": "resume"}], [{"name": "alpha", "x": 1}],
                [{"name": "alpha"}, {"name": "ALPHA"}], [{"name": "../x"}], [{"name": 3}],
                [{"name": f"p{i}"} for i in range(ln.MAX_PROJECTS + 1)]):
        with pytest.raises(ln.LaunchError):
            ln.parse_items(bad)


# --- the workspace file -----------------------------------------------------------------------------------------------

def test_workspace_file_contents(root, home):
    r = ln.check_root(str(root))
    doc = ln.workspace_doc(r, [("alpha", "new"), ("beta", "continue")])
    a, b = (str((root / n).resolve()).replace("\\", "/") for n in ("alpha", "beta"))
    assert doc["folders"] == [{"name": "alpha", "path": a}, {"name": "beta", "path": b}]
    assert doc["settings"]["terminal.integrated.defaultLocation"] == "editor"
    tasks = doc["tasks"]["tasks"]
    assert doc["tasks"]["version"] == "2.0.0" and [t["label"] for t in tasks] == ["claude: alpha", "claude: beta"]
    for t, path, args in zip(tasks, (a, b), ([], ["-c"])):
        assert t["type"] == "shell" and t["command"] == "claude" and t["args"] == args
        assert t["options"] == {"cwd": path} and t["runOptions"]["runOn"] == "folderOpen"
        assert t["presentation"]["panel"] == "dedicated" and t["isBackground"] is True
    plat = "windows" if sys.platform == "win32" else "linux" if sys.platform.startswith("linux") else "osx"
    prof = doc["settings"][f"terminal.integrated.profiles.{plat}"]
    assert list(prof) == ["claude: alpha", "claude: beta"]
    assert prof["claude: beta"]["args"][-1].endswith("claude -c") and b in prof["claude: beta"]["args"][-1]
    assert "task.allowAutomaticTasks" not in json.dumps(doc)   # application-scoped in VS Code: never set by a file
    p = ln.write_workspace("launch-x", doc)
    assert p == home / "workspaces" / "launch-x.code-workspace" and json.loads(p.read_text("utf-8")) == doc
    for bad in ("../x", "a b", "", "x" * 61, "con.txt"):
        with pytest.raises(ln.LaunchError):
            ln.workspace_path(bad)


# --- the one process --------------------------------------------------------------------------------------------------

def test_launch_runs_the_vscode_cli_once_with_an_exact_argv_and_no_shell(root, home, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    monkeypatch.setenv("VSCODE_IPC_HOOK_CLI", "\\\\.\\pipe\\x")
    con = connect(home / "u.db")
    runs = Runs()
    res = ln.launch(con, str(root), [{"name": "alpha"}, {"name": "beta", "mode": "continue"}], "two", NOW, CODE, runs)
    ws = Path(res["workspace"])
    assert len(runs.calls) == 1
    argv, kw = runs.calls[0]
    assert argv == [*CODE, str(ws.resolve())] and res["argv"] == argv
    assert kw["shell"] is False and kw["stdin"] == subprocess.DEVNULL and kw["timeout"] == ln.LAUNCH_TIMEOUT_S
    env = kw["env"]
    assert env["ELECTRON_RUN_AS_NODE"] == "1"
    assert "CLAUDECODE" not in env and "CLAUDE_CODE_ENTRYPOINT" not in env and "VSCODE_IPC_HOOK_CLI" not in env
    assert ws.parent == home / "workspaces" and ws.name.startswith("launch-")
    h = ln.history(con)
    assert len(h) == 1 and h[0]["label"] == "two" and h[0]["projects"] == [{"name": "alpha", "mode": "new"},
                                                                          {"name": "beta", "mode": "continue"}]
    assert h[0]["workspace"] == str(ws) and h[0]["root"] == str(root.resolve()).replace("\\", "/")
    con.close()


def test_launch_refuses_before_starting_anything(root, home):
    con = connect(home / "u.db")
    runs = Runs()
    for raw in ([{"name": "../outside"}], [{"name": "nope"}], [{"name": "alpha", "mode": "x"}]):
        with pytest.raises(ln.LaunchError):
            ln.launch(con, str(root), raw, None, NOW, CODE, runs)
    with pytest.raises(ln.LaunchError) as e:
        ln.launch(con, "", [{"name": "alpha"}], None, NOW, CODE, runs)
    assert e.value.code == "no_root"
    with pytest.raises(ln.LaunchError) as e:
        ln.launch(con, str(root), [{"name": "alpha"}], None, NOW, [], runs)
    assert e.value.code == "code_missing"
    assert runs.calls == [] and ln.history(con) == []
    with pytest.raises(ln.LaunchError) as e:
        ln.launch(con, str(root), [{"name": "alpha"}], None, NOW, CODE, Runs(rc=1))
    assert e.value.code == "code_failed" and ln.history(con) == []
    con.close()


def test_open_workspace_only_opens_our_workspace_files(home, tmp_path):
    runs = Runs()
    other = tmp_path / "evil.code-workspace"
    other.write_text("{}")
    (home / "workspaces").mkdir()
    txt = home / "workspaces" / "x.txt"
    txt.write_text("{}")
    for p in (other, txt, home / "workspaces" / "missing.code-workspace"):
        with pytest.raises(ln.LaunchError) as e:
            ln.open_workspace(p, CODE, runs)
        assert e.value.code == "workspace"
    assert runs.calls == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows install layout")
def test_find_code_uses_code_exe_and_cli_js_never_code_cmd(tmp_path):
    inst = tmp_path / "Programs" / "Microsoft VS Code"
    (inst / "bin").mkdir(parents=True)
    (inst / "Code.exe").write_bytes(b"")
    cli = inst / "c1c08d4bc3" / "resources" / "app" / "out" / "cli.js"
    cli.parent.mkdir(parents=True)
    cli.write_text("")
    (inst / "bin" / "code.cmd").write_text('@echo off\nset ELECTRON_RUN_AS_NODE=1\n'
                                           '"%~dp0..\\Code.exe" "%~dp0..\\c1c08d4bc3\\resources\\app\\out\\cli.js" %*\n')
    got = ln.find_code(env={"LOCALAPPDATA": str(tmp_path)}, which=lambda _: None)
    assert got == [str(inst / "Code.exe"), str(cli)]
    got = ln.find_code(env={}, which=lambda _: str(inst / "bin" / "code.cmd"))
    ri = inst.resolve()
    assert got == [str(ri / "Code.exe"), str(ri / "c1c08d4bc3" / "resources" / "app" / "out" / "cli.js")]
    assert not any(a.lower().endswith(".cmd") for a in got)
    assert ln.find_code(env={}, which=lambda _: None) is None


def test_only_launcher_starts_vscode_and_never_through_a_shell():
    tree = ast.parse((SRC / "launcher.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "shell":
            assert isinstance(node.value, ast.Constant) and node.value.value is False
        if isinstance(node, ast.Attribute) and node.attr in ("Popen", "system", "startfile", "call", "check_output"):
            raise AssertionError(node.attr)
    for f in SRC.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        if f.name != "launcher.py":
            assert "ELECTRON_RUN_AS_NODE" not in text and "cli.js" not in text, f.name


# --- history ----------------------------------------------------------------------------------------------------------

def test_reopen_add_rename_delete(root, home):
    con = connect(home / "u.db")
    runs = Runs()
    lid = ln.launch(con, str(root), [{"name": "alpha"}], None, NOW, CODE, runs)["id"]
    ws = Path(ln.get(con, lid)["workspace"])
    ws.unlink()                                   # re-open re-creates the file from the stored list
    assert ln.reopen(con, str(root), lid, NOW + 1000, CODE, runs)["id"] == lid and ws.is_file()
    assert ln.get(con, lid)["last_ms"] == NOW + 1000 and runs.calls[-1][0][-1] == str(ws.resolve())
    res = ln.add(con, str(root), lid, [{"name": "alpha"}, {"name": "gamma", "mode": "continue"}], NOW + 2000, CODE,
                 runs)
    assert res["added"] == ["gamma"] and len(runs.calls) == 3
    doc = json.loads(ws.read_text("utf-8"))
    assert [f["name"] for f in doc["folders"]] == ["alpha", "gamma"]
    assert [t["label"] for t in doc["tasks"]["tasks"]] == ["claude: alpha", "claude: gamma"]
    assert ln.get(con, lid)["projects"][-1] == {"name": "gamma", "mode": "continue"}
    with pytest.raises(ln.LaunchError) as e:
        ln.add(con, str(root), lid, [{"name": "gamma"}], NOW, CODE, runs)
    assert e.value.code == "nothing_new"
    ln.rename(con, lid, "  morning  ")
    assert ln.get(con, lid)["label"] == "morning"
    for bad in ("", "  ", "x" * 81, "a\nb", 5):
        with pytest.raises(ln.LaunchError):
            ln.rename(con, lid, bad)
    other = root.parent / "other"
    (other / "alpha").mkdir(parents=True)
    with pytest.raises(ln.LaunchError) as e:
        ln.reopen(con, str(other), lid, NOW, CODE, runs)
    assert e.value.code == "root_changed"
    ln.delete(con, lid)
    assert ln.history(con) == [] and ws.is_file()
    with pytest.raises(ln.LaunchError) as e:
        ln.get(con, lid)
    assert e.value.code == "not_found"
    con.close()


def test_history_survives_a_schema_rebuild(root, home):
    con = connect(home / "u.db")
    ln.launch(con, str(root), [{"name": "beta"}], "keep", NOW, CODE, Runs())
    con.execute("PRAGMA user_version = 1")
    con.commit()
    con.close()
    con = connect(home / "u.db")
    assert [h["label"] for h in ln.history(con)] == ["keep"]
    con.close()


def _call(con, msg, cwd, ts, sidechain=0, tokens=100):
    con.execute("INSERT INTO calls (msg_id, ts, ts_ms, session_id, project_dir, project, is_sidechain, input, output,"
                " cache_read, cache_5m, cache_1h, thinking, web_search_n, web_fetch_n, prev_result_bytes,"
                " prev_result_image, prev_attach_bytes, cwd) VALUES (?, '', ?, 's', 'p', 'p', ?, ?, 0, 0, 0, 0, 0, 0,"
                " 0, 0, 0, 0, ?)", (msg, ts, sidechain, tokens, cwd))


def test_projects_sorted_by_activity_moni_token_already_has(root, home):
    con = connect(home / "u.db")
    base = str(root.resolve())
    _call(con, "m1", base + "\\beta", NOW - 3600_000)
    _call(con, "m2", base.replace("\\", "/") + "/gamma/.claude/worktrees/x", NOW - 60_000, sidechain=1)
    _call(con, "m3", base + "\\BETA", NOW - 20 * 86_400_000, tokens=999)   # case-insensitive on Windows only
    _call(con, "m4", str(root.parent / "outside"), NOW)
    con.commit()
    got = ln.list_projects(root.resolve(), con, NOW)
    names = [p["name"] for p in got]
    assert names[:2] == ["gamma", "beta"] and set(names) == {"alpha", "beta", "gamma", ".hidden"}
    by = {p["name"]: p for p in got}
    assert by["beta"]["session_ms"] == NOW - 3600_000 and by["beta"]["tokens_week"] == 100
    assert by["gamma"]["session_ms"] is None and by["gamma"]["tokens_week"] == 100   # a worktree: no -c here
    assert by[".hidden"]["hidden"] and by["alpha"]["last_ms"] is None
    con.close()


# --- root persistence -------------------------------------------------------------------------------------------------

def test_root_is_saved_in_config_and_other_lines_stay(home):
    cfg = home / "config.toml"
    cfg.write_text('lang = "ko"\n\n[cloud]   # keep me\nenabled = false\n\n[launcher]\nroot = "C:/old"\nx = 1\n',
                   encoding="utf-8")
    set_launcher_root("E:/claude-dev/base")
    text = cfg.read_text("utf-8")
    assert "[cloud]   # keep me" in text and "x = 1" in text and 'root = "E:/claude-dev/base"' in text
    assert load_launcher_params().root == "E:/claude-dev/base"
    cfg.write_text('lang = "en"\n', encoding="utf-8")
    set_launcher_root("D:\\work")
    assert load_launcher_params().root == "D:\\work" and cfg.read_text("utf-8").startswith('lang = "en"')
    with pytest.raises(ValueError):
        set_launcher_root("a\nb")


# --- the page and its POSTs -------------------------------------------------------------------------------------------

@pytest.fixture
def server(home, tmp_path, monkeypatch):
    runs = Runs()
    monkeypatch.setattr(ln, "_default_run", runs)
    monkeypatch.setattr(ln, "find_code", lambda *a, **k: list(CODE))
    srv = ThreadingHTTPServer((mapserver.HOST, 0), mapserver.make_handler(home / "u.db", tmp_path / "projects", "en"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    def req(method, path, body=None, headers=None):
        c = HTTPConnection("127.0.0.1", port, timeout=10)
        h = {"Host": f"127.0.0.1:{port}"}
        h.update(headers or {})
        c.request(method, path, json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        return r.status, r.read().decode("utf-8")

    def post(path, body, token=None, origin=None):
        h = {"Content-Type": "application/json", "Origin": origin or f"http://127.0.0.1:{port}",
             "X-Moni-Token": srv.RequestHandlerClass.token if token is None else token}
        s, d = req("POST", path, body, h)
        return s, json.loads(d) if d.startswith("{") else d
    yield req, post, runs
    srv.shutdown()
    srv.server_close()


def test_page_and_actions_end_to_end(server, root, home):
    req, post, runs = server
    s, html = req("GET", "/launch?lang=en")
    assert s == 200 and 'href="/launch?lang=en" aria-current=page' in html and "Set the root folder first." in html
    assert "Code.exe" in html                          # the CLI the page found (mocked)
    # refused: no token, wrong token, foreign origin, unknown fields
    assert post("/api/launch/root", {"root": str(root)}, token="")[0] == 403
    assert post("/api/launch/root", {"root": str(root)}, token="wrong")[0] == 403
    assert post("/api/launch/root", {"root": str(root)}, origin="http://evil.example")[0] == 403
    assert post("/api/launch/root", {"root": str(root), "x": 1})[0] == 400
    assert post("/api/launch/root", {"root": "\\\\server\\share"}) == (400, {"error": "root_unc"})
    assert not (home / "config.toml").exists()
    s, d = post("/api/launch/root", {"root": str(root)})
    assert s == 200 and load_launcher_params().root == str(root.resolve()).replace("\\", "/")
    s, html = req("GET", "/launch?lang=ko")
    assert s == 200 and 'data-name="alpha"' in html and 'data-name=".hidden" hidden' in html
    assert post("/api/launch/open", {"projects": [{"name": "../outside"}]}) == (400, {"error": "fields"})
    assert post("/api/launch/open", {"projects": [{"name": "alpha"}], "cmd": "calc"})[0] == 400
    assert runs.calls == []
    s, d = post("/api/launch/open", {"projects": [{"name": "alpha"}, {"name": "beta", "mode": "continue"}]})
    assert s == 200 and set(d) == {"id", "workspace"} and len(runs.calls) == 1
    argv, kw = runs.calls[0]
    assert argv == [*CODE, str(Path(d["workspace"]).resolve())] and kw["shell"] is False
    s, d2 = post("/api/launch/add", {"id": d["id"], "projects": [{"name": "gamma"}]})
    assert s == 200 and d2["added"] == ["gamma"] and len(runs.calls) == 2
    assert post("/api/launch/add", {"id": d["id"], "projects": [{"name": "gamma"}]})[0] == 409
    assert post("/api/launch/rename", {"id": d["id"], "label": "morning"})[0] == 200
    assert post("/api/launch/reopen", {"id": d["id"]})[0] == 200 and len(runs.calls) == 3
    s, html = req("GET", "/launch?lang=en")
    assert "morning" in html and "gamma" in html
    assert post("/api/launch/reopen", {"id": "1"})[0] == 400
    assert post("/api/launch/delete", {"id": d["id"]})[0] == 200
    assert post("/api/launch/delete", {"id": d["id"]})[0] == 404
    assert len(runs.calls) == 3


def test_missing_vscode_is_a_clear_message(server, root, home, monkeypatch):
    req, post, runs = server
    monkeypatch.setattr(ln, "find_code", lambda *a, **k: None)
    set_launcher_root(str(root))
    assert post("/api/launch/open", {"projects": [{"name": "alpha"}]}) == (503, {"error": "code_missing"})
    s, html = req("GET", "/launch?lang=en")
    assert "VS Code was not found" in html and runs.calls == []


def test_page_renders_without_root_or_db():
    html = launchpage.render(launchpage.build("", None, NOW, code=[]), "ko", "tok")
    assert "먼저 루트 폴더를 정하세요." in html and "VS Code를 찾지 못했습니다" in html
