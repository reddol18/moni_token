"""Tokens per merged issue for one project, before/after a Code Mode start date (issue #24).

Reads only numbers from ~/.moni_token/usage.db (calls: tokens, model, cwd, time) and a PR list saved with
    gh pr list --repo OWNER/REPO --state merged --limit 300 \
        --json number,headRefName,createdAt,mergedAt,additions,deletions > prs.json
No transcript content, no LLM, no network.

Two views:
- weekly: all of the project's calls in an ISO week / PRs merged that week (no attribution needed)
- per issue: calls whose cwd is in a worktree named w<week>-<issue>[suffix] under --wt-root
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from moni_token.units import call_usd  # noqa: E402

WT_RE = re.compile(r"^w\d+-(\d+)")
BRANCH_RE = re.compile(r"^[a-z]+/(\d+)-")


def local(ms: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(ms / 1000)


def week_of(d: dt.datetime) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def quart(xs: list[float]) -> tuple[float, float, float]:
    xs = sorted(xs)
    if len(xs) < 2:
        v = xs[0] if xs else 0.0
        return v, v, v
    q = statistics.quantiles(xs, n=4, method="inclusive")
    return q[0], statistics.median(xs), q[2]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prs", required=True)
    ap.add_argument("--project-dir", default="E--claude-dev-base-records-poc")
    ap.add_argument("--wt-root", default=r"E:\claude-dev\base\records_poc\wt")
    ap.add_argument("--code-mode-from", help="YYYY-MM-DD: calls/PRs from this local date count as Code Mode")
    ap.add_argument("--exclude-session", action="append", default=[])
    ap.add_argument("--db", default=os.path.expanduser("~/.moni_token/usage.db"))
    a = ap.parse_args()

    cm_from = dt.datetime.fromisoformat(a.code_mode_from) if a.code_mode_from else None
    period = (lambda d: "on" if cm_from and d >= cm_from else "off")

    prs = json.loads(Path(a.prs).read_text(encoding="utf-8-sig"))
    pr_by_issue: dict[int, dict] = {}
    merged_per_week: dict[str, int] = defaultdict(int)
    for p in prs:
        m = dt.datetime.fromisoformat(p["mergedAt"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
        p["_merged"] = m
        merged_per_week[week_of(m)] += 1
        b = BRANCH_RE.match(p["headRefName"])
        if b:
            pr_by_issue.setdefault(int(b.group(1)), p)

    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    ex = a.exclude_session
    q = ("select ts_ms, model, input, output, cache_read, cache_5m, cache_1h, web_search_n, cwd, session_id "
         "from calls where project_dir = ?")
    wk = defaultdict(lambda: {"calls": 0, "tok": 0, "out": 0, "usd": 0.0})
    iss = defaultdict(lambda: {"calls": 0, "tok": 0, "out": 0, "usd": 0.0, "wts": set(), "first": None, "last": None})
    wt_root = a.wt_root.rstrip("\\/").lower() + "\\"
    total = {"calls": 0, "usd": 0.0, "attributed_usd": 0.0}
    first_ms = last_ms = None
    for ts, model, i, o, cr, c5, c1, ws, cwd, sid in con.execute(q, (a.project_dir,)):
        if sid in ex:
            continue
        usd = call_usd(model, i, o, cr, c5, c1, ws or 0)
        tok = i + o + cr + c5 + c1
        d = local(ts)
        first_ms = ts if first_ms is None else min(first_ms, ts)
        last_ms = ts if last_ms is None else max(last_ms, ts)
        w = wk[week_of(d)]
        w["calls"] += 1; w["tok"] += tok; w["out"] += o; w["usd"] += usd
        total["calls"] += 1; total["usd"] += usd
        c = (cwd or "").lower()
        if c.startswith(wt_root):
            name = c[len(wt_root):].split("\\")[0]
            m = WT_RE.match(name)
            if m:
                r = iss[int(m.group(1))]
                r["calls"] += 1; r["tok"] += tok; r["out"] += o; r["usd"] += usd; r["wts"].add(name)
                r["first"] = d if r["first"] is None else min(r["first"], d)
                r["last"] = d if r["last"] is None else max(r["last"], d)
                total["attributed_usd"] += usd

    print(f"# Code Mode baseline — {a.project_dir}\n")
    print(f"- calls: {total['calls']:,}, from {local(first_ms):%Y-%m-%d} to {local(last_ms):%Y-%m-%d}; "
          f"USD at list price: ${total['usd']:,.2f}")
    print(f"- merged PRs in list: {len(prs)}; with an issue number in the branch: {len(pr_by_issue)}")
    print(f"- share of USD attributed to an issue worktree: {total['attributed_usd'] / total['usd']:.1%}")
    print(f"- Code Mode from: {a.code_mode_from or '(not set: everything is baseline)'}; "
          f"excluded sessions: {len(ex)}\n")

    print("## Weekly (all project calls / PRs merged that week)\n")
    print("| week | calls | tokens (M) | output (k) | USD | merged PRs | USD per PR | M tokens per PR |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    weekly_ratio = defaultdict(list)
    for k in sorted(set(wk) | set(merged_per_week)):
        w = wk.get(k, {"calls": 0, "tok": 0, "out": 0, "usd": 0.0})
        n = merged_per_week.get(k, 0)
        per = f"{w['usd'] / n:,.2f}" if n else "—"
        tper = f"{w['tok'] / n / 1e6:,.1f}" if n else "—"
        print(f"| {k} | {w['calls']:,} | {w['tok'] / 1e6:,.1f} | {w['out'] / 1e3:,.0f} | {w['usd']:,.2f} | {n} | {per} | {tper} |")
        if n and w["calls"]:
            mon = dt.datetime.strptime(k + "-1", "%G-W%V-%u")
            weekly_ratio[period(mon)].append(w["usd"] / n)

    print("\n## Per issue (calls in that issue's worktree)\n")
    print("| issue | worktrees | calls | tokens (M) | USD | PR lines (+/-) | USD per 100 lines | merged | period |")
    print("|---:|---|---:|---:|---:|---:|---:|---|---|")
    per_issue = defaultdict(list)
    per_line = defaultdict(list)
    for n in sorted(iss):
        r = iss[n]
        p = pr_by_issue.get(n)
        lines = (p["additions"] + p["deletions"]) if p else 0
        upl = f"{r['usd'] / lines * 100:,.2f}" if lines else "—"
        merged = f"{p['_merged']:%m-%d}" if p else "not merged"
        per = period(r["first"])
        print(f"| {n} | {', '.join(sorted(r['wts']))} | {r['calls']:,} | {r['tok'] / 1e6:,.1f} | {r['usd']:,.2f} | "
              f"{lines:,} | {upl} | {merged} | {per} |")
        if p:
            per_issue[per].append(r["usd"])
            if lines:
                per_line[per].append(r["usd"] / lines * 100)

    print("\n## Summary (median, IQR)\n")
    print("| metric | period | n | Q1 | median | Q3 |")
    print("|---|---|---:|---:|---:|---:|")
    for label, data in [("USD per merged PR (weekly)", weekly_ratio), ("USD per merged issue (worktree)", per_issue),
                        ("USD per 100 PR lines (worktree)", per_line)]:
        for per in ("off", "on"):
            xs = data.get(per, [])
            if xs:
                q1, md, q3 = quart(xs)
                print(f"| {label} | {per} | {len(xs)} | {q1:,.2f} | {md:,.2f} | {q3:,.2f} |")


if __name__ == "__main__":
    main()
