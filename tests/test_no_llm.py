"""Principle 0: the tool never calls an LLM and never touches the network (PLAN §2)."""
import ast
import socket
from pathlib import Path

import pytest

from conftest import SECRET

SRC = Path(__file__).resolve().parents[1] / "src" / "moni_token"
FORBIDDEN_MODULES = {"anthropic", "openai", "httpx", "requests", "aiohttp", "urllib3", "socket", "ssl",
                     "http.client", "urllib.request", "subprocess", "claude_agent_sdk", "litellm"}


def _imports(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module


def test_no_llm_or_network_imports():
    bad = []
    for f in SRC.rglob("*.py"):
        for mod in _imports(ast.parse(f.read_text(encoding="utf-8"))):
            if mod == "subprocess" and f.name in ("notify.py", "statusline.py", "task.py", "uia.py", "cloud.py",
                                                  "plugin.py", "gh_traffic.py", "launcher.py"):
                continue  # OS notifier / the user's own previous status line / Task Scheduler / opt-in Windows UI
                # Automation reader (ADR-0007) / opt-in AWS CLI behind an allowlist (ADR-0008) / local `uv` install
                # and the detached map server (ADR-0009) / opt-in read-only `gh` calls behind an allowlist and
                # Mnemento's own interpreter for the series write (ADR-0010) / the VS Code CLI on a workspace file
                # the launcher wrote, argv list, no shell (ADR-0016); all pinned by tests
            if mod == "socket" and f.name == "plugin.py":
                continue  # is our map server up on 127.0.0.1? (ADR-0009, pinned in test_plugin.py)
            if any(mod == m or mod.startswith(m + ".") for m in FORBIDDEN_MODULES):
                bad.append(f"{f.name}: {mod}")
    assert not bad, bad


def test_notifier_runs_only_os_notifier():
    from moni_token import notify
    calls = []

    class R:
        returncode = 0

    def fake_run(cmd, **kw):
        calls.append((cmd, kw["env"]["MONI_NOTIFY_BODY"]))
        return R()

    assert notify.desktop_notify("t", "body", run=fake_run)
    cmd, body = calls[0]
    assert cmd[0] in ("powershell", "osascript", "sh") and "claude" not in " ".join(cmd).lower().replace(
        "windowspowershell", "")
    assert body == "body" and "body" not in " ".join(cmd)   # text passed via env, not the command line


def test_only_cloud_py_may_name_the_aws_cli():
    """ADR-0008: the AWS CLI is reached only through cloud.guard; no other module builds an aws command line."""
    for f in SRC.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        if f.name != "cloud.py":
            assert "get-metric-statistics" not in text and "describe-budget" not in text, f.name
        assert '"ce"' not in text or f.name == "cloud.py", f.name


def test_only_gh_traffic_py_may_name_the_gh_cli():
    """ADR-0010: `gh` is reached only through gh_traffic.guard; Mnemento only through its deterministic series API."""
    for f in SRC.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        if f.name != "gh_traffic.py":
            assert "/traffic/" not in text and '"repo", "list"' not in text, f.name
        for llm_path in ("ingest_preview", "ingest_apply", "Keeper", "keeper", "record_series", "ClaudeCLIAdapter"):
            assert llm_path not in text or f.name not in ("gh_traffic.py", "mnemento_writer.py", "ghpage.py",
                                                          "ownclones.py", "promptlog.py", "promptpage.py",
                                                          "redact.py"), \
                (f.name, llm_path)
    tree = ast.parse((SRC / "mnemento_writer.py").read_text(encoding="utf-8"))
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
        {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert {m for m in mods if m.startswith("mnemento")} == {"mnemento", "mnemento.series"}


def test_no_claude_cli_invocation_strings():
    for f in SRC.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert "claude -p" not in text and "api.anthropic.com" not in text, f.name


@pytest.fixture
def no_network(monkeypatch):
    def guard(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket, "socket", guard)
    monkeypatch.setattr(socket, "create_connection", guard)
    monkeypatch.setattr(socket, "getaddrinfo", guard)


def test_all_commands_work_offline(no_network, logs, tmp_path, capsys, monkeypatch):
    from moni_token import alerts
    from moni_token.cli import main
    monkeypatch.setattr(alerts, "desktop_notify", lambda t, b: True)
    monkeypatch.setenv("MONI_TOKEN_HOME", str(tmp_path))
    logs.write(logs.path(), logs.human("2026-10-06T03:31:00.000Z"),
               logs.assistant("m1", "2026-10-06T03:31:01.000Z", tools=["Read"], c1=300_000))
    db = tmp_path / "x.db"
    for cmd in (["collect"], ["daily", "--json"], ["status"], ["blocks"], ["spikes", "--all"], ["check"],
                ["suggest-floor"]):
        assert main(["--db", str(db), "--projects", str(logs.root), *cmd]) == 0, cmd
    out = capsys.readouterr().out
    assert SECRET not in out and "cache_write" in out


def test_check_recreates_past_events_after_a_rebuild(logs, tmp_path, monkeypatch):
    """2026-11-05: schema 7 rebuilt the DB and the usage page lost every past spike."""
    from moni_token import alerts
    from moni_token.cli import main
    from moni_token.db import connect
    sent = []
    monkeypatch.setattr(alerts, "desktop_notify", lambda t, b: sent.append(t) or True)
    monkeypatch.setenv("MONI_TOKEN_HOME", str(tmp_path))
    logs.write(logs.path(), logs.human("2026-10-06T03:31:00.000Z"),
               logs.assistant("m1", "2026-10-06T03:31:01.000Z", tools=["Read"], c1=600_000))   # an old spike
    db = tmp_path / "x.db"
    assert main(["--db", str(db), "--projects", str(logs.root), "check"]) == 0
    assert connect(db).execute("SELECT COUNT(*) FROM events").fetchone()[0] >= 1 and sent == []
