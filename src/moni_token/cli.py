"""Command line entry point."""
import argparse
import json
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from . import config
from .alerts import check_and_notify, live_warning, render, write_live
from .analysis import analyze
from .blocks import compute_blocks, status
from .calibrate import add_manual, add_usage_reading, estimate, ingest_statusline
from .chunks import analyze_chunks
from .collector import collect
from .db import connect
from .events import list_events, record, record_spike
from .accuracy import record_live
from .forecast import backtest, snapshot_checklists
from .i18n import available, resolve_lang, t
from .report import report_events, write_report
from .summary import digest
from .settings import load_spike_params
from .spikes import cache_write_spikes, detect, merge_runs, rate_spikes, suggest_floor


def collect_all(con, projects):
    s = collect(con, projects)
    ingest_statusline(con, config.data_dir() / "statusline.jsonl")
    return s


def daily_totals(con, since: str | None = None) -> list[dict]:
    """Token totals per local calendar date (same grouping as `ccusage daily`)."""
    out: dict[str, dict] = {}
    for ts_ms, inp, outp, cr, c5, c1 in con.execute(
            "SELECT ts_ms, input, output, cache_read, cache_5m, cache_1h FROM calls"):
        day = datetime.fromtimestamp(ts_ms / 1000).strftime("%Y-%m-%d")
        if since and day < since:
            continue
        d = out.setdefault(day, dict(date=day, input=0, output=0, cache_read=0, cache_write=0, calls=0))
        d["input"] += inp; d["output"] += outp; d["cache_read"] += cr; d["cache_write"] += c5 + c1; d["calls"] += 1
    return [out[k] for k in sorted(out)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="moni-token")
    ap.add_argument("--db", type=Path, default=None)
    ap.add_argument("--projects", type=Path, default=None, help="Claude Code projects dir (read-only)")
    ap.add_argument("--lang", help=f"output language ({', '.join(available())}); default: lang in config.toml, "
                                   "then the OS locale, then en")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("collect", help="incrementally read new log lines into the database")
    p = sub.add_parser("daily", help="token totals per local date")
    p.add_argument("--since", help="YYYY-MM-DD")
    p.add_argument("--json", action="store_true")
    sub.add_parser("status", help="current 5-hour window, speed and projection")
    p = sub.add_parser("blocks", help="5-hour windows")
    p.add_argument("--since", help="YYYY-MM-DD (local)")
    p = sub.add_parser("spikes", help="detected spikes (thresholds from ~/.moni_token/config.toml)")
    p.add_argument("--since", help="YYYY-MM-DD (local)")
    p.add_argument("--until", help="YYYY-MM-DD (local, exclusive)")
    p.add_argument("--all", action="store_true", help="show every hit, without re-alert suppression")
    sub.add_parser("check", help="collect, notify about new spikes, refresh the HTML report (for the scheduled task)")
    p = sub.add_parser("report", help="write the static HTML report (~/.moni_token/report.html)")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--out", type=Path)
    p = sub.add_parser("analyze", help="explain a window you choose, e.g. --from '2026-10-06 12:31' --to '2026-10-06 12:56'")
    p.add_argument("--from", dest="frm", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--save", action="store_true", help="store as a manual event")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("events", help="recorded incidents")
    p.add_argument("--since", help="YYYY-MM-DD (local)")
    p = sub.add_parser("chunks", help="raw chunks shipped to the API per agent, and their share of tokens")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--min-tokens", type=int, default=5000, help="a tool result this big counts as a raw chunk")
    p = sub.add_parser("savings", help="what could have been saved, by cause (default: last 7 days)")
    p.add_argument("--since", help="YYYY-MM-DD (local)")
    p = sub.add_parser("backfill-events", help="detect and record past spikes (no notifications)")
    p.add_argument("--since", help="YYYY-MM-DD (local)")
    sub.add_parser("suggest-floor", help="data-driven candidate for spike.floor_usd (p75 of active 15-min windows, 7 days)")
    p = sub.add_parser("calibrate", help="add an observed limit usage (e.g. --from '2026-10-06 15:06' --to '2026-10-06 15:56' --pct 5) or show the estimate")
    p.add_argument("--from", dest="frm")
    p.add_argument("--to")
    p.add_argument("--pct", type=float)
    p = sub.add_parser("observe", help="enter what /usage shows, e.g. --session 49 --session-reset '2026-10-07 02:30' "
                                       "--week 7 --week-reset '2026-10-13 18:00'")
    p.add_argument("--session", type=float)
    p.add_argument("--session-reset")
    p.add_argument("--week", type=float)
    p.add_argument("--week-reset")
    p = sub.add_parser("statusline", help="status line command for Claude Code (records numbers only)")
    p.add_argument("--wrap", help="previous status line command to run and display")
    p = sub.add_parser("install-task", help="register `check` with Windows Task Scheduler (runs on battery by default)")
    p.add_argument("--interval", type=int, default=2, help="minutes")
    p.add_argument("--no-battery", action="store_true", help="don't run while on battery")
    p.add_argument("--map", action="store_true", help="also start the agent map server at logon")
    p.add_argument("--map-port", type=int, default=4990)
    sub.add_parser("uninstall-task", help="remove the scheduled tasks (check and map)")
    sub.add_parser("forecast", help="progress forecast quality: backtest P50/P85 coverage on past subagent runs")
    p = sub.add_parser("map", help="live agent map on http://127.0.0.1:<port>/ (source tree, UI pages, features)")
    p.add_argument("--port", type=int, default=4990)
    p.add_argument("--interval", type=float, default=5.0, help="seconds between log collections")
    p = sub.add_parser("cloud", help="AWS cost in the status line (opt-in, free APIs only; ADR-0008): "
                                     "`check` makes at most 3 free calls, `status` makes none")
    p.add_argument("action", choices=["check", "status"])
    p = sub.add_parser("gh-traffic", help="GitHub repo traffic into Mnemento, once a day (opt-in, read-only gh calls; "
                                          "ADR-0010): `check` writes nothing, `collect` writes one run, `status` calls "
                                          "nothing")
    p.add_argument("action", choices=["check", "collect", "status", "install-task", "uninstall-task", "enable",
                                      "disable", "own-clones"],
                   help="enable runs check first; disable keeps the data stored in Mnemento; own-clones counts this "
                        "PC's own clones of your repos from the Claude Code logs (issue #20)")
    p.add_argument("--dry-run", action="store_true", help="collect: fetch and print the rows, write nothing")
    p.add_argument("--at", default="09:00", help="install-task: daily start time HH:MM (local)")
    p.add_argument("--no-battery", action="store_true", help="install-task: don't run while on battery")
    p = sub.add_parser("lg", help="LangGraph board (issue #26, ADR-0014): register graphs your projects run, list "
                                  "what waits for a session. moni_token never runs a graph or its resume command")
    lsub = p.add_subparsers(dest="lg_cmd", required=True)
    x = lsub.add_parser("register", help="validate a graph spec (JSON) and store it")
    x.add_argument("file", type=Path)
    x.add_argument("--project", help="owning project folder (default: the spec's owner.project, else this folder)")
    x.add_argument("--session", help="Claude Code session id that designed the graph (optional)")
    x.add_argument("--force", action="store_true", help="replace a graph_id registered by another project")
    x = lsub.add_parser("list", help="registered graphs")
    x.add_argument("--json", action="store_true")
    x = lsub.add_parser("show", help="one registered spec")
    x.add_argument("graph_id")
    x = lsub.add_parser("unregister", help="remove a registered spec (the owner's checkpoints are untouched)")
    x.add_argument("graph_id")
    x = lsub.add_parser("pending", help="nodes waiting for a session, across all graphs")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--one-line", action="store_true", help="for SessionStart hooks: '⏸ N waiting' in the output language, nothing when 0")
    g.add_argument("--json", action="store_true", help="graph, thread, node, reason, at, resume_command")
    x.add_argument("--project", help="only graphs owned by this project folder")
    x.add_argument("--session", help="only graphs registered with this session id")
    p = sub.add_parser("prompts", help="your own prompt log (opt-in, issue #23, ADR-0015): the prompts you typed and "
                                       "Claude Code's session titles, compaction summaries and PR links, stored "
                                       "locally in ~/.moni_token/promptlog.db with secrets masked")
    p.add_argument("action", choices=["status", "collect", "list", "delete", "sync-mnemento", "enable", "disable"],
                   help="collect reads new log lines (the scheduled `check` does it too); delete needs --yes; "
                        "sync-mnemento copies stored entries into Mnemento now (only if its type is registered)")
    p.add_argument("--project", help="list: only this project folder")
    p.add_argument("--since", help="list: YYYY-MM-DD (local)")
    p.add_argument("--until", help="list: YYYY-MM-DD (local, exclusive)")
    p.add_argument("--search", help="list: full-text search (all words must match)")
    p.add_argument("--limit", type=int, default=20, help="list: rows (default 20)")
    p.add_argument("--uuid", action="append", default=[], help="delete: an entry id (repeatable)")
    p.add_argument("--session", help="delete: every entry of this session")
    p.add_argument("--yes", action="store_true", help="delete: really delete (else only count)")
    p = sub.add_parser("open", help="open a local page (map, usage, accuracy); starts the map server if needed")
    p.add_argument("page", choices=["map", "usage", "accuracy", "github", "lg", "prompts", "launch"])
    p.add_argument("--port", type=int, default=4990)
    p.add_argument("--no-browser", action="store_true", help="print the URL only")
    p = sub.add_parser("setup", help="plugin setup (ADR-0009): status line in ~/.claude/settings.json, or the "
                                     "scheduled tasks, run from a stable copy in ~/.moni_token/venv; vscode-ext copies "
                                     "the launcher's VS Code extension into ~/.vscode/extensions (ADR-0017, local "
                                     "files only)")
    p.add_argument("what", choices=["statusline", "task", "env", "vscode-ext"])
    p.add_argument("--extensions-dir", type=Path, help="vscode-ext: VS Code extensions folder (default "
                                                       "~/.vscode/extensions)")
    p.add_argument("--source", type=Path, help="folder to install from (default: the folder this code runs from)")
    p.add_argument("--dry-run", action="store_true", help="statusline: show the change, write nothing")
    p.add_argument("--replace", action="store_true", help="statusline: replace another command instead of wrapping it")
    p.add_argument("--remove", action="store_true", help="statusline: undo (unwrap); task: remove both tasks; "
                                                         "vscode-ext: remove the extension and its extensions.json entry")
    p.add_argument("--settings", type=Path, help="statusline: settings.json to edit (default ~/.claude/settings.json)")
    p.add_argument("--interval", type=int, default=2, help="task: minutes")
    p.add_argument("--no-battery", action="store_true")
    p.add_argument("--map", action="store_true", help="task: also start the agent map server at logon")
    p.add_argument("--map-port", type=int, default=4990)
    a = ap.parse_args(argv)

    if a.cmd == "open":
        from .plugin import main_open
        return main_open(a.page, a.port, not a.no_browser)
    if a.cmd == "setup" and a.what == "vscode-ext":
        from .vscodeext import main_setup
        return main_setup(a.remove, a.extensions_dir)
    if a.cmd == "setup":
        from . import plugin
        if a.what == "statusline":
            return plugin.main_statusline(a.dry_run, a.replace, a.remove, a.settings, a.source)
        if a.what == "task":
            return plugin.main_task(a.interval, not a.no_battery, a.map_port if a.map else None, a.remove, a.source)
        ok, msg = plugin.ensure_env(a.source)
        print(msg)
        return 0 if ok else 1

    if a.cmd == "lg":
        return lg_main(a, resolve_lang(a.lang))
    if a.cmd == "cloud":
        return cloud_main(a.action, resolve_lang(a.lang))
    if a.cmd == "gh-traffic":
        return gh_traffic_main(a)
    if a.cmd == "prompts":
        return prompts_main(a)
    if a.cmd == "map":
        from .mapserver import serve
        serve(a.db or config.db_path(), a.projects or config.claude_projects_dir(), a.port, a.interval,
              resolve_lang(a.lang) if a.lang else None)   # no --lang: each request resolves (and ?lang= wins)
        return 0

    if a.cmd in ("install-task", "uninstall-task"):
        from .task import main_install, main_uninstall
        if a.cmd == "install-task":
            return main_install(a.interval, not a.no_battery, a.map_port if a.map else None)
        return main_uninstall()
    if a.cmd == "statusline":   # hot path: no database
        from .statusline import main as sl_main
        return sl_main((["--wrap", a.wrap] if a.wrap else []) + (["--lang", a.lang] if a.lang else []))
    lang = resolve_lang(a.lang)   # issue #12: --lang > config.toml > OS locale > en
    con = connect(a.db or config.db_path())
    if a.cmd == "collect":
        t0 = time.perf_counter()
        s = collect_all(con, a.projects or config.claude_projects_dir())
        print(f"files {s.files_seen} (read {s.files_read}), lines {s.lines}, call lines {s.call_lines}, "
              f"{s.bytes_read / 1e6:.1f} MB in {time.perf_counter() - t0:.1f}s")
    elif a.cmd == "daily":
        rows = daily_totals(con, a.since)
        if a.json:
            print(json.dumps(rows))
        else:
            for r in rows:
                print(f"{r['date']}  calls {r['calls']:>6}  in {r['input']:>10}  out {r['output']:>10}  "
                      f"cache_w {r['cache_write']:>12}  cache_r {r['cache_read']:>14}")
    elif a.cmd == "status":
        s = status(con, now_ms())
        print(f"speed (15 min): ${s['rate_usd_per_min'] * 60:.2f}/h")
        b = s["block"]
        if b:
            print(f"5h window {fmt(b['start_ms'])} ~ {fmt(b['end_ms'])} ({b['source']}): ${b['usd']:.2f} so far, "
                  f"{b['calls']} calls, projected ${b['projected_usd']:.2f} at window end")
        else:
            print("no active 5h window")
        e = estimate(con)
        if e and e["usd_per_pct"]:
            print(f"calibration: 1% of 5h limit ~ ${e['usd_per_pct']:.2f} (IQR ${e['q1']:.2f}~${e['q3']:.2f}, n={e['n']})")
        else:
            print(f"calibration: {e['n'] if e else 0} samples (need 3)")
    elif a.cmd == "blocks":
        for b in compute_blocks(con, day_ms(a.since) if a.since else 0):
            print(f"{fmt(b.start_ms)} ~ {fmt(b.end_ms)}  {b.source:9}  ${b.usd:>8.2f}  calls {b.calls}")
    elif a.cmd == "spikes":
        p = load_spike_params()
        start = day_ms(a.since) if a.since else 0
        end = day_ms(a.until) if a.until else now_ms()
        if a.all:
            hits = merge_runs(rate_spikes(con, start, end, p)) + cache_write_spikes(con, start, end, p)
        else:
            hits = detect(con, start, end, p)
        for s in sorted(hits, key=lambda x: x.start_ms):
            ratio = f"x{s.ratio:.1f}" if s.ratio else "x-"
            print(f"{fmt(s.start_ms)} ~ {fmt(s.end_ms)}  {s.kind:11} ${s.usd:>7.2f}  base ${s.baseline_usd:.2f} "
                  f"{ratio:>6}  {s.scope[:8]}  {json.dumps(s.evidence)}")
    elif a.cmd == "check":
        t0, c0 = time.perf_counter(), time.process_time()
        collect_all(con, a.projects or config.claude_projects_dir())
        try:   # issue #23: the prompt log (returns at once, opening nothing, while [prompt_log] is off)
            from . import promptlog
            promptlog.run(a.projects or config.claude_projects_dir(), con, now_ms())
        except Exception:
            pass
        p = load_spike_params()
        if not con.execute("SELECT 1 FROM events LIMIT 1").fetchone():
            # a schema change rebuilt the DB: recreate past events silently before looking for new ones
            for s in detect(con, first_call_ms(con), now_ms() - 2 * 3_600_000, p):
                record_spike(con, s, now_ms(), lang=lang)
        for s in check_and_notify(con, now_ms(), p, lang=lang):
            print(" / ".join(render(s, lang=lang)))
        write_live(config.live_path(), live_warning(con, now_ms(), p, lang))   # read by the status line
        roots = [r for (r,) in con.execute("SELECT DISTINCT cwd FROM calls WHERE agent_id IS NULL AND cwd IS NOT NULL "
                                           "AND ts_ms >= ?", (now_ms() - 7 * 86_400_000,))]
        snapshot_checklists(con, roots, now_ms())   # ADR-0005: checklist history for the progress forecast
        record_live(con, now_ms())                  # issue #9: live forecasts, scored later on /accuracy
        write_report(con, config.data_dir() / "report.html", lang=lang)
        with open(config.data_dir() / "runs.jsonl", "a", encoding="utf-8") as f:   # M5: resident cost
            f.write(json.dumps(dict(ts_ms=now_ms(), wall_ms=round((time.perf_counter() - t0) * 1000),
                                    cpu_ms=round((time.process_time() - c0) * 1000))) + "\n")
    elif a.cmd == "observe":
        collect_all(con, a.projects or config.claude_projects_dir())
        for kind, pct, reset, label in (("five_hour", a.session, a.session_reset, "current session"),
                                        ("seven_day", a.week, a.week_reset, "current week")):
            if pct is None or not reset:
                continue
            s = add_usage_reading(con, kind, pct, local_ms(reset), now_ms())
            per = f" -> ${s['usd'] / pct:.2f} per 1%" if pct else ""
            print(f"{label}: {pct}% since {fmt(s['start_ms'])} = ${s['usd']:.2f} in local logs{per}")
        for kind in ("five_hour", "seven_day"):
            e = estimate(con, kind, min_samples=1)
            print(f"{kind}: samples {e['n']}, median ${e['usd_per_pct'] or 0:.2f} per 1%")
        rebuild_events_since = now_ms() - 7 * 86_400_000
        con.execute("DELETE FROM events WHERE start_ms >= ?", (rebuild_events_since,))
        for s in detect(con, rebuild_events_since, now_ms(), load_spike_params()):
            record_spike(con, s, now_ms(), lang=lang)
        write_report(con, config.data_dir() / "report.html", lang=lang)
    elif a.cmd == "calibrate":
        if a.frm and a.to and a.pct:
            s = add_manual(con, local_ms(a.frm), local_ms(a.to), a.pct, now_ms())
            print(f"saved: {a.frm} ~ {a.to}  {a.pct}%  = ${s['usd']:.2f} in local logs -> ${s['usd'] / a.pct:.2f} per 1%")
        e = estimate(con)
        for s in e["samples"]:
            print(f"  {fmt(s['start_ms'])}~{fmt(s['end_ms'])} {s['source']:10} {s['pct']:.1f}%  ${s['usd']:.2f}")
        print(f"estimate: ${e['usd_per_pct']:.2f} per 1% (n={e['n']})" if e["usd_per_pct"]
              else f"estimate: need {3 - e['n']} more sample(s)")
    elif a.cmd == "report":
        print(write_report(con, a.out or config.data_dir() / "report.html", days=a.days, lang=lang))
    elif a.cmd == "analyze":
        an = analyze(con, local_ms(a.frm), local_ms(a.to), lang=lang)
        if a.save:
            record(con, "manual", an, now_ms())
        if a.json:
            print(json.dumps(dict(start_ms=an.start_ms, end_ms=an.end_ms, usd=an.usd, calls=an.calls,
                                  sessions=an.sessions, causes=[asdict(c) for c in an.causes], note=an.note),
                             ensure_ascii=False))
        else:
            print_analysis(an, lang)
    elif a.cmd == "events":
        evs = report_events(con, day_ms(a.since) if a.since else 0, lang=lang)
        for e in evs:
            rise = f" +{e['rise']}%p" if e.get("rise") else ""
            print(f"#{e['id']} {fmt(e['start'])}~{fmt(e['end'])} [{e['kind']}{rise}] {e['headline']}")
            print("    " + t("cli.events.save", lang, summary=e["summary"]))
    elif a.cmd == "chunks":
        r = analyze_chunks(con, now_ms() - a.days * 86_400_000, now_ms(), a.min_tokens, lang)
        o = r["overall"]
        print(t("cli.chunks.head", lang, days=a.days, min=a.min_tokens, n=o["chunks"], tok=o["token_share"],
                cost=o["cost_share"]))
        col = lambda k: t(f"cli.chunks.col.{k}", lang)
        print(f"{col('agent'):<18}{col('calls'):>7}{col('chunks'):>7}{col('per100'):>9}{col('median'):>9}{col('tok'):>8}"
              f"{col('cost'):>8}  {col('source')}")
        for g in r["agents"]:
            if not g["chunks"]:
                continue
            top = ", ".join(t("cli.chunks.cat", lang, cat=c["category"], n=c["chunks"]) for c in g["categories"][:3])
            print(f"{g['project'][:17]:<18}{g['calls']:>7}{g['chunks']:>7}{g['per_100_calls']:>9}{g['median_chunk']:>9,}"
                  f"{g['token_share']:>8.1%}{g['cost_share']:>8.1%}  {top}")
    elif a.cmd == "savings":
        evs = [e for e in report_events(con, day_ms(a.since) if a.since else now_ms() - 7 * 86_400_000, lang=lang)
               if e["kind"] == "pct"]
        d = digest(evs, estimate(con, "five_hour")["usd_per_pct"], estimate(con, "seven_day")["usd_per_pct"], lang)
        print(d["headline"])
        for line in d["lines"]:
            print("  - " + line)
    elif a.cmd == "backfill-events":
        p = load_spike_params()
        n = 0
        for s in detect(con, day_ms(a.since) if a.since else first_call_ms(con), now_ms(), p):
            record_spike(con, s, now_ms(), lang=lang)
            n += 1
        print(f"recorded {n} events")
    elif a.cmd == "forecast":
        collect_all(con, a.projects or config.claude_projects_dir())
        b = backtest(con)
        if not b["cases"]:
            print("not enough finished subagent runs to backtest")
        else:
            print(f"backtest at 1, 2, 4, … calls: {b['inside_p85']}/{b['cases']} forecasts within the P85 "
                  f"call count ({b['coverage']:.1%}; target ~85%), {b['coverage_p50']:.1%} within P50 (target ~50%)")
            for typ, v in sorted(b["by_type"].items(), key=lambda kv: -kv[1]["cases"]):
                print(f"  {typ:<28} {v['cases']:>5} cases  P85 {v['coverage']:.1%}  P50 {v['coverage_p50']:.1%}")
    elif a.cmd == "suggest-floor":
        v = suggest_floor(con, now_ms())
        print("no data" if v is None else f"p75 of active 15-min windows (7 days): ${v:.2f}")
    return 0


def _out(text: str) -> None:
    """UTF-8 to stdout whatever the console code page (hooks read UTF-8; cp949 has no '⏸')."""
    import sys
    sys.stdout.flush()
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    sys.stdout.flush()


def lg_main(a, lang: str) -> int:
    """issue #26 (ADR-0014). Reads specs and the board channel only; runs nothing."""
    from . import lgread, lgspec
    if a.lg_cmd == "register":
        try:
            raw = json.loads(a.file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as e:
            _out(t("cli.lg.read_fail", lang, file=str(a.file), err=type(e).__name__))
            return 2
        spec, err, action = lgspec.register(raw, project=a.project, session=a.session, force=a.force)
        if spec is None:
            _out(t("cli.lg.invalid", lang, n=len(err)))
            for e in err:
                _out("  - " + e)
            return 2
        _out(t("cli.lg." + action, lang, graph=spec["graph_id"], n=len(spec["nodes"]), path=str(
            lgspec.spec_path(spec["graph_id"]))))
        _out("  " + t("cli.lg.owner", lang, project=spec["owner"]["project"],
                      session=spec["owner"].get("session") or "-"))
        if not Path(spec["checkpoint_db"]).is_file():
            _out("  " + t("cli.lg.no_db_yet", lang, path=spec["checkpoint_db"]))
        return 0
    if a.lg_cmd in ("show", "unregister"):
        if not lgspec.graph_id_ok(a.graph_id):
            _out(t("cli.lg.unknown", lang, graph=a.graph_id))
            return 2
        if a.lg_cmd == "unregister":
            ok = lgspec.unregister(a.graph_id)
            _out(t("cli.lg.removed" if ok else "cli.lg.unknown", lang, graph=a.graph_id))
            return 0 if ok else 1
        s = lgspec.load(a.graph_id)
        if s is None:
            _out(t("cli.lg.unknown", lang, graph=a.graph_id))
            return 1
        _out(json.dumps(s, ensure_ascii=False, indent=2))
        return 0
    specs, bad = lgspec.load_all()
    if a.lg_cmd == "list":
        if a.json:
            _out(json.dumps([dict(graph_id=s["graph_id"], title=s["title"], owner=s["owner"], nodes=len(s["nodes"]),
                                  depends_on=len(s["depends_on"]), registered_at=s.get("registered_at"))
                             for s in specs], ensure_ascii=False))
            return 0
        if not specs:
            _out(t("cli.lg.none", lang))
        for s in specs:
            _out(f"{s['graph_id']:<24} {s['title']}  ({len(s['nodes'])} nodes, "
                 f"{len(s['depends_on'])} cross deps)  {s['owner'].get('project', '')}"
                 + (f"  session {s['owner']['session'][:8]}" if s["owner"].get("session") else ""))
        for f in bad:
            _out(t("cli.lg.bad_file", lang, file=f))
        return 0
    specs = lgread.select(specs, a.project or "", a.session or "")
    items = lgread.pending(specs, {s["graph_id"]: lgread.read_boards(s) for s in specs})
    if a.json:
        _out(json.dumps([{k: x[k] for k in ("graph", "thread", "node", "label", "reason", "at", "resume_command")}
                         for x in items], ensure_ascii=False))
        return 0
    from .lgpage import one_line
    if a.one_line:
        line = one_line(len(items), lang)
        if line:
            _out(line)
        return 0
    if not items:
        _out(t("cli.lg.p_none", lang))
    for x in items:
        _out(f"⏸ {x['graph']}  {x['thread']}  {x['label']} ({x['node']})" + (f": {x['reason']}" if x["reason"] else ""))
        if x["resume_command"]:
            _out("    " + x["resume_command"])
    return 0


def cloud_main(action: str, lang: str) -> int:
    """issue #18. Prints amounts and codes only: never the account ID."""
    from . import cloud
    from .settings import load_cloud_params
    p = load_cloud_params()
    st = cloud.load_state(now_ms())
    used = sum(st["calls"].values())
    if action == "status":
        print(t("cli.cloud.status", lang, state=t("p.c.on" if p.enabled else "p.c.off", lang), used=used,
                cap=p.max_calls_month))
        m, b = st["metric"], st["budget"]
        if m:
            print(f"  EstimatedCharges {m['amount']:.2f} {m['currency']}  ({fmt(m['ts_ms'])})")
        if b:
            fc = f"{b['forecast']:.2f}" if b["forecast"] is not None else "-"
            print(f"  Budget actual {b['actual']:.2f} / forecast {fc} {b['unit']}  ({fmt(b['fetched_ms'])})")
        for k, e in st["err"].items():
            if e:
                print(f"  {k}: {e['code']} x{e['fails']}")
        return 0
    print(t("cli.cloud.head", lang))
    r = cloud.check(p, now_ms())
    for s in r["steps"]:
        mark = "OK  " if s["ok"] is True else "FAIL" if s["ok"] is False else "--  "
        v, d = s.get("value"), ""
        if s["id"] == "aws" and s.get("path"):
            d = s["path"]
        elif s["id"] == "metric" and v:
            d = f"{v['amount']:.2f} {v['currency']} ({fmt(v['ts_ms'])})"
        elif s["id"] == "budget" and v:
            d = f"actual {v['actual']:.2f}, forecast {v['forecast'] if v['forecast'] is not None else '-'} {v['unit']}"
        elif s["id"] == "calls" and v:
            d = t("p.c.d_calls", lang, metric=v["metric"], budget=v["budget"], total=v["total"], cap=v["cap"],
                  used=sum(v["used"].values()))
        print(f"{mark} {t('p.c.s_' + s['id'], lang)}" + (f": {d}" if d else ""))
        if s["code"]:
            key = f"p.c.hint.{s['code']}"
            print("     " + (t(key, lang, code=s["code"], cap=p.max_calls_month) if t(key, lang) != key
                             else t("p.c.hint.Error", lang, code=s["code"])))
    print(t("cli.cloud.result_ok" if r["ok"] else "cli.cloud.result_fail", lang))
    return 0 if r["ok"] else 1


def gh_traffic_main(a) -> int:
    """issue #19. Prints codes, never gh's or Mnemento's own error text."""
    from . import gh_traffic as g
    from .settings import load_gh_traffic_params
    p = load_gh_traffic_params()
    if a.action in ("install-task", "uninstall-task"):
        import re
        from .task import main_gh_task
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", a.at):
            print("--at must be HH:MM")
            return 2
        return main_gh_task(a.at, not a.no_battery, remove=a.action == "uninstall-task")
    if a.action == "status":
        print(f"gh-traffic: {'on' if p.enabled else 'off'}")
        print(g.status_line(g.load_state()))
        return 0
    if a.action == "disable":
        from .settings import set_gh_traffic_enabled
        set_gh_traffic_enabled(False)
        print("gh-traffic: off. The daily task now skips its run; data already stored in Mnemento is kept.")
        return 0
    if a.action == "own-clones":
        if not p.enabled:
            print("gh-traffic is off ([gh_traffic] enabled = false); nothing ran")
            return 0
        s = g.scan_own_clones(p, a.db, a.projects)
        print(f"own clones: {s['files']} log files ({s['read']} read), {s['new']} new of {s['hits']} matches")
        from .db import connect
        from .ownclones import load
        con = connect(a.db or config.db_path())
        try:
            rows = load(con)
        finally:
            con.close()
        for (day, repo), kinds in sorted(rows.items()):
            print(f"  {day}  {repo:<40} " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))
        return 0
    if a.action in ("check", "enable"):
        r = g.check(p)
        g.save_check(p, r, now_ms())
        for s in r["steps"]:
            mark = "OK  " if s["ok"] else ("--  " if s["id"] == "enabled" else "FAIL")
            v = s.get("value")
            if s["id"] == "repos" and isinstance(v, list):
                v = f"{len(v)}: " + ", ".join(v)
            elif s["id"] == "types" and isinstance(v, dict):
                v = ", ".join(f"{k} {x}" for k, x in v.items())
            print(f"{mark} {s['id']}" + (f": {v}" if v else "") + (f"  [{s['code']}]" if s["code"] else ""))
        print(f"gh calls made: {r['calls']} (nothing written)")
        print("check passed" if r["ok"] else "check failed: fix the FAIL lines (see README, GitHub traffic)")
        if a.action == "enable":
            if not r["ok"]:
                print("gh-traffic stays off")
                return 1
            from .settings import set_gh_traffic_enabled
            set_gh_traffic_enabled(True)
            print("gh-traffic: on. Schedule the daily run with `moni-token gh-traffic install-task` if not done yet.")
        return 0 if r["ok"] else 1
    if p.enabled and not a.dry_run:   # issue #20: our own clones first (local, no network)
        try:
            g.scan_own_clones(p, a.db, a.projects)
        except Exception:
            pass
    r = g.collect(p, now_ms(), dry_run=a.dry_run)
    if a.dry_run and r.get("ok"):
        for typ, rows in r["rows"].items():
            print(f"== {typ}: {len(rows)} rows")
            for row in rows:
                print("  " + json.dumps(row, ensure_ascii=False))
        print(f"== commits (day counts only): {len(r.get('commits') or {})} repos")
        for repo, c in sorted((r.get("commits") or {}).items()):
            print(f"  {repo}: {c['commits']} commits on {c['days']} days, {c['sessions']} Claude session trailer(s)")
        for repo, code in (r.get("repo_errors") or {}).items():
            print(f"  skipped {repo}: {code}")
        print(f"dry run: {r['repos']} repos, {r['calls']} gh calls, nothing written")
        return 0
    if r.get("code") == "Disabled":
        print("gh-traffic is off ([gh_traffic] enabled = false); nothing ran")
        return 0
    if not r.get("ok"):
        print(f"gh-traffic skipped: {r.get('code')}" + (f" {r['detail']}" if r.get("detail") else "")
              + f" ({r.get('calls', 0)} gh calls)")
        return 1
    for x in r.get("result") or []:
        print(f"  {x['type']}: inserted {x['inserted']}, updated {x['updated']}, unchanged {x['unchanged']}"
              + (f"  (batch {x['batch_id']})" if x.get("batch_id") else ""))
    print(g.status_line(g.load_state()))
    return 0


def prompts_main(a) -> int:
    """issue #23 (ADR-0015). Status and collect print counts only; `list` prints the start of each stored prompt."""
    from . import promptlog as pl
    from .settings import load_prompt_log_params, set_prompt_log_enabled
    p = load_prompt_log_params()
    if a.action == "enable":
        set_prompt_log_enabled(True)
        print("prompt log: on. The scheduled `check` (and the /prompts page) now store your prompts in "
              f"{config.promptlog_db_path()}; the first run reads every log still on disk.")
        return 0
    if a.action == "disable":
        set_prompt_log_enabled(False)
        print("prompt log: off. Nothing new is read; entries already stored are kept (delete them with "
              "`moni-token prompts delete`).")
        return 0
    if not p.enabled:
        print("prompt log is off ([prompt_log] enabled = false); nothing ran. Turn it on with "
              "`moni-token prompts enable`.")
        return 0
    projects = a.projects or config.claude_projects_dir()
    con = pl.connect()
    try:
        if a.action == "collect":
            ucon = connect(a.db or config.db_path())
            try:
                collect_all(ucon, projects)
                t0 = time.perf_counter()
                s = pl.collect(con, projects, now_ms())
                n = pl.refresh_stats(con, ucon, now_ms())
            finally:
                ucon.close()
            new = ", ".join(f"{k} {v}" for k, v in sorted(s.new.items())) or "nothing new"
            red = ", ".join(f"{k} {v}" for k, v in sorted(s.redactions.items())) or "none"
            print(f"files {s.files_seen} (read {s.files_read}), lines {s.lines}: {new}; duplicates {s.duplicates}, "
                  f"skipped (deleted) {s.skipped_deleted}; secrets masked: {red}; numbers refreshed {n} "
                  f"({time.perf_counter() - t0:.1f}s)")
            return 0
        if a.action == "sync-mnemento":
            r = pl.sync_mnemento(con, p, now_ms())
            print(pl.mnemento_status_line(con))
            return 0 if r.get("ok") else 1
        if a.action == "status":
            c = pl.counts(con)
            print(f"prompt log: on, {config.promptlog_db_path()}")
            print(f"  {c['total']} entries in {c['sessions']} sessions: "
                  + ", ".join(f"{k} {c['kinds'].get(k, 0)}" for k in pl.KINDS))
            print("  secrets masked: " + (", ".join(f"{k} {v}" for k, v in sorted(c["redactions"].items())) or "none"))
            print(f"  deleted by you: {c['deleted']}, copied to Mnemento: {c['synced']}")
            print("  " + pl.mnemento_status_line(con))
            return 0
        if a.action == "delete":
            keys = list(a.uuid)
            if not keys and not a.session:
                print("give --uuid ID (repeatable) or --session ID")
                return 2
            if a.session:
                keys += [u for (u,) in con.execute("SELECT uuid FROM entries WHERE session_id = ?", (a.session,))]
            have = [u for u in dict.fromkeys(keys) if con.execute("SELECT 1 FROM entries WHERE uuid = ?", (u,)).fetchone()]
            if not a.yes:
                print(f"{len(have)} entries would be deleted; add --yes to delete them")
                return 0
            n = pl.delete(con, uuids=have, now_ms=now_ms())
            synced = con.execute(f"SELECT COUNT(*) FROM mnemento_sync WHERE uuid IN ({','.join('?' * len(have))})",
                                 have).fetchone()[0] if have else 0
            print(f"deleted {n} entries" + (f" ({synced} were copied to Mnemento earlier; that copy is kept - revert "
                                            "its batch in Mnemento to remove it)" if synced else ""))
            return 0
        # list
        cond, args = pl.where(con, a.project, day_ms(a.since) if a.since else None,
                              day_ms(a.until) if a.until else None, a.search)
        for r in reversed(pl.rows(con, cond, args, max(1, min(a.limit, 1000)))):
            line = next((x for x in r["text"].splitlines() if x.strip()), "")[:80]
            nums = f"{r['tokens'] or 0:>10,} tok {r['tools'] or 0:>3} tools" if r["kind"] == "prompt" else " " * 25
            _out(f"{fmt(r['ts_ms'])}  {r['uuid'][:8]}  {(r['project'] or r['project_dir'])[:16]:<16} {nums}  "
                 + ("[compact] " if r["kind"] == "compact_summary" else "") + line)
        print(f"({pl.total(con, cond, args)} matching)")
        return 0
    finally:
        con.close()


def print_analysis(an, lang: str = "ko") -> None:
    print(f"{fmt(an.start_ms)} ~ {fmt(an.end_ms)}  ${an.usd:.2f}, {an.calls} calls — {an.headline()}")
    for s in an.sessions[:5]:
        print(f"  session {s['session_id'][:8]} {s['project']:<16} {s['calls']:>4} calls  ${s['usd']:.2f} ({s['share']:.0%})")
    for c in an.causes:
        print(f"  [{c.label}] ${c.usd:.2f} {c.scope[:8]}")
        print("     " + t("cli.analysis.fact", lang, text=c.fact_text))
        print("     " + t("cli.analysis.interp", lang, text=c.interpretation))
        print("     " + t("cli.analysis.advice", lang, text=c.advice))
    print(f"  * {an.note}")


def first_call_ms(con) -> int:
    """Start of the data: scanning from epoch 0 walks 56 years of empty 5-minute steps."""
    (t,) = con.execute("SELECT MIN(ts_ms) FROM calls").fetchone()
    return t or now_ms()


def local_ms(s: str) -> int:
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp() * 1000)


def now_ms() -> int:
    return int(time.time() * 1000)


def day_ms(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").timestamp() * 1000)


def fmt(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


if __name__ == "__main__":
    raise SystemExit(main())
