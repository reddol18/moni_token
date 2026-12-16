"""The launcher's VS Code extension (issue #28, ADR-0017): settings block, detection, install/uninstall, the JS itself."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from moni_token import launcher as ln
from moni_token import launchpage, vscodeext
from moni_token.db import connect

EXT_SRC = Path(vscodeext.__file__).resolve().parent / "vscode_ext"
NOW = 1_797_200_000_000
CODE = ["C:/VS/Code.exe", "C:/VS/abc/resources/app/out/cli.js"]
NODE = shutil.which("node")


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MONI_TOKEN_HOME", str(h))
    monkeypatch.setenv("MONI_TOKEN_PROJECTS", str(tmp_path / "projects"))
    return h


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "base"
    for n in ("alpha", "beta", "gamma"):
        (r / n).mkdir(parents=True)
    return r


@pytest.fixture
def extdir(tmp_path):
    return tmp_path / "vscode-extensions"   # what conftest points vscodeext.extensions_dir() at


def _runs(argv, **kw):
    return subprocess.CompletedProcess(argv, 0)


def _posix(p: Path) -> str:
    return str(p.resolve()).replace("\\", "/")


# --- the settings block and the compound task --------------------------------------------------------------------------

def test_settings_block_lists_every_terminal_with_folder_and_exact_args(root):
    r = ln.check_root(str(root))
    doc = ln.workspace_doc(r, [("alpha", "new"), ("beta", "continue")], ext=False)
    assert doc["settings"][ln.LAUNCH_KEY] == {"version": 1, "terminals": [
        {"name": "alpha", "cwd": _posix(root / "alpha"), "args": ["-n", "alpha"]},
        {"name": "beta", "cwd": _posix(root / "beta"), "args": ["-c", "-n", "beta"]}]}
    # each cwd is exactly a folder of the workspace (the extension checks that)
    assert [t["cwd"] for t in doc["settings"][ln.LAUNCH_KEY]["terminals"]] == [f["path"] for f in doc["folders"]]


def test_installed_extension_drops_the_automatic_task_and_keeps_the_manual_fallback(root):
    r = ln.check_root(str(root))
    items = [("alpha", "new"), ("beta", "continue")]
    without, with_ext = ln.workspace_doc(r, items, ext=False), ln.workspace_doc(r, items, ext=True)
    assert [t["label"] for t in without["tasks"]["tasks"]] == ["alpha", "beta", ln.OPEN_ALL]
    assert [t["label"] for t in with_ext["tasks"]["tasks"]] == ["alpha", "beta"]
    assert not any(t.get("runOptions", {}).get("runOn") for t in with_ext["tasks"]["tasks"])
    assert with_ext["settings"] == without["settings"]   # same block and profiles either way


def test_detection_follows_the_installed_folder(root, home, extdir):
    con = connect(home / "usage.db")
    res = ln.launch(con, str(root), [{"name": "alpha"}], now_ms=NOW, code=CODE, run=_runs)
    doc = json.loads(Path(res["workspace"]).read_text("utf-8"))
    assert res["ext"] is False and doc["tasks"]["tasks"][-1]["label"] == ln.OPEN_ALL
    vscodeext.install()   # into the temporary folder (conftest)
    res = ln.reopen(con, str(root), res["id"], now_ms=NOW + 1, code=CODE, run=_runs)
    doc = json.loads(Path(res["workspace"]).read_text("utf-8"))
    assert res["ext"] is True and [t["label"] for t in doc["tasks"]["tasks"]] == ["alpha"]
    res = ln.add(con, str(root), res["id"], [{"name": "beta", "mode": "continue"}], now_ms=NOW + 2, code=CODE,
                 run=_runs)
    doc = json.loads(Path(res["workspace"]).read_text("utf-8"))
    assert res["ext"] is True and [t["name"] for t in doc["settings"][ln.LAUNCH_KEY]["terminals"]] == ["alpha", "beta"]
    vscodeext.uninstall()
    assert ln.workspace_doc(ln.check_root(str(root)), [("alpha", "new")])["tasks"]["tasks"][-1]["label"] == ln.OPEN_ALL


def test_written_workspace_turns_off_python_terminal_activation(root, home, extdir):
    # Issue #30: the Python extensions would type their activation command into Claude's input box.
    con = connect(home / "usage.db")
    want = {"python.terminal.activateEnvironment": False, "python-envs.terminal.autoActivationType": "off"}
    for step in ("without", "with"):
        if step == "with":
            vscodeext.install()
        res = ln.launch(con, str(root), [{"name": "alpha"}], now_ms=NOW + (step == "with"), code=CODE, run=_runs)
        settings = json.loads(Path(res["workspace"]).read_text("utf-8"))["settings"]
        assert res["ext"] is (step == "with")
        assert {k: settings.get(k) for k in want} == want
    vscodeext.uninstall()


def test_live_session_switch_reaches_the_settings_block(root, home, tmp_path):
    projects = tmp_path / "projects"
    d = projects / ln._encode_dir(str((root / "beta").resolve()))
    d.mkdir(parents=True)
    (d / "s.jsonl").write_text("")
    import os
    import time
    now = int(time.time() * 1000)
    os.utime(d / "s.jsonl", (now / 1000, now / 1000))
    con = connect(home / "usage.db")
    res = ln.launch(con, str(root), [{"name": "beta", "mode": "continue"}], now_ms=now, code=CODE, run=_runs,
                    projects=projects)
    doc = json.loads(Path(res["workspace"]).read_text("utf-8"))
    assert res["switched"] == ["beta"] and doc["settings"][ln.LAUNCH_KEY]["terminals"][0]["args"] == ["-n", "beta"]


# --- install / uninstall -----------------------------------------------------------------------------------------------

def _other(ext_dir: Path, name="someone.else-1.0.0"):
    d = ext_dir / name
    d.mkdir(parents=True)
    (d / "package.json").write_text(json.dumps({"publisher": "someone", "name": "else", "version": "1.0.0"}))
    return d, {"identifier": {"id": "someone.else", "uuid": "u-1"}, "version": "1.0.0",
               "location": {"$mid": 1, "path": "/c:/x/" + name, "scheme": "file"}, "relativeLocation": name,
               "metadata": {"installedTimestamp": 1}}


def test_install_copies_only_our_files_and_registers_only_our_entry(extdir):
    other_dir, other = _other(extdir)
    (extdir / "extensions.json").write_text(json.dumps([other]))
    m = vscodeext.manifest()
    folder = f"{m['publisher']}.{m['name']}-{m['version']}"
    r = vscodeext.install(now_ms=NOW)
    assert r["id"] == "moni-token.launcher" and Path(r["path"]) == extdir / folder and r["registered"]
    assert sorted(p.name for p in (extdir / folder).iterdir()) == sorted(vscodeext.FILES)
    assert (extdir / folder / "extension.js").read_bytes() == (EXT_SRC / "extension.js").read_bytes()
    reg = json.loads((extdir / "extensions.json").read_text("utf-8"))
    assert reg[0] == other and len(reg) == 2
    ours = reg[1]
    assert ours["identifier"] == {"id": "moni-token.launcher"} and ours["version"] == m["version"]
    assert ours["relativeLocation"] == folder and ours["location"]["scheme"] == "file"
    assert ours["location"]["path"].endswith("/" + folder) and ours["metadata"] == {"installedTimestamp": NOW}
    assert json.loads((extdir / ("extensions.json" + vscodeext.BACKUP_SUFFIX)).read_text("utf-8")) == [other]
    assert not [p for p in extdir.iterdir() if p.name.startswith(".")]   # no temporary folder left
    assert vscodeext.status()["installed"] and other_dir.is_dir()


def test_reinstall_replaces_our_old_versions_and_keeps_one_entry(extdir):
    _, other = _other(extdir)
    old = extdir / "moni-token.launcher-0.0.1"
    old.mkdir()
    (old / "package.json").write_text(json.dumps({"publisher": "moni-token", "name": "launcher", "version": "0.0.1"}))
    (extdir / "extensions.json").write_text(json.dumps([other, {"identifier": {"id": "moni-token.launcher"},
                                                                "version": "0.0.1", "location": "x",
                                                                "relativeLocation": old.name}]))
    (extdir / ".obsolete").write_text(json.dumps({"moni-token.launcher-0.1.0": True, "someone.else-0.9.0": True}))
    r = vscodeext.install()
    assert r["removed"] == ["moni-token.launcher-0.0.1"] and not old.exists()
    vscodeext.install()
    reg = json.loads((extdir / "extensions.json").read_text("utf-8"))
    assert [e["identifier"]["id"] for e in reg] == ["someone.else", "moni-token.launcher"]
    assert json.loads((extdir / ".obsolete").read_text("utf-8")) == {"someone.else-0.9.0": True}


def test_missing_extensions_json_is_not_created_and_unregistered_copy_is_reported(extdir):
    r = vscodeext.install()
    assert r["registered"] is False and not (extdir / "extensions.json").exists()
    assert vscodeext.status()["installed"]   # VS Code builds extensions.json from the folder when it has none
    _, other = _other(extdir)
    (extdir / "extensions.json").write_text(json.dumps([other]))   # VS Code closed, file exists, our entry missing
    s = vscodeext.status()
    assert s["installed"] is False and s["folder"] and s["registered"] is False


def test_install_refuses_what_it_does_not_own(extdir, tmp_path):
    extdir.mkdir()
    (extdir / "extensions.json").write_text('{"not": "a list"}')
    with pytest.raises(vscodeext.ExtError) as e:
        vscodeext.install()
    assert e.value.code == "registry" and list(extdir.iterdir()) == [extdir / "extensions.json"]
    (extdir / "extensions.json").write_text("[]")
    foreign = extdir / "moni-token.launcher-0.1.0"
    foreign.mkdir()
    (foreign / "package.json").write_text(json.dumps({"publisher": "x", "name": "y", "version": "0.1.0"}))
    with pytest.raises(vscodeext.ExtError) as e:
        vscodeext.install()
    assert e.value.code == "foreign" and (foreign / "package.json").exists()
    shutil.rmtree(foreign)
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = extdir / "moni-token.launcher-0.0.9"
    try:
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("cannot create a junction or symlink here")
    with pytest.raises(vscodeext.ExtError) as e:
        vscodeext.install()
    assert e.value.code == "link" and target.is_dir()
    with pytest.raises(vscodeext.ExtError):
        vscodeext.uninstall()
    assert target.is_dir()


def test_uninstall_removes_only_ours(extdir):
    other_dir, other = _other(extdir)
    (extdir / "extensions.json").write_text(json.dumps([other]))
    vscodeext.install()
    r = vscodeext.uninstall()
    assert r["removed"] == ["moni-token.launcher-0.1.0"] and r["unregistered"]
    assert json.loads((extdir / "extensions.json").read_text("utf-8")) == [other] and other_dir.is_dir()
    assert vscodeext.status()["installed"] is False
    assert vscodeext.uninstall() == {"id": "moni-token.launcher", "removed": [], "unregistered": False}


def test_cli_setup_vscode_ext(extdir, capsys):
    from moni_token.cli import main
    assert main(["setup", "vscode-ext", "--extensions-dir", str(extdir)]) == 0
    assert "installed moni-token.launcher" in capsys.readouterr().out and vscodeext.installed(extdir)
    assert main(["setup", "vscode-ext", "--remove", "--extensions-dir", str(extdir)]) == 0
    assert not vscodeext.installed(extdir)


def test_launch_page_says_whether_the_extension_is_installed(home):
    def line(html):
        return re.search(r'<p class="[^"]*" id="ext">([^<]*)</p>', html).group(1)

    def items(html):
        return re.search(r'<ol class="help">(.*?)</ol>', html).group(1)
    html = launchpage.render(launchpage.build("", None, NOW, code=CODE), "en")
    assert "not installed" in line(html) and "setup vscode-ext" in line(html)
    assert "moni_token extension starts" not in items(html)
    vscodeext.install()
    html = launchpage.render(launchpage.build("", None, NOW, code=CODE), "en")
    assert "moni-token.launcher 0.1.0: installed" in line(html) and "moni_token extension starts" in items(html)


# --- the extension source ----------------------------------------------------------------------------------------------

def test_extension_source_is_small_and_reaches_nothing_but_vscode():
    js = (EXT_SRC / "extension.js").read_text("utf-8")
    assert sorted(set(re.findall(r"require\('([^']+)'\)", js))) == ["fs", "os", "path", "vscode"]
    for bad in ("child_process", "fetch(", "sendText", "eval(", "Function(", "writeFile", "exec", "import("):
        assert bad not in js, bad
    m = json.loads((EXT_SRC / "package.json").read_text("utf-8"))
    assert m["activationEvents"] == ["onStartupFinished"] and m["main"] == "./extension.js"
    assert "dependencies" not in m and "scripts" not in m and m["capabilities"]["untrustedWorkspaces"]["supported"]
    assert vscodeext.ext_id(m) == "moni-token.launcher"
    assert "MONI_TOKEN_HOME" in js and "moniToken.launch" in js and ln.LAUNCH_KEY == "moniToken.launch"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_extension_js_parses():
    subprocess.run([NODE, "--check", str(EXT_SRC / "extension.js")], check=True, capture_output=True)


HARNESS = r"""
const Module = require('module');
const fs = require('fs');
const sc = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const created = [], warnings = [], listeners = {}, timeline = [], shows = [];
// Fake clock: the extension's setTimeout/clearTimeout (stagger and retry timers) run only when advance() passes them.
let now = 0, seq = 0;
const timers = new Map();
global.setTimeout = (f, ms) => { const id = ++seq; timers.set(id, { at: now + (ms || 0), f }); return id; };
global.clearTimeout = (id) => { timers.delete(id); };
const advance = (ms) => {
  const end = now + ms;
  for (;;) {
    let best = null;
    for (const [id, t] of timers) if (t.at <= end && (!best || t.at < best[1].at)) best = [id, t];
    if (!best) break;
    timers.delete(best[0]);
    now = best[1].at;
    best[1].f();
  }
  now = end;
};
// sc.openAt: {name: ms} - the user opens a terminal of that name at that time
Object.entries(sc.openAt || {}).forEach(([name, ms]) => setTimeout(() => vscode.window.terminals.push({ name }), ms));
// block = what VS Code's configuration reports; the workspace file on disk is written separately (writeWs), as the
// launcher does. sc.fileText replaces the file's text (e.g. JSON with comments the extension cannot parse).
let block = sc.block, folders = sc.folders;
const writeWs = (b) => {
  if (!sc.wsFile) return;
  const settings = b === undefined || b === null ? {} : { 'moniToken.launch': b };
  fs.writeFileSync(sc.wsFile, sc.fileText !== undefined ? sc.fileText : JSON.stringify({ folders: [], settings }));
};
writeWs(sc.block);
const vscode = {
  TerminalLocation: { Panel: 1, Editor: 2 },
  workspace: {
    workspaceFile: sc.wsFile ? { scheme: 'file', fsPath: sc.wsFile } : undefined,
    get workspaceFolders() { return folders.map((p) => ({ uri: { scheme: 'file', fsPath: p } })); },
    getConfiguration: () => ({ inspect: (k) => k === 'moniToken.launch'
      ? { globalValue: sc.userValue, workspaceValue: block, workspaceFolderValue: sc.userValue } : undefined }),
    onDidChangeConfiguration: (f) => { listeners.config = f; return { dispose() {} }; },
    onDidChangeWorkspaceFolders: (f) => { listeners.folders = f; return { dispose() {} }; },
  },
  window: {
    terminals: sc.open.map((name) => ({ name })),
    createTerminal: (o) => {
      created.push(o); timeline.push([now, o.name]); vscode.window.terminals.push({ name: o.name });
      return { show: (keep) => shows.push([o.name, keep]) };
    },
    showWarningMessage: (m) => warnings.push(m),
    showErrorMessage: (m) => warnings.push(m),
    createOutputChannel: () => ({ appendLine() {}, dispose() {} }),
    onDidCloseTerminal: (f) => { listeners.close = f; return { dispose() {} }; },
  },
};
const load = Module._load;
Module._load = function (req, ...rest) { return req === 'vscode' ? vscode : load.call(this, req, ...rest); };
process.env.MONI_TOKEN_HOME = sc.home;
process.env.PATH = sc.path;
const ext = require(sc.ext);
(() => {
  const out = { stagger: ext.STAGGER_MS };
  const ctx = { subscriptions: [] };
  ext.activate(ctx);
  out.first = created.splice(0);   // created synchronously by activate()
  if (sc.next) {
    advance(sc.next.atMs || 0);
    out.before = created.splice(0);
    block = sc.next.block; folders = sc.next.folders; writeWs(block);
    if (listeners.folders) listeners.folders({});
    if (listeners.config) listeners.config({ affectsConfiguration: (k) => k === 'moniToken.launch' });
    out.second = created.splice(0);
  }
  if (sc.stale) {
    // real runs 2026-12-14: the launcher rewrote the file, the folder event came, the configuration never caught up
    advance(sc.stale.atMs || 0);
    out.before = created.splice(0);
    folders = sc.stale.folders;
    if (sc.stale.fileFirst) writeWs(sc.stale.block);
    if (listeners.folders) listeners.folders({});
    out.atEvent = created.splice(0);
    if (!sc.stale.fileFirst) { block = sc.stale.block; writeWs(block); }   // file written late: a retry finds it
    advance(sc.stale.waitMs);
    out.later = created.splice(0);
  }
  if (sc.disposeAtMs !== undefined) {
    advance(sc.disposeAtMs - now);
    out.beforeDispose = created.splice(0);
    ctx.subscriptions.forEach((s) => s.dispose());
    out.timersAfterDispose = [...timers.values()].filter((t) => t.at > now).length;
  }
  if (sc.drainMs) {
    advance(sc.drainMs);
    out.drained = created.splice(0);
  }
  out.timeline = timeline;
  out.shows = shows;
  out.warnings = warnings;
  out.names = ['ok', 'a.b-c d', '.hidden', '한글_1', '-n', 'x.', 'a\'b', '..', 'a$b', 'a;b'].map(ext.nameOk);
  console.log(JSON.stringify(out));
  process.exit(0);
})();
"""


@pytest.fixture
def jsrun(tmp_path):
    if NODE is None:
        pytest.skip("node is not installed")
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / ("claude.exe" if sys.platform == "win32" else "claude")
    exe.write_text("")
    exe.chmod(0o755)
    h = tmp_path / "mt-home"
    (h / "workspaces").mkdir(parents=True)
    ws = h / "workspaces" / "launch-20261214-120000.code-workspace"
    ws.write_text("{}")

    def run(**sc):
        sc = {"home": str(h), "path": str(bindir), "ext": str(EXT_SRC / "extension.js"), "wsFile": str(ws),
              "open": [], "userValue": None, **sc}
        f = tmp_path / "sc.json"
        f.write_text(json.dumps(sc), encoding="utf-8")
        p = subprocess.run([NODE, str(harness), str(f)], capture_output=True, text=True, encoding="utf-8",
                           cwd=str(tmp_path), timeout=60)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)
    run.exe, run.ws, run.home = str(exe), ws, h
    return run


def _block(root: Path, items):
    return ln.workspace_doc(ln.check_root(str(root)), items, ext=True)["settings"][ln.LAUNCH_KEY]


PS_CMD = re.compile(r"^Set-Location -LiteralPath '((?:[^']|'')+)'; (?:& '((?:[^']|'')+)'|claude) (-c -n|-n) "
                    r"'((?:[^']|'')+)'; Write-Host ''; Write-Host 'moni_token: claude ended\. Restart: claude -c -n "
                    r"''((?:[^']|'')+)'''$")


def _claude_args(t: dict) -> list[str]:
    """The claude arguments of a created terminal: shellArgs directly, or parsed from the PowerShell command (#30)."""
    if t["shellArgs"][:3] != ["-NoLogo", "-NoExit", "-Command"]:
        return t["shellArgs"]
    m = PS_CMD.match(t["shellArgs"][3])
    assert m, t["shellArgs"][3]
    cwd, exe, flags, name, again = (g.replace("''", "'") if g else g for g in m.groups())
    assert cwd == t["cwd"] and name == again == t["name"]
    return flags.split() + [name]


def test_extension_starts_each_terminal_once_and_only_added_ones_later(jsrun, root):
    folders = [str((root / n).resolve()) for n in ("alpha", "beta", "gamma")]
    b1 = _block(root, [("alpha", "continue"), ("beta", "new")])
    b2 = _block(root, [("alpha", "continue"), ("beta", "new"), ("gamma", "new")])
    out = jsrun(block=b1, folders=folders[:2], open=["beta"], next={"block": b2, "folders": folders, "atMs": 6000})
    (a,) = out["first"]   # beta already has a terminal of that name: not started again
    assert out["before"] == []
    if sys.platform == "win32":   # through Windows PowerShell, claude.exe by its full path (#30)
        assert a["shellPath"].lower().endswith("\\system32\\windowspowershell\\v1.0\\powershell.exe")
        assert a["shellArgs"][3].startswith(f"Set-Location -LiteralPath '{folders[0]}'; & '{jsrun.exe}' -c -n 'alpha';")
    else:
        assert a["shellPath"] == jsrun.exe and a["shellArgs"] == ["-c", "-n", "alpha"]
    assert {k: a[k] for k in ("name", "cwd", "location", "isTransient")} == {
        "name": "alpha", "cwd": folders[0], "location": 1, "isTransient": True}
    assert set(a) == {"name", "cwd", "location", "isTransient", "shellPath", "shellArgs"}
    assert _claude_args(a) == ["-c", "-n", "alpha"]
    (g,) = out["second"]   # the launcher added gamma: only gamma starts
    assert g["name"] == "gamma" and _claude_args(g) == ["-n", "gamma"] and g["cwd"] == folders[2]
    assert out["warnings"] == []
    assert out["names"] == [True, True, True, True, False, False, False, False, False, False]


def test_extension_looks_again_when_the_settings_lag_behind_the_folders(jsrun, root):
    folders = [str((root / n).resolve()) for n in ("alpha", "beta", "gamma")]
    b1 = _block(root, [("alpha", "new"), ("beta", "new")])
    b2 = _block(root, [("alpha", "new"), ("beta", "new"), ("gamma", "continue")])
    out = jsrun(block=b1, folders=folders[:2], stale={"folders": folders, "block": b2, "waitMs": 1500,
                                                      "atMs": 11000})
    assert [t["name"] for t in out["first"]] == ["alpha"] and [t["name"] for t in out["before"]] == ["beta"]
    assert out["atEvent"] == []   # gamma's folder is there, its entry not yet
    (g,) = out["later"]           # a retry finds it; alpha and beta are not started again
    assert g["name"] == "gamma" and _claude_args(g) == ["-c", "-n", "gamma"] and g["cwd"] == folders[2]
    assert out["warnings"] == []


def test_extension_reads_the_workspace_file_when_the_configuration_never_catches_up(jsrun, root):
    # real run 2026-12-14 16:47: file has 4 entries, folders=4, configuration still 3 after every retry
    folders = [str((root / n).resolve()) for n in ("alpha", "beta", "gamma")]
    b1 = _block(root, [("alpha", "new"), ("beta", "new")])
    b2 = _block(root, [("alpha", "new"), ("beta", "new"), ("gamma", "continue")])
    out = jsrun(block=b1, folders=folders[:2], stale={"folders": folders, "block": b2, "fileFirst": True,
                                                      "waitMs": 100, "atMs": 11000})
    assert [t["name"] for t in out["before"]] == ["beta"]
    (g,) = out["atEvent"]   # read from the file at the folder event itself
    assert g["name"] == "gamma" and _claude_args(g) == ["-c", "-n", "gamma"] and out["later"] == []


def _four(root: Path):
    names = ["alpha", "beta", "gamma", "delta"]
    (root / "delta").mkdir(exist_ok=True)
    return names, [str((root / n).resolve()) for n in names]


def test_extension_starts_terminals_one_after_another(jsrun, root):
    # 12-16/17: 8 claude sessions started in one tick made mnemento miss the 30 s MCP connect timeout in 7 of them.
    names, folders = _four(root)
    out = jsrun(block=_block(root, [(n, "new") for n in names]), folders=folders, drainMs=60000)
    gap = out["stagger"]
    assert gap == 5000
    assert [t["name"] for t in out["first"]] == ["alpha"]   # only the first one synchronously
    assert [t["name"] for t in out["drained"]] == names[1:]
    assert out["timeline"] == [[i * gap, n] for i, n in enumerate(names)]
    assert out["shows"] == [[n, True] for n in names]   # the panel is shown after each, focus kept


def test_staggered_entry_is_skipped_when_its_terminal_was_opened_while_it_waited(jsrun, root):
    names, folders = _four(root)
    out = jsrun(block=_block(root, [(n, "new") for n in names]), folders=folders, openAt={"beta": 2000},
                drainMs=60000)
    # beta skipped at its turn (5 s); nothing started there, so gamma goes at once and delta one gap later
    assert out["timeline"] == [[0, "alpha"], [5000, "gamma"], [10000, "delta"]]


def test_entry_added_while_the_queue_drains_joins_the_same_chain(jsrun, root):
    names, folders = _four(root)
    b1 = _block(root, [(n, "new") for n in names[:3]])
    b2 = _block(root, [(n, "new") for n in names])
    out = jsrun(block=b1, folders=folders[:3], next={"block": b2, "folders": folders, "atMs": 6000}, drainMs=60000)
    assert [t["name"] for t in out["before"]] == ["beta"] and out["second"] == []   # delta waits behind gamma
    # each name once, the same gap throughout: no second chain started by the folder/config events
    assert out["timeline"] == [[0, "alpha"], [5000, "beta"], [10000, "gamma"], [15000, "delta"]]


def test_dispose_clears_the_pending_stagger_timer(jsrun, root):
    names, folders = _four(root)
    out = jsrun(block=_block(root, [(n, "new") for n in names]), folders=folders, disposeAtMs=7000, drainMs=60000)
    assert [t["name"] for t in out["beforeDispose"]] == ["beta"]
    assert out["timersAfterDispose"] == 0 and out["drained"] == []
    assert [n for _, n in out["timeline"]] == ["alpha", "beta"]


def test_extension_falls_back_to_the_configuration_when_the_file_is_not_plain_json(jsrun, root):
    folders = [str((root / "alpha").resolve())]
    out = jsrun(block=_block(root, [("alpha", "new")]), folders=folders, fileText='{ // hand edit\n}')
    assert [t["name"] for t in out["first"]] == ["alpha"]


def test_extension_refuses_entries_it_did_not_expect(jsrun, root):
    folders = [str((root / n).resolve()) for n in ("alpha", "beta")]
    good = _block(root, [("alpha", "new")])
    bad = [{"name": "alpha", "cwd": folders[0], "args": ["-n", "alpha", "--dangerously-skip-permissions"]},
           {"name": "beta", "cwd": folders[0], "args": ["-n", "beta"]},          # cwd is another project's folder
           {"name": "beta", "cwd": folders[1], "args": ["-p", "beta"]},
           {"name": "beta", "cwd": folders[1], "args": ["-n", "beta"], "shell": "cmd"},
           {"name": "it's", "cwd": folders[1], "args": ["-n", "it's"]}]
    out = jsrun(block={"version": 1, "terminals": bad}, folders=folders)
    assert out["first"] == [] and out["warnings"] and "5 terminal entries refused" in out["warnings"][0]
    out = jsrun(block={"version": 2, "terminals": good["terminals"]}, folders=folders)
    assert out["first"] == []
    # a value in user settings or a project's .vscode/settings.json is never read
    out = jsrun(block=None, userValue=good, folders=folders)
    assert out["first"] == [] and out["warnings"] == []


def test_extension_does_nothing_outside_launcher_windows(jsrun, root, tmp_path):
    folders = [str((root / "alpha").resolve())]
    block = _block(root, [("alpha", "new")])
    other = tmp_path / "launch-20261214-120000.code-workspace"   # right name, wrong folder
    other.write_text("{}")
    renamed = jsrun.home / "workspaces" / "mine.code-workspace"   # right folder, not a launcher name
    renamed.write_text("{}")
    for ws in (None, str(other), str(renamed)):
        assert jsrun(block=block, folders=folders, wsFile=ws)["first"] == [], ws
    assert len(jsrun(block=block, folders=folders)["first"]) == 1


def test_extension_without_claude_on_path_starts_nothing(jsrun, root, tmp_path):
    folders = [str((root / "alpha").resolve())]
    out = jsrun(block=_block(root, [("alpha", "new")]), folders=folders, path=str(tmp_path / "empty"))
    assert out["first"] == [] and "claude was not found" in out["warnings"][0]


@pytest.mark.skipif(sys.platform != "win32", reason="claude.cmd is the Windows npm install")
def test_extension_falls_back_to_powershell_for_an_npm_claude(jsrun, root, tmp_path):
    npm = tmp_path / "npm"
    npm.mkdir()
    (npm / "claude.cmd").write_text("")
    folders = [str((root / "beta").resolve())]
    (t,) = jsrun(block=_block(root, [("beta", "continue")]), folders=folders, path=str(npm))["first"]
    assert t["shellPath"].lower().endswith("\\system32\\windowspowershell\\v1.0\\powershell.exe")
    assert t["shellArgs"] == ["-NoLogo", "-NoExit", "-Command",
                              f"Set-Location -LiteralPath '{folders[0]}'; claude -c -n 'beta'; Write-Host ''; "
                              "Write-Host 'moni_token: claude ended. Restart: claude -c -n ''beta'''"]
    assert t["cwd"] == folders[0] and "-NoProfile" not in t["shellArgs"]


PS_HARNESS = r"""
const Module = require('module');
const load = Module._load;
Module._load = function (req, ...rest) {
  return req === 'vscode' ? { TerminalLocation: { Panel: 1 } } : load.call(this, req, ...rest);
};
const ext = require(process.argv[2]);
const env = { SystemRoot: 'C:\\Windows' };
const out = [
  ext.terminalOptions({ name: 'my proj', cwd: "C:\\it's here\\my proj", args: ['-n', 'my proj'] },
                      { kind: 'exe', path: "C:\\Users\\o'neil\\bin\\claude.exe" }, env, true),
  ext.terminalOptions({ name: 'a', cwd: '/home/a', args: ['-c', '-n', 'a'] }, { kind: 'exe', path: '/bin/claude' }, env,
                      false),
];
console.log(JSON.stringify(out));
"""


def test_powershell_command_quotes_every_value_and_keeps_the_profile(tmp_path):
    if NODE is None:
        pytest.skip("node is not installed")
    h = tmp_path / "ps.js"
    h.write_text(PS_HARNESS, encoding="utf-8")
    p = subprocess.run([NODE, str(h), str(EXT_SRC / "extension.js")], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr
    win, other = json.loads(p.stdout)
    assert win["shellPath"] == "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
    assert win["shellArgs"][:3] == ["-NoLogo", "-NoExit", "-Command"] and "-NoProfile" not in win["shellArgs"]
    assert win["shellArgs"][3] == ("Set-Location -LiteralPath 'C:\\it''s here\\my proj'; "
                                   "& 'C:\\Users\\o''neil\\bin\\claude.exe' -n 'my proj'; Write-Host ''; "
                                   "Write-Host 'moni_token: claude ended. Restart: claude -c -n ''my proj'''")
    assert _claude_args(win) == ["-n", "my proj"]
    # macOS/Linux: claude stays the terminal's own process, as before
    assert other["shellPath"] == "/bin/claude" and other["shellArgs"] == ["-c", "-n", "a"]


@pytest.mark.skipif(sys.platform != "win32", reason="runs Windows PowerShell")
def test_powershell_parses_the_command_into_the_expected_call(tmp_path):
    # Let PowerShell's own parser read the command: one Set-Location, one call of the exe with exactly these arguments.
    cmd = ("Set-Location -LiteralPath 'C:\\it''s here\\my proj'; & 'C:\\o''neil\\claude.exe' -c -n 'my proj'; "
           "Write-Host ''; Write-Host 'moni_token: claude ended. Restart: claude -c -n ''my proj'''")
    script = tmp_path / "parse.ps1"
    script.write_text(
        "$t=$null;$e=$null;$a=[System.Management.Automation.Language.Parser]::ParseInput($env:MT_CMD,[ref]$t,[ref]$e);"
        "if($e.Count){'ERR';exit 1};"
        "$a.FindAll({param($n) $n -is [System.Management.Automation.Language.CommandAst]},$true)|"
        "%{ ($_.CommandElements|%{ if($_.Value -ne $null){$_.Value}else{$_.Extent.Text} }) -join '|' }",
        encoding="utf-8")
    p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script)],
                       capture_output=True, text=True, env={**os.environ, "MT_CMD": cmd}, timeout=60)
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines()[:4] == [
        "Set-Location|-LiteralPath|C:\\it's here\\my proj", "C:\\o'neil\\claude.exe|-c|-n|my proj",
        "Write-Host|", "Write-Host|moni_token: claude ended. Restart: claude -c -n 'my proj'"]