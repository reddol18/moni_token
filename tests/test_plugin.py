"""Issue #14 / ADR-0009: the Claude Code plugin (manifests, commands, status line setup, stable env, open)."""
import fnmatch
import json
import re
import tomllib
from pathlib import Path

import pytest

from moni_token import __version__, plugin, task

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = ROOT / "commands"
PRE_RUN = re.compile(r"^!`([^`]+)`", re.MULTILINE)
RULE = re.compile(r"(Bash|PowerShell)\(([^)]*)\)")


def frontmatter(text: str) -> dict[str, str]:
    assert text.startswith("---\n")
    out = {}
    for line in text.split("---\n", 2)[1].splitlines():
        if line.strip().startswith("#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        out[k.strip()] = v.strip()
    return out


# --- manifests ----------------------------------------------------------------------------------------------------

def test_manifests_agree_with_the_package():
    pj = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    mp = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    py = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert pj["name"] == "moni-token" and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", pj["name"])
    assert pj["version"] == py["version"] == __version__
    assert pj["license"] == "MIT"
    assert mp["name"] and mp["owner"]["name"]
    assert [(p["name"], p["source"]) for p in mp["plugins"]] == [("moni-token", "./")]


def test_commands_exist_with_descriptions():
    names = {p.stem for p in COMMANDS.glob("*.md")}
    assert {"map", "usage", "statusline", "install-task"} <= names
    for p in COMMANDS.glob("*.md"):
        fm = frontmatter(p.read_text(encoding="utf-8"))
        assert fm.get("description"), p.name
        assert fm.get("disable-model-invocation") == "true", p.name   # each one starts or writes something


def files_with_pre_run():
    return [p for p in sorted(COMMANDS.glob("*.md")) if PRE_RUN.search(p.read_text(encoding="utf-8"))]


def test_pages_use_a_pre_run():
    assert {p.name for p in files_with_pre_run()} == {"map.md", "usage.md"}


@pytest.mark.parametrize("path", files_with_pre_run(), ids=lambda p: p.name)
def test_pre_run_is_pre_approved_for_both_shells_and_nothing_else(path):
    text = path.read_text(encoding="utf-8")
    fm = frontmatter(text)
    assert fm.get("shell") == "powershell"
    rules = RULE.findall(fm.get("allowed-tools", ""))
    for cmd in PRE_RUN.findall(text):
        cmd = cmd.replace("${CLAUDE_PLUGIN_ROOT}", "C:/x/moni_token")
        for tool in ("Bash", "PowerShell"):
            assert any(fnmatch.fnmatchcase(cmd, pat) for t, pat in rules if t == tool), (tool, cmd)
    for _, pat in rules:   # the grant lasts the turn: never setup / install-task / settings writes
        assert re.fullmatch(r"uv run --quiet --project \* moni-token (status|open (map|usage|accuracy))", pat), pat


def test_cli_accepts_what_the_commands_run():
    text = " ".join(p.read_text(encoding="utf-8") for p in COMMANDS.glob("*.md"))
    for sub in re.findall(r"moni-token (open \w+|setup \w+|status)", text):
        assert sub.split()[0] in ("open", "setup", "status")
    assert "setup statusline --dry-run" in text and "setup task --map" in text and "setup task --remove" in text


# --- status line settings -----------------------------------------------------------------------------------------

OURS = "C:/Users/me/.moni_token/venv/Scripts/moni-token-statusline.exe"


def test_command_uses_forward_slashes_and_quotes_spaces():
    assert plugin.command_for(Path(r"C:\Users\me\.moni_token\venv\Scripts\x.exe")) == \
        "C:/Users/me/.moni_token/venv/Scripts/x.exe"
    assert plugin.command_for(Path(r"C:\Users\Jane Doe\x.exe")) == '"C:/Users/Jane Doe/x.exe"'


def test_adds_when_there_is_none_and_keeps_other_keys():
    new, action = plugin.plan_statusline({"theme": "dark", "env": {"A": "1"}}, OURS)
    assert action == "added"
    assert new == {"theme": "dark", "env": {"A": "1"}, "statusLine": {"type": "command", "command": OURS}}


def test_wraps_an_existing_command_and_keeps_its_options():
    old = r"C:\Users\me\.claude\plugins\claude-hud\statusline.cmd"
    new, action = plugin.plan_statusline({"statusLine": {"type": "command", "command": old, "padding": 1}}, OURS)
    assert action == "wrapped"
    assert new["statusLine"]["padding"] == 1
    assert new["statusLine"]["command"] == OURS + ' --wrap "' + old + '"'   # backslashes kept: bash leaves \U alone
    # and removing gives the old command back exactly
    back, how = plugin.plan_remove(new)
    assert how == "unwrapped" and back["statusLine"] == {"type": "command", "command": old, "padding": 1}


def test_wrap_escapes_quotes_and_dollars_for_bash():
    cmd = 'node "a b.mjs" $HOME'
    new, _ = plugin.plan_statusline({"statusLine": {"type": "command", "command": cmd}}, OURS)
    assert new["statusLine"]["command"] == OURS + r' --wrap "node \"a b.mjs\" \$HOME"'
    assert plugin.plan_remove(new)[0]["statusLine"]["command"] == cmd


@pytest.mark.parametrize("cmd", [r"C:\a\b.cmd", "C:\\a\\", r'say \"hi\" \$x', r"a\\b", "plain"])
def test_wrap_round_trips(cmd):
    new, _ = plugin.plan_statusline({"statusLine": {"type": "command", "command": cmd}}, OURS)
    assert plugin.plan_remove(new)[0]["statusLine"]["command"] == cmd


def test_replace_drops_the_old_command():
    new, action = plugin.plan_statusline({"statusLine": {"type": "command", "command": "x"}}, OURS, replace=True)
    assert action == "replaced" and new["statusLine"]["command"] == OURS


def test_rerun_updates_our_path_and_keeps_wrap():
    old = 'E:/dev/moni_token/.venv/Scripts/moni-token-statusline.exe --wrap "hud.cmd" --lang ko'
    new, action = plugin.plan_statusline({"statusLine": {"type": "command", "command": old}}, OURS)
    assert action == "updated" and new["statusLine"]["command"] == OURS + ' --wrap "hud.cmd" --lang ko'
    again, action2 = plugin.plan_statusline(new, OURS)
    assert action2 == "unchanged" and again == new


def test_remove_ours_alone_and_leave_others_alone():
    new, how = plugin.plan_remove({"statusLine": {"type": "command", "command": OURS}, "x": 1})
    assert how == "removed" and new == {"x": 1}
    other = {"statusLine": {"type": "command", "command": "hud.cmd"}}
    assert plugin.plan_remove(other) == (other, "not ours")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MONI_TOKEN_HOME", str(tmp_path / "mt"))
    monkeypatch.setattr(plugin, "ensure_env", lambda source=None, env=None, run=None: (True, "env ok"))
    return tmp_path


def test_main_writes_settings_with_a_backup(home, capsys):
    s = home / "settings.json"
    s.write_text(json.dumps({"model": "opus", "statusLine": {"type": "command", "command": "hud.cmd"}}),
                 encoding="utf-8")
    assert plugin.main_statusline(path=s) == 0
    d = json.loads(s.read_text(encoding="utf-8"))
    assert d["model"] == "opus"
    assert d["statusLine"]["command"].endswith('moni-token-statusline' + ('.exe' if plugin.sys.platform == "win32"
                                                                         else '') + ' --wrap "hud.cmd"')
    assert "\\" not in d["statusLine"]["command"].split(" --wrap")[0]
    backups = list(home.glob("settings.json.moni_token-*.bak"))
    assert len(backups) == 1 and json.loads(backups[0].read_text(encoding="utf-8"))["statusLine"]["command"] == "hud.cmd"
    assert plugin.main_statusline(path=s, remove=True) == 0
    assert json.loads(s.read_text(encoding="utf-8"))["statusLine"]["command"] == "hud.cmd"


def test_dry_run_writes_nothing(home):
    s = home / "settings.json"
    s.write_text("{}", encoding="utf-8")
    assert plugin.main_statusline(dry_run=True, path=s) == 0
    assert s.read_text(encoding="utf-8") == "{}" and not list(home.glob("*.bak"))


def test_invalid_json_is_left_untouched(home, capsys):
    s = home / "settings.json"
    s.write_text("{ not json", encoding="utf-8")
    assert plugin.main_statusline(path=s) == 1
    assert s.read_text(encoding="utf-8") == "{ not json" and "nothing changed" in capsys.readouterr().out


def test_missing_settings_file_is_created(home):
    s = home / "sub" / "settings.json"
    assert plugin.main_statusline(path=s) == 0
    assert json.loads(s.read_text(encoding="utf-8"))["statusLine"]["type"] == "command"


# --- stable env -------------------------------------------------------------------------------------------------

class R:
    def __init__(self, rc=0):
        self.returncode, self.stdout, self.stderr = rc, "", "boom" if rc else ""


def test_ensure_env_installs_a_non_editable_copy_with_uv(tmp_path, monkeypatch):
    monkeypatch.setenv("UV", "uv.exe")
    calls = []
    env = tmp_path / "venv"
    ok, _ = plugin.ensure_env(tmp_path / "src", env, run=lambda cmd, **kw: calls.append(cmd) or R())
    assert ok and plugin.installed_version(env) == __version__
    assert calls[0][:2] == ["uv.exe", "venv"] and "--allow-existing" in calls[0]
    assert calls[1][:3] == ["uv.exe", "pip", "install"] and "-e" not in calls[1] and calls[1][-1] == str(tmp_path / "src")
    joined = " ".join(" ".join(c) for c in calls).lower()
    assert "claude" not in joined and "http" not in joined


def test_ensure_env_skips_when_current_and_reports_failures(tmp_path, monkeypatch):
    monkeypatch.setenv("UV", "uv")
    env = tmp_path / "venv"
    plugin.statusline_exe(env).parent.mkdir(parents=True)
    plugin.statusline_exe(env).write_text("")
    plugin.stamp_path(env).write_text(__version__)
    assert plugin.ensure_env(tmp_path, env, run=lambda *a, **k: pytest.fail("ran"))[0]
    plugin.stamp_path(env).write_text("0.0.1")
    ok, msg = plugin.ensure_env(tmp_path, env, run=lambda *a, **k: R(1))
    assert not ok and msg == "boom" and plugin.installed_version(env) == "0.0.1"


def test_stale_hint(tmp_path, monkeypatch):
    monkeypatch.setenv("MONI_TOKEN_HOME", str(tmp_path))
    assert plugin.stale_hint() is None
    plugin.env_dir().mkdir()
    plugin.stamp_path().write_text("0.0.1")
    assert "0.0.1" in plugin.stale_hint() and "/moni-token:statusline" in plugin.stale_hint()


def test_task_runs_from_the_stable_env(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MONI_TOKEN_HOME", str(tmp_path))
    monkeypatch.setattr(plugin.sys, "platform", "win32")
    monkeypatch.setattr(plugin, "ensure_env", lambda source=None, env=None, run=None: (True, "ok"))
    got = {}
    monkeypatch.setattr(task, "main_install", lambda i, b, m, python=None: got.update(i=i, b=b, m=m, py=python) or 0)
    assert plugin.main_task(2, True, 4990) == 0
    assert got["m"] == 4990 and Path(got["py"]).is_relative_to(tmp_path / "venv")


def test_install_script_uses_the_given_python(monkeypatch):
    scripts = []
    monkeypatch.setattr(task.sys, "platform", "win32")
    monkeypatch.setattr(task, "run_ps", lambda s: scripts.append(s) or type("R", (), {"returncode": 0, "stdout": "",
                                                                                      "stderr": ""})())
    task.main_install(2, True, 4990, python=Path(r"C:\stable\pythonw.exe"))
    assert "'C:\\stable\\pythonw.exe'" in scripts[0] and "'C:\\stable\\pythonw.exe'" in scripts[1]


# --- open -------------------------------------------------------------------------------------------------------

def test_open_uses_the_running_server(capsys):
    opened = []
    rc = plugin.main_open("usage", 4990, popen=lambda *a, **k: pytest.fail("spawned"), is_up=lambda p: True,
                          open_url=opened.append)
    assert rc == 0 and opened == ["http://127.0.0.1:4990/usage"]


def test_open_starts_a_detached_local_server(monkeypatch, capsys):
    ups = iter([False, False, True])
    spawned = []
    rc = plugin.main_open("map", 4997, browser=False, popen=lambda cmd, **kw: spawned.append((cmd, kw)),
                          is_up=lambda p: next(ups))
    assert rc == 0
    cmd, kw = spawned[0]
    assert cmd[1:] == ["-m", "moni_token.cli", "map", "--port", "4997"]
    assert kw["stdout"] is plugin.subprocess.DEVNULL
    assert "http://127.0.0.1:4997/" in capsys.readouterr().out


def test_open_gives_up_when_nothing_answers(capsys):
    rc = plugin.main_open("accuracy", 4997, browser=False, wait_s=0, popen=lambda *a, **k: None, is_up=lambda p: False)
    assert rc == 1 and "nothing answers" in capsys.readouterr().out


def test_port_check_is_loopback_only(monkeypatch):
    seen = []

    def fake(addr, timeout):
        seen.append(addr)
        raise OSError

    monkeypatch.setattr("socket.create_connection", fake)
    assert plugin.listening(4990) is False and seen == [("127.0.0.1", 4990)]
