"""The launcher (issue #25, ADR-0016): open chosen projects in one VS Code window, one Claude terminal each.

The map server's /launch page calls this. What it does, and nothing more:

- lists the immediate subfolders of the configured root ([launcher] root), with the activity moni_token already has;
- writes a multi-root `.code-workspace` file under ~/.moni_token/workspaces/ with one `claude` task per project
  (`runOptions.runOn: "folderOpen"`) and a `claude: <name>` terminal profile as a manual fallback;
- starts the VS Code CLI on that file: a fixed executable (Code.exe + its cli.js, the same pair `code.cmd` runs),
  the arguments as a list, never through a shell, no other command;
- keeps the recent launches in usage.db (`launches`).

Every project folder must resolve to an immediate child of the root: no `..`, no other absolute path, no UNC path, no
symlink or junction. No LLM, no network, Claude Code's logs are not touched.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import config

NAME_RX = re.compile(r"\.?\w[\w.\- ]{0,99}")   # a project folder name the launcher accepts (Unicode letters allowed)
WS_RX = re.compile(r"[A-Za-z0-9_-]{1,60}")      # a workspace file name we write
ROOT_BAD = set("'\"`$;&|<>%!^\r\n\t\0")         # never in a root: it goes into the terminal profile's command line
MODES = ("new", "continue")
MAX_PROJECTS = 20
LABEL_MAX = 80
LAUNCH_TIMEOUT_S = 30
HISTORY_N = 30
WEEK_MS = 7 * 86_400_000
WIN = sys.platform == "win32"


class LaunchError(Exception):
    """`code` is a short reason the page shows (translated there); no path or output from a process."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail


def workspaces_dir() -> Path:
    return config.data_dir() / "workspaces"


# --- the path guard ---------------------------------------------------------------------------------------------------

def _is_unc(s: str) -> bool:
    return s.startswith("\\\\") or s.startswith("//")


def _norm(p) -> str:
    s = str(p).replace("\\", "/").rstrip("/")
    return s.casefold() if WIN else s


def check_root(s) -> Path:
    """The root folder as the owner typed it -> its resolved path, or LaunchError("root")."""
    if not isinstance(s, str) or not s.strip() or len(s) > 260 or any(c in ROOT_BAD for c in s):
        raise LaunchError("root")
    s = s.strip()
    if _is_unc(s):
        raise LaunchError("root_unc")
    p = Path(s)
    if not p.is_absolute() or (WIN and not p.drive):
        raise LaunchError("root")
    try:
        r = p.resolve(strict=True)
    except OSError:
        raise LaunchError("root_missing") from None
    if not r.is_dir():
        raise LaunchError("root_missing")
    if _is_unc(str(r)):   # a mapped network drive resolves to its UNC path
        raise LaunchError("root_unc")
    return r


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or p.is_junction()
    except OSError:
        return True


def name_ok(name) -> bool:
    return (isinstance(name, str) and bool(NAME_RX.fullmatch(name)) and not name.endswith((".", " "))
            and name not in (".", ".."))


def project_path(root: Path, name) -> Path:
    """A project name from a request -> its folder, only if it is an immediate, real (not linked) child of `root`
    (already resolved by check_root)."""
    if not name_ok(name):
        raise LaunchError("name")
    p = root / name
    if _is_link(p):
        raise LaunchError("link")
    if not p.is_dir():
        raise LaunchError("missing")
    try:
        r = p.resolve(strict=True)
    except OSError:
        raise LaunchError("missing") from None
    if _is_unc(str(r)) or _norm(r.parent) != _norm(root) or _norm(r.name) != _norm(name):
        raise LaunchError("outside")
    return r


# --- the project list -------------------------------------------------------------------------------------------------

def activity(con, root: Path, now_ms: int) -> dict[str, dict]:
    """Per first folder under `root` (casefolded name): last call, tokens this week, and whether a main session ran in
    exactly that folder (what `claude -c` would continue). From usage.db's calls; the logs are not read here."""
    pre = _norm(root) + "/"
    out: dict[str, dict] = {}
    if con is None:
        return out
    rows = con.execute("SELECT cwd, MAX(ts_ms), SUM(CASE WHEN ts_ms >= ? THEN input + output + cache_read + cache_5m"
                       " + cache_1h ELSE 0 END), SUM(CASE WHEN is_sidechain = 0 THEN 1 ELSE 0 END), "
                       "MAX(CASE WHEN is_sidechain = 0 THEN ts_ms END) FROM calls WHERE cwd IS NOT NULL GROUP BY cwd",
                       (now_ms - WEEK_MS,)).fetchall()
    for cwd, last, week, main_n, main_last in rows:
        n = _norm(cwd)
        if not n.startswith(pre):
            continue
        rest = n[len(pre):]
        key = rest.split("/")[0].casefold()
        a = out.setdefault(key, dict(last_ms=None, tokens_week=0, session_ms=None))
        a["last_ms"] = max(a["last_ms"] or 0, last or 0) or None
        a["tokens_week"] += week or 0
        if "/" not in rest and main_n:
            a["session_ms"] = max(a["session_ms"] or 0, main_last or 0) or None
    return out


def list_projects(root: Path, con=None, now_ms: int | None = None) -> list[dict]:
    """The immediate subfolders of `root`, most recently active first. `ok` False (with `why`) for a folder the
    launcher will not open: a name it does not accept, or a link."""
    now_ms = now_ms or int(time.time() * 1000)
    act = activity(con, root, now_ms)
    out = []
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    for e in entries:
        try:
            if not e.is_dir():   # follows links: a linked folder is listed, then refused below
                continue
        except OSError:
            continue
        why = None if name_ok(e.name) else "name"
        if why is None and _is_link(Path(e.path)):
            why = "link"
        a = act.get(e.name.casefold(), {})
        out.append(dict(name=e.name, ok=why is None, why=why, last_ms=a.get("last_ms"),
                        tokens_week=a.get("tokens_week", 0), session_ms=a.get("session_ms"),
                        hidden=e.name.startswith(".")))
    out.sort(key=lambda r: (-(r["last_ms"] or 0), r["name"].casefold()))
    return out


# --- the workspace file -----------------------------------------------------------------------------------------------

def _posix(p: Path) -> str:
    return str(p).replace("\\", "/")


def _profile(path: str, mode: str) -> tuple[str, dict]:
    """The manual fallback: a terminal profile that starts claude in the folder. `path` passed the guard (an
    accepted name under a root with none of ROOT_BAD), so it cannot close the quotes."""
    cmd = "claude -c" if mode == "continue" else "claude"
    if WIN:
        return "windows", dict(path="powershell.exe", overrideName=True, icon="terminal",
                               args=["-NoLogo", "-NoExit", "-Command",
                                     f"Set-Location -LiteralPath '{path}'; {cmd}"])
    return "linux" if sys.platform.startswith("linux") else "osx", dict(
        path="/bin/sh", overrideName=True, icon="terminal", args=["-c", f"cd '{path}' && exec {cmd}"])


def _task(name: str, path: str, mode: str) -> dict:
    return {"label": f"claude: {name}", "type": "shell", "command": "claude",
            "args": ["-c"] if mode == "continue" else [], "options": {"cwd": path},
            "isBackground": True, "problemMatcher": [],
            "presentation": {"reveal": "always", "panel": "dedicated", "focus": False, "echo": False,
                             "clear": False, "showReuseMessage": False},
            "runOptions": {"runOn": "folderOpen", "instanceLimit": 1}}


def workspace_doc(root: Path, items: list[tuple[str, str]]) -> dict:
    """A multi-root workspace: the folders, one automatic `claude` task per folder (new session, or `claude -c` to
    continue the last one there), one `claude: <name>` terminal profile per folder, terminals in the editor area."""
    folders, tasks, profiles, plat = [], [], {}, None
    for name, mode in items:
        path = _posix(project_path(root, name))
        folders.append({"name": name, "path": path})
        tasks.append(_task(name, path, mode))
        plat, prof = _profile(path, mode)
        profiles[f"claude: {name}"] = prof
    settings = {"terminal.integrated.defaultLocation": "editor"}
    if profiles:
        settings[f"terminal.integrated.profiles.{plat}"] = profiles
    return {"folders": folders, "settings": settings, "tasks": {"version": "2.0.0", "tasks": tasks}}


def workspace_path(name: str) -> Path:
    if not isinstance(name, str) or not WS_RX.fullmatch(name):
        raise LaunchError("workspace")
    return workspaces_dir() / f"{name}.code-workspace"


def write_workspace(name: str, doc: dict) -> Path:
    path = workspace_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)   # an open window sees one change and reloads its folders
    return path


def new_workspace_name(now_ms: int) -> str:
    base = "launch-" + datetime.fromtimestamp(now_ms / 1000).strftime("%Y%m%d-%H%M%S")
    name, n = base, 1
    while workspace_path(name).exists():
        n += 1
        name = f"{base}-{n}"
    return name


# --- finding and starting the VS Code CLI -----------------------------------------------------------------------------

def _cli_js(inst: Path) -> Path | None:
    """cli.js of an install: the folder bin/code.cmd names (VS Code 1.10x+ keeps it under a per-version folder),
    else the older flat layout, else the newest per-version folder. Reads code.cmd, never runs it."""
    try:
        m = re.search(r"%~dp0\.\.\\(?:([0-9A-Za-z._-]+)\\)?resources\\app\\out\\cli\.js",
                      (inst / "bin" / "code.cmd").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        m = None
    if m:
        c = (inst / m.group(1) if m.group(1) else inst) / "resources" / "app" / "out" / "cli.js"
        if c.is_file():
            return c
    flat = inst / "resources" / "app" / "out" / "cli.js"
    if flat.is_file():
        return flat
    vers = [c for c in inst.glob("*/resources/app/out/cli.js") if c.is_file()]
    return max(vers, key=lambda c: c.stat().st_mtime) if vers else None


def find_code(env=None, which=shutil.which) -> list[str] | None:
    """The argv prefix that runs the VS Code CLI without a shell, or None.

    Windows: `code` on PATH is `bin\\code.cmd`, a batch file. Running a .cmd always goes through cmd.exe, whose
    quoting rules differ from CreateProcess's (the BatBadBut class of injection), so it is never run. Instead the pair
    it runs is: `Code.exe <cli.js>` with ELECTRON_RUN_AS_NODE=1 (see open_workspace). Elsewhere `code` is a script
    run directly (exec, no shell)."""
    env = os.environ if env is None else env
    if not WIN:
        w = which("code")
        return [w] if w else None
    installs = []
    w = which("code")
    if w:
        installs.append(Path(w).resolve().parent.parent)
    if env.get("LOCALAPPDATA"):
        installs.append(Path(env["LOCALAPPDATA"]) / "Programs" / "Microsoft VS Code")
    for var in ("ProgramFiles", "ProgramW6432"):
        if env.get(var):
            installs.append(Path(env[var]) / "Microsoft VS Code")
    for inst in installs:
        exe = inst / "Code.exe"
        if not exe.is_file():
            continue
        cli = _cli_js(inst)
        if cli:
            return [str(exe), str(cli)]
    return None


def _child_env(prefix: list[str]) -> dict:
    """The server's environment minus what would confuse the new window: VS Code / Electron variables (a server
    started from a VS Code terminal carries the IPC hook of that window) and Claude Code's own session variables
    (a `claude` started under them would think it runs inside another session)."""
    drop = ("VSCODE_", "ELECTRON_", "CLAUDE_CODE_")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(drop) and k.upper() != "CLAUDECODE"}
    if WIN and len(prefix) == 2:
        env["ELECTRON_RUN_AS_NODE"] = "1"   # what code.cmd sets: Code.exe runs cli.js as Node
    return env


def _default_run(argv, **kw):
    return subprocess.run(argv, **kw)


def open_workspace(ws: Path, code: list[str] | None = None, run=None) -> list[str]:
    """`<VS Code CLI> <workspace file>`: the only process the launcher starts. Returns the argv used."""
    ws = Path(ws)
    try:
        r = ws.resolve(strict=True)
    except OSError:
        raise LaunchError("workspace") from None
    if (r.suffix != ".code-workspace" or _norm(r.parent) != _norm(workspaces_dir().resolve())
            or not WS_RX.fullmatch(r.stem) or not r.is_file()):
        raise LaunchError("workspace")
    prefix = code if code is not None else find_code()
    if not prefix:
        raise LaunchError("code_missing")
    argv = [*prefix, str(r)]
    try:
        p = (run or _default_run)(argv, env=_child_env(prefix), shell=False, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=LAUNCH_TIMEOUT_S,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise LaunchError("code_timeout") from None
    except OSError:
        raise LaunchError("code_missing") from None
    if getattr(p, "returncode", 0) != 0:
        raise LaunchError("code_failed")
    return argv


# --- request bodies ---------------------------------------------------------------------------------------------------

def parse_items(raw) -> list[tuple[str, str]]:
    """[{"name": str, "mode": "new" | "continue"}, ...] -> [(name, mode)]; 1..MAX_PROJECTS, no duplicates."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_PROJECTS:
        raise LaunchError("fields")
    out, seen = [], set()
    for it in raw:
        if not isinstance(it, dict) or set(it) - {"name", "mode"} or not isinstance(it.get("name"), str):
            raise LaunchError("fields")
        mode = it.get("mode", "new")
        if mode not in MODES or not name_ok(it["name"]) or it["name"].casefold() in seen:
            raise LaunchError("fields")
        seen.add(it["name"].casefold())
        out.append((it["name"], mode))
    return out


def label_ok(s) -> bool:
    return isinstance(s, str) and 0 < len(s.strip()) <= LABEL_MAX and not any(ord(c) < 32 for c in s)


# --- recent launches (usage.db) ---------------------------------------------------------------------------------------

def _row(r) -> dict:
    return dict(id=r[0], name=r[1], label=r[2], root=r[3], projects=json.loads(r[4]), workspace=r[5],
                created_ms=r[6], last_ms=r[7])


COLS = "id, name, label, root, projects_json, workspace, created_ms, last_ms"


def history(con, n: int = HISTORY_N) -> list[dict]:
    return [_row(r) for r in con.execute(f"SELECT {COLS} FROM launches ORDER BY last_ms DESC, id DESC LIMIT ?", (n,))]


def get(con, launch_id) -> dict:
    if not isinstance(launch_id, int) or isinstance(launch_id, bool):
        raise LaunchError("fields")
    r = con.execute(f"SELECT {COLS} FROM launches WHERE id = ?", (launch_id,)).fetchone()
    if not r:
        raise LaunchError("not_found")
    return _row(r)


def _items_json(items) -> str:
    return json.dumps([{"name": n, "mode": m} for n, m in items], ensure_ascii=False)


def rename(con, launch_id, label) -> None:
    get(con, launch_id)
    if not label_ok(label):
        raise LaunchError("fields")
    con.execute("UPDATE launches SET label = ? WHERE id = ?", (label.strip(), launch_id))
    con.commit()


def delete(con, launch_id) -> None:
    """Only the entry; the workspace file stays (a window may still have it open)."""
    get(con, launch_id)
    con.execute("DELETE FROM launches WHERE id = ?", (launch_id,))
    con.commit()


# --- the page's actions -----------------------------------------------------------------------------------------------

def _root(root_s: str) -> Path:
    if not root_s:
        raise LaunchError("no_root")
    return check_root(root_s)


def launch(con, root_s: str, raw_items, label=None, now_ms: int | None = None, code=None, run=None) -> dict:
    """New launch: write a workspace for the chosen projects, open it, remember it."""
    now_ms = now_ms or int(time.time() * 1000)
    root = _root(root_s)
    items = parse_items(raw_items)
    if label is not None and not label_ok(label):
        raise LaunchError("fields")
    doc = workspace_doc(root, items)   # runs the guard on every project
    name = new_workspace_name(now_ms)
    ws = write_workspace(name, doc)
    argv = open_workspace(ws, code, run)
    cur = con.execute("INSERT INTO launches (name, label, root, projects_json, workspace, created_ms, last_ms) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?)", (name, (label or "").strip() or ", ".join(n for n, _ in items),
                                                       _posix(root), _items_json(items), str(ws), now_ms, now_ms))
    con.commit()
    return dict(id=cur.lastrowid, workspace=str(ws), argv=argv)


def _same_root(entry: dict, root: Path) -> None:
    if _norm(entry["root"]) != _norm(root):
        raise LaunchError("root_changed")


def reopen(con, root_s: str, launch_id, now_ms: int | None = None, code=None, run=None) -> dict:
    """Re-create the entry's workspace file from the stored list (re-checked against today's root) and open it."""
    now_ms = now_ms or int(time.time() * 1000)
    e = get(con, launch_id)
    root = _root(root_s)
    _same_root(e, root)
    items = [(p["name"], p["mode"]) for p in e["projects"]]
    ws = write_workspace(e["name"], workspace_doc(root, items))
    argv = open_workspace(ws, code, run)
    con.execute("UPDATE launches SET last_ms = ? WHERE id = ?", (now_ms, launch_id))
    con.commit()
    return dict(id=launch_id, workspace=str(ws), argv=argv)


def add(con, root_s: str, launch_id, raw_items, now_ms: int | None = None, code=None, run=None) -> dict:
    """Add projects to a launch whose window may be open: rewrite its workspace file (an open window reloads its
    folders from it), then run the CLI on it (focuses that window, or opens it when it was closed).

    VS Code runs `folderOpen` tasks once per window, when it opens (verified in VS Code 1.150's RunAutomaticTasks),
    so an added folder's `claude` task does not start by itself in a window that is already open: the page tells the
    owner to run the `claude: <name>` task or terminal profile there, one click."""
    now_ms = now_ms or int(time.time() * 1000)
    e = get(con, launch_id)
    root = _root(root_s)
    _same_root(e, root)
    have = [(p["name"], p["mode"]) for p in e["projects"]]
    known = {n.casefold() for n, _ in have}
    new = [(n, m) for n, m in parse_items(raw_items) if n.casefold() not in known]
    if not new:
        raise LaunchError("nothing_new")
    items = have + new
    if len(items) > MAX_PROJECTS:
        raise LaunchError("too_many")
    ws = write_workspace(e["name"], workspace_doc(root, items))
    con.execute("UPDATE launches SET projects_json = ?, last_ms = ? WHERE id = ?", (_items_json(items), now_ms,
                                                                                  launch_id))
    con.commit()
    argv = open_workspace(ws, code, run)
    return dict(id=launch_id, workspace=str(ws), added=[n for n, _ in new], argv=argv)
