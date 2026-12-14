"""Claude Code plugin helpers (issue #14, ADR-0009).

A marketplace install lives in ~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/, and an old version's folder is
deleted 14 days after an update. So nothing that outlives a session (the status line, the scheduled tasks, a map server
started from a command) may point into that folder. `ensure_env` installs a non-editable copy into
~/.moni_token/venv, and those long-lived entry points run from there.

No LLM, no network: the only processes started are `uv` (local install), Python itself, and the browser for a
127.0.0.1 URL. Writing ~/.claude/settings.json happens only when the user runs the status line setup.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from . import __version__, config

HOST = "127.0.0.1"
DEFAULT_PORT = 4990
PAGES = {"map": "/", "usage": "/usage", "accuracy": "/accuracy", "github": "/github", "lg": "/lg",
         "prompts": "/prompts", "launch": "/launch"}
OUR_EXE = re.compile(r'^\s*("[^"]*moni-token-statusline(?:\.exe)?"|\S*moni-token-statusline(?:\.exe)?)')


# --- stable environment -------------------------------------------------------------------------------------------

def env_dir() -> Path:
    return config.data_dir() / "venv"


def env_bin(env: Path | None = None) -> Path:
    env = env or env_dir()
    return env / ("Scripts" if sys.platform == "win32" else "bin")


def env_python(env: Path | None = None, windowless: bool = False) -> Path:
    b = env_bin(env)
    if sys.platform != "win32":
        return b / "python"
    w = b / "pythonw.exe"
    return w if windowless and w.exists() else b / "python.exe"


def statusline_exe(env: Path | None = None) -> Path:
    return env_bin(env) / ("moni-token-statusline.exe" if sys.platform == "win32" else "moni-token-statusline")


def stamp_path(env: Path | None = None) -> Path:
    return (env or env_dir()) / "moni_token.version"


def installed_version(env: Path | None = None) -> str | None:
    try:
        return stamp_path(env).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def source_root() -> Path | None:
    """The project folder this code runs from (the plugin root under `uv run --project`), if it is one."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / "pyproject.toml").is_file() and (root / "src" / "moni_token").is_dir() else None


def find_uv() -> str | None:
    return os.environ.get("UV") or shutil.which("uv")   # `uv run` sets UV to its own path


def env_commands(uv: str, source: Path, env: Path) -> list[list[str]]:
    py = env_python(env)
    return [[uv, "venv", "--quiet", "--allow-existing", "--python", ">=3.12", str(env)],
            [uv, "pip", "install", "--quiet", "--python", str(py), "--reinstall-package", "moni-token", str(source)]]


def ensure_env(source: Path | None = None, env: Path | None = None, run=subprocess.run) -> tuple[bool, str]:
    """Install this version into the stable env (skipped when it already holds this version)."""
    env = env or env_dir()
    if installed_version(env) == __version__ and statusline_exe(env).exists():
        return True, f"{env.as_posix()} already has moni_token {__version__}"
    source = source or source_root()
    if source is None:
        return False, "no source folder to install from (run this through the plugin, or pass --source)"
    uv = find_uv()
    if not uv:
        return False, "uv not found (https://docs.astral.sh/uv/)"
    for cmd in env_commands(uv, source, env):
        r = run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode:
            return False, (r.stderr or r.stdout or "").strip() or f"failed: {' '.join(cmd[:3])}"
    env.mkdir(parents=True, exist_ok=True)
    stamp_path(env).write_text(__version__, encoding="utf-8")
    return True, f"installed moni_token {__version__} into {env.as_posix()}"


def stale_hint() -> str | None:
    v = installed_version()
    if v and v != __version__:
        return (f"note: the status line / scheduled tasks run moni_token {v} from {env_dir().as_posix()}; this is "
                f"{__version__}. Run /moni-token:statusline or /moni-token:install-task once to refresh it.")
    return None


# --- status line --------------------------------------------------------------------------------------------------

def settings_path() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "settings.json"


def command_for(exe: Path) -> str:
    """Forward slashes: on Windows Claude Code runs the command through Git Bash, which drops backslashes."""
    p = exe.as_posix()
    return f'"{p}"' if " " in p else p


def bash_quote(s: str) -> str:
    """Double-quote for Git Bash. A backslash is doubled only where bash would eat it, so a plain Windows path
    (`C:\\Users\\...\\statusline.cmd`) stays readable and also works when the status line runs through PowerShell."""
    s = re.sub(r'\\(?=["$`\\]|$)', r"\\\\", s)
    return '"' + re.sub(r'(["$`])', r"\\\1", s) + '"'


def is_ours(cmd: str) -> bool:
    return bool(OUR_EXE.match(cmd or ""))


def plan_statusline(settings: dict, ours: str, replace: bool = False) -> tuple[dict, str]:
    """New settings and what changed. Keeps every other key, and a previous command via --wrap."""
    new = dict(settings)
    old = settings.get("statusLine")
    old_cmd = old.get("command", "") if isinstance(old, dict) else ""
    sl = dict(old) if isinstance(old, dict) else {}
    sl["type"] = "command"
    if is_ours(old_cmd):
        sl["command"] = OUR_EXE.sub(lambda m: ours, old_cmd, count=1)   # keep its --wrap / --lang
        action = "unchanged" if sl["command"] == old_cmd else "updated"
    elif old_cmd and not replace:
        sl["command"] = f"{ours} --wrap {bash_quote(old_cmd)}"
        action = "wrapped"
    else:
        sl["command"] = ours
        action = "replaced" if old_cmd else "added"
    new["statusLine"] = sl
    return new, action


def unwrap_arg(rest: str) -> str | None:
    m = re.search(r'--wrap\s+"((?:[^"\\]|\\.)*)"', rest)
    if m:
        return re.sub(r'\\(["\\$`])', r"\1", m.group(1))
    m = re.search(r"--wrap\s+(\S+)", rest)
    return m.group(1) if m else None


def plan_remove(settings: dict) -> tuple[dict, str]:
    new = dict(settings)
    old = settings.get("statusLine")
    cmd = old.get("command", "") if isinstance(old, dict) else ""
    if not is_ours(cmd):
        return new, "not ours"
    inner = unwrap_arg(OUR_EXE.sub("", cmd, count=1))
    if inner:
        new["statusLine"] = dict(old, command=inner)
        return new, "unwrapped"
    del new["statusLine"]
    return new, "removed"


def load_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8-sig")
    d = json.loads(text) if text.strip() else {}
    if not isinstance(d, dict):
        raise ValueError("settings.json is not a JSON object")
    return d


def write_settings(path: Path, settings: dict) -> Path | None:
    """Back up the old file next to it, then replace it atomically."""
    backup = None
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_name(f"{path.name}.moni_token-{datetime.now():%Y%m%d-%H%M%S}.bak")
        shutil.copy2(path, backup)
    tmp = path.with_name(path.name + ".moni_token.tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return backup


def main_statusline(dry_run: bool = False, replace: bool = False, remove: bool = False,
                    path: Path | None = None, source: Path | None = None, run=subprocess.run) -> int:
    path = path or settings_path()
    try:
        cur = load_settings(path)
    except (ValueError, json.JSONDecodeError) as e:
        print(f"{path.as_posix()}: cannot read it as JSON ({e}); nothing changed")
        return 1
    if remove:
        new, action = plan_remove(cur)
    else:
        if not dry_run:
            ok, msg = ensure_env(source, run=run)
            print(msg)
            if not ok:
                return 1
        new, action = plan_statusline(cur, command_for(statusline_exe()), replace)
    print(f"statusLine before: {json.dumps(cur.get('statusLine'), ensure_ascii=False)}")
    print(f"statusLine after:  {json.dumps(new.get('statusLine'), ensure_ascii=False)}  ({action})")
    if dry_run or action in ("unchanged", "not ours"):
        print("dry run: nothing written" if dry_run else "nothing to change")
        return 0
    backup = write_settings(path, new)
    print(f"wrote {path.as_posix()}" + (f" (backup: {backup.as_posix()})" if backup else ""))
    print("It takes effect in the next new Claude Code session.")
    return 0


# --- scheduled task -----------------------------------------------------------------------------------------------

def main_task(interval: int, battery: bool, map_port: int | None, remove: bool = False,
              source: Path | None = None, run=subprocess.run) -> int:
    from . import task
    if remove:
        return task.main_uninstall()
    if sys.platform != "win32":
        return task.main_install(interval, battery, map_port)   # prints the Windows-only message
    ok, msg = ensure_env(source, run=run)
    print(msg)
    if not ok:
        return 1
    return task.main_install(interval, battery, map_port, python=env_python(windowless=True))


# --- local pages --------------------------------------------------------------------------------------------------

def listening(port: int, timeout: float = 0.3) -> bool:
    import socket   # 127.0.0.1 only: is our own map server up?
    try:
        with socket.create_connection((HOST, port), timeout=timeout):
            return True
    except OSError:
        return False


def server_python() -> Path:
    """The stable env when it exists (survives plugin updates), else the interpreter running now."""
    if installed_version() and env_python().exists():
        return env_python(windowless=True)
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return w if w.exists() else exe


def start_server(port: int, popen=subprocess.Popen) -> None:
    cmd = [str(server_python()), "-m", "moni_token.cli", "map", "--port", str(int(port))]
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000   # DETACHED, NEW_PROCESS_GROUP, NO_WINDOW
    else:
        kw["start_new_session"] = True
    popen(cmd, **kw)


def main_open(page: str, port: int = DEFAULT_PORT, browser: bool = True, wait_s: float = 10.0,
              popen=subprocess.Popen, is_up=listening, open_url=webbrowser.open) -> int:
    url = f"http://{HOST}:{port}{PAGES[page]}"
    if is_up(port):
        print(f"moni_token server is running on port {port}")
    else:
        start_server(port, popen)
        deadline = time.monotonic() + wait_s
        while not is_up(port):
            if time.monotonic() > deadline:
                print(f"started the server, but nothing answers on {HOST}:{port} yet; "
                      f"try `moni-token map --port {port}` in a terminal to see why")
                return 1
            time.sleep(0.25)
        print(f"started the moni_token server on port {port} (it stops at logoff; "
              f"/moni-token:install-task --map starts it at logon)")
    print(url)
    if browser:
        open_url(url)
    hint = stale_hint()
    if hint:
        print(hint)
    return 0
