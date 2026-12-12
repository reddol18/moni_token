"""The GitHub traffic page (issue #19, ADR-0010), served by the map server at /github. Never in the status line.

It reads the series back from the Mnemento SQLite file in read-only mode (`?mode=ro`: not even a migration can be
written) with the standard library, so the page works without Mnemento's Python package. Templates only, no LLM.
While the feature is off the page is a short "off - how to enable" note and the top bar has no link to it.
"""
import json
import sqlite3
from datetime import date, timedelta
from html import escape
from pathlib import Path

from .gh_traffic import TYPES, load_state, resolve_db, resolve_mnemento_python, status_line
from .ghcommits import PUSH_WINDOW_DAYS, SPIKE_FACTOR, SPIKE_MIN, spikes
from .i18n import t
from .ownclones import estimate
from .settings import GhTrafficParams
from .ui import head, shell_html

DAYS = 30

CSS = r"""
main{max-width:1280px;margin:0 auto;padding:18px 16px 64px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 10px}.sub{color:var(--text-secondary);margin:0 0 16px}
.k{color:var(--text-secondary);font-size:12px}.card{background:var(--surface-1);border:1px solid var(--border);
border-radius:10px;padding:16px;margin-top:8px;min-width:0}.note{border-left:3px solid var(--warn)}
.repo h2{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}.stats{display:flex;gap:18px;flex-wrap:wrap;margin:4px 0 10px}
.stats b{font-size:18px}.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.lg{display:flex;gap:14px;color:var(--text-secondary);font-size:12px}.lg i{display:inline-block;width:10px;height:10px;
margin-right:4px;vertical-align:-1px}.filter{margin:14px 0 0}.filter .on{text-decoration:underline}.obs{margin:6px 0 10px}.empty{color:var(--muted)}.since{display:inline}.since input,.since button{font:inherit;font-size:12px}svg{display:block;max-width:100%}pre{white-space:pre-wrap}
"""


def _ro(db: str) -> sqlite3.Connection:
    return sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)


def build(p: GhTrafficParams, today: date, days: int = DAYS, own: dict | None = None,
          commits: dict | None = None, meta: dict | None = None) -> dict:
    """What the page shows. `state`: off | no_db | db_not_found | unreadable | not_registered | ok.
    `own` (issue #20): {(day, repo): {kind: count}} counted from the logs; None when there is none to show.
    `commits` (issue #21): `ghcommits.load` - commit days per repo and the days they cover; None when there are none.
    `meta` (ADR-0013): `gh_traffic.load_meta` - privacy and open issue / PR counts per repo. With `include_private`
    off, repos known to be private are left out even if Mnemento still holds their earlier points."""
    out = dict(enabled=p.enabled, state="off", repos=[], missing=[], mnemento=resolve_mnemento_python(p) is not None,
               last=status_line(load_state()), days=days, today=today.isoformat(), own=own is not None,
               commits=bool(commits and commits.get("covered")), include_private=p.include_private)
    if not p.enabled:
        return out
    db = resolve_db(p)
    if not db:
        return {**out, "state": "no_db"}
    if not Path(db).is_file():
        return {**out, "state": "db_not_found"}
    since = (today - timedelta(days=days - 1)).isoformat()
    try:
        con = _ro(db)
        try:
            have = {n for (n,) in con.execute("SELECT DISTINCT name FROM schemas")}
            out["missing"] = [x for x in TYPES if x not in have]
            pts = {x: con.execute("SELECT key, t, doc FROM series_points WHERE type = ? AND t >= ? ORDER BY t",
                                  (x, since if x == "gh_repo_traffic" else "0000")).fetchall()
                   for x in TYPES if x in have}
        finally:
            con.close()
    except sqlite3.Error:
        return {**out, "state": "unreadable"}
    if out["missing"]:
        out["state"] = "not_registered"
    else:
        out["state"] = "ok"
    repos: dict[str, dict] = {}
    rep = lambda name: repos.setdefault(name, dict(repo=name, days={}, stats=None, prev_stats=None, referrers=[],
                                                   paths=[], snapshot=None))
    for key, tt, doc in pts.get("gh_repo_traffic", []):
        d = json.loads(doc)
        rep(d.get("repo") or json.loads(key)[0])["days"][tt] = d
    for key, tt, doc in pts.get("gh_repo_stats", []):   # ordered by t: the last one wins
        d = json.loads(doc)
        r = rep(d.get("repo") or json.loads(key)[0])
        r["prev_stats"], r["stats"] = r["stats"], d
    for typ, field in (("gh_repo_referrer", "referrers"), ("gh_repo_path", "paths")):
        latest: dict[str, str] = {}
        for key, tt, doc in pts.get(typ, []):
            latest[json.loads(key)[0]] = tt
        for key, tt, doc in pts.get(typ, []):
            name = json.loads(key)[0]
            if latest[name] == tt:
                r = rep(name)
                r[field].append(json.loads(doc))
                r["snapshot"] = max(r["snapshot"] or tt, tt)
    for r in repos.values():
        for f in ("referrers", "paths"):
            r[f].sort(key=lambda x: (-x.get("count_14d", 0), str(x)))
        r["series"] = []
        for i in range(days):
            dd = (today - timedelta(days=days - 1 - i)).isoformat()
            v = r["days"].get(dd)
            r["series"].append(dict(day=dd, have=v is not None, **{m: (v or {}).get(m, 0) for m in
                                                                   ("views", "view_uniques", "clones", "clone_uniques")}))
        cov = (commits or {}).get("covered", {}).get(r["repo"])
        cdays = {d: n for (d, rp), n in (commits or {}).get("days", {}).items() if rp == r["repo"]}
        for x in r["series"]:   # None: the commit data does not reach this day
            x["commits"] = cdays.get(x["day"], 0) if cov is not None and x["day"] >= cov else None
        r["push"] = spikes(r["series"], cdays, cov)
        r["has_commits"] = any(x["commits"] is not None for x in r["series"])
        r["views"] = sum(x["views"] for x in r["series"])
        r["clones"] = sum(x["clones"] for x in r["series"])
        r["est"] = None
        if own is not None:   # issue #20: total / ours / outside estimate, per day and summed
            ests = []
            for x in r["series"]:
                kinds = own.get((x["day"], r["repo"]))
                if not x["have"] and not kinds:
                    continue
                e = estimate(x["clones"], x["clone_uniques"], kinds)
                if x["clones"] or e["activity"]:
                    ests.append(dict(day=x["day"], clones=x["clones"], uniques=x["clone_uniques"], have=x["have"],
                                     kinds=dict(kinds or {}), **e))
            r["est"] = dict(days=ests, ours=sum(e["ours"] for e in ests), outside=sum(e["outside"] for e in ests),
                            remote=sum(e["kinds"].get("remote_session", 0) for e in ests),
                            fetches=sum(e["activity"] - e["ours"] for e in ests), bot_days=sum(e["bot"] for e in ests))
        del r["days"]
        m = (meta or {}).get(r["repo"]) or {}
        r["private"] = m.get("private") is True
        r["open_issues"], r["open_prs"] = m.get("open_issues"), m.get("open_prs")
        r["created_on"] = m.get("created_on")   # issue #22: None until the daily run has seen it
    out["repos"] = sorted((r for r in repos.values() if p.include_private or not r["private"]),
                          key=lambda r: (-r["views"], r["repo"].lower()))
    return out


VIS = ("all", "public", "private")
SORTS = ("views", "issues", "issues_asc")                 # issue #22: `?sort=`; views is the original order
CREATED = {"all": None, "30d": 30, "90d": 90, "365d": 365, "since": None}   # issue #22: `?created=` (+ `since=`)


def view_opts(vis: str = "all", sort: str = "views", created: str = "all", since: str = "") -> dict:
    """The page's URL state, cleaned: unknown values fall back to the defaults; `since` must be a YYYY-MM-DD day."""
    try:
        since = date.fromisoformat(since).isoformat() if since and len(since) == 10 else ""
    except ValueError:
        since = ""
    created = created if created in CREATED else "all"
    if created == "since" and not since:
        created = "all"
    return dict(vis=vis if vis in VIS else "all", sort=sort if sort in SORTS else "views", created=created,
                since=since if created == "since" else "")


def _url(o: dict, lang: str, **change) -> str:
    """A /github link that keeps every other control's state; defaults are left out of the URL."""
    o = {**o, **change}
    if o["created"] != "since":
        o["since"] = ""
    q = [f"{k}={o[k]}" for k, d in (("vis", "all"), ("sort", "views"), ("created", "all"), ("since", ""))
         if o[k] != d]
    return escape("/github?" + "&".join([*q, f"lang={lang}"]))


def cutoff(o: dict, today: str) -> str | None:
    """The first creation day kept by the filter, or None for no filter."""
    if o["created"] == "since":
        return o["since"]
    n = CREATED.get(o["created"])
    return (date.fromisoformat(today) - timedelta(days=n - 1)).isoformat() if n else None


def select(repos: list[dict], o: dict, today: str) -> list[dict]:
    """issue #22: the creation-date filter, then the sort. Repos without a creation day yet stay in (the page notes
    them). The sort is stable, so ties keep the default order (views); repos without an issue count go last."""
    cut = cutoff(o, today)
    out = [r for r in repos if cut is None or not r.get("created_on") or r["created_on"] >= cut]
    if o["sort"] in ("issues", "issues_asc"):
        sign = -1 if o["sort"] == "issues" else 1
        out = sorted(out, key=lambda r: (r.get("open_issues") is None, sign * (r.get("open_issues") or 0)))
    return out


def _links(o: dict, lang: str, key: str, values, prefix: str, counts: dict | None = None) -> str:
    """One row of plain links for URL key `key`; labels are `{prefix}.{value}`, the row's label `{prefix}.label`."""
    label_key, links = prefix + ".label", []
    for v in values:
        label = escape(t(f"{prefix}.{v}", lang)) + (f' <span class="k">{counts[v]}</span>' if counts else "")
        links.append(f'<b class="on">{label}</b>' if v == o[key] else f'<a href="{_url(o, lang, **{key: v})}">{label}</a>')
    return f'<span class="k">{escape(t(label_key, lang))}</span> {" · ".join(links)}'


def _filter(repos: list[dict], o: dict, lang: str) -> str:
    """ADR-0013: all / public / private as plain links (`?vis=`); the server renders the chosen set."""
    n = dict(all=len(repos), private=sum(r["private"] for r in repos))
    n["public"] = n["all"] - n["private"]
    return f'<p class="filter">{_links(o, lang, "vis", VIS, "p.g.f", n)}</p>'


def _controls(o: dict, lang: str, missing: int) -> str:
    """issue #22: sort links, creation-date links and a GET form for "since a day". Plain HTML, no script."""
    e = lambda k, **kw: escape(t(k, lang, **kw))
    hidden = "".join(f'<input type="hidden" name="{k}" value="{escape(o[k])}">' for k, d in
                     (("vis", "all"), ("sort", "views")) if o[k] != d)
    form = (f'<form method="get" action="/github" class="since">{hidden}<input type="hidden" name="created" '
            f'value="since"><input type="hidden" name="lang" value="{escape(lang)}"><label>'
            + (f'<b class="on">{e("p.g.created.since")}</b>' if o["created"] == "since" else e("p.g.created.since"))
            + f' <input type="date" name="since" value="{escape(o["since"])}" required></label> '
            f'<button type="submit">{e("p.g.created.apply")}</button></form>')
    note = (f'<p class="k">{e("p.g.created.missing", n=missing)}</p>'
            if missing and o["created"] != "all" else "")
    return (f'<p class="filter">{_links(o, lang, "sort", SORTS, "p.g.sort")}</p>'
            f'<div class="filter">{_links(o, lang, "created", [k for k in CREATED if k != "since"], "p.g.created")}'
            f' · {form}</div>{note}')


def _bars(series: list[dict], lang: str) -> str:
    """Daily views (s1) and clones (s2) as side-by-side bars. Days never collected are drawn as a dotted base."""
    w, h, n = 640, 120, len(series)
    mx = max([1, *(max(x["views"], x["clones"]) for x in series)])
    bw = w / max(n, 1)
    parts = []
    for i, x in enumerate(series):
        x0 = i * bw
        tip = escape(t("p.g.tip", lang, day=x["day"], v=x["views"], vu=x["view_uniques"], c=x["clones"],
                       cu=x["clone_uniques"]) if x["have"] else t("p.g.tip_none", lang, day=x["day"]))
        if not x["have"]:
            parts.append(f'<g><title>{tip}</title><line x1="{x0 + 1:.1f}" x2="{x0 + bw - 1:.1f}" y1="{h - 1}" '
                         f'y2="{h - 1}" stroke="var(--muted)" stroke-dasharray="2 2"/></g>')
            continue
        vh, ch = x["views"] / mx * (h - 4), x["clones"] / mx * (h - 4)
        parts.append(f'<g><title>{tip}</title><rect x="{x0 + 1:.1f}" y="{h - vh:.1f}" width="{bw / 2 - 1:.1f}" '
                     f'height="{vh:.1f}" fill="var(--s1)"/><rect x="{x0 + bw / 2:.1f}" y="{h - ch:.1f}" '
                     f'width="{bw / 2 - 1:.1f}" height="{ch:.1f}" fill="var(--s2)"/>'
                     f'<rect x="{x0:.1f}" y="0" width="{bw:.1f}" height="{h}" fill="transparent"/></g>')
    # issue #21: a mark under each day with commits on the default branch; a dotted base where the data does not reach
    row = 0
    if any(x.get("commits") is not None for x in series):
        row = 12
        for i, x in enumerate(series):
            c, cx = x.get("commits"), i * bw + bw / 2
            if c:
                tip = escape(t("p.g.c.tip", lang, day=x["day"], n=c))
                parts.append(f'<g class="cm"><title>{tip}</title><rect x="{i * bw + 1:.1f}" y="{h + 3}" '
                             f'width="{max(bw - 2, 1):.1f}" height="8" rx="2" fill="var(--s3)"/></g>')
            elif c is None:
                parts.append(f'<line x1="{cx - 1:.1f}" x2="{cx + 1:.1f}" y1="{h + 7}" y2="{h + 7}" '
                             f'stroke="var(--muted)"/>')
    first, last = series[0]["day"], series[-1]["day"]
    return (f'<svg viewBox="0 0 {w} {h + 16 + row}" width="{w}" height="{h + 16 + row}" role="img" '
            f'aria-label="{escape(t("p.g.chart_aria", lang))}">{"".join(parts)}'
            f'<text x="0" y="{h + 13 + row}" font-size="11" fill="var(--muted)">{first}</text>'
            f'<text x="{w}" y="{h + 13 + row}" font-size="11" fill="var(--muted)" text-anchor="end">{last} '
            f'(max {mx})</text></svg>')


def _push_line(r: dict, lang: str) -> str:
    """issue #21: the spike/push observation, a template line. Empty when the repo has no commit data."""
    x = r.get("push")
    if x is None:
        return ""
    e = lambda k, **kw: escape(t(k, lang, **kw))
    text = (e("p.g.c.line", n=x["after"], m=x["spikes"], w=PUSH_WINDOW_DAYS) if x["spikes"]
            else e("p.g.c.no_spikes"))
    days = ", ".join(f'{s["day"]}{" ✓" if s["after_push"] else ""}' for s in x["days"])
    return (f'<p class="obs"><span class="badge">{e("p.g.c.obs")}</span> {text} '
            f'<span class="k">{e("p.g.c.def", t=x["threshold"], min=SPIKE_MIN, f=SPIKE_FACTOR)}'
            + (f' · {escape(days)}' if days else "") + '</span></p>')


def _table(rows: list[dict], field: str, lang: str) -> str:
    if not rows:
        return f'<p class="empty">{escape(t("p.g.none", lang))}</p>'
    body = "".join(f'<tr><td class="mono">{escape(str(r.get(field, "")))}</td><td class="n">{r.get("count_14d", 0)}</td>'
                   f'<td class="n">{r.get("uniques_14d", 0)}</td></tr>' for r in rows[:10])
    return (f'<table><thead><tr><th>{escape(t("p.g.c_" + field, lang))}</th><th class="n">{escape(t("p.g.c_count", lang))}'
            f'</th><th class="n">{escape(t("p.g.c_uniques", lang))}</th></tr></thead><tbody>{body}</tbody></table>')


def _stats(s: dict | None, prev: dict | None, lang: str, r: dict | None = None) -> str:
    """Stars, forks, watchers; open issues and open PRs apart when the repo list gave them (ADR-0013), else the REST
    count that mixes the two."""
    split = r is not None and (r.get("open_issues") is not None or r.get("open_prs") is not None)
    items = []
    for k in ("stars", "forks", "watchers", "open_issues"):
        if not s or k not in s or (split and k == "open_issues"):
            continue
        d = s[k] - prev[k] if prev and k in prev else 0
        delta = f' <span class="k">({"+" if d > 0 else ""}{d})</span>' if d else ""
        items.append(f'<span><span class="k">{escape(t("p.g.s_" + k, lang))}</span> <b>{s[k]}</b>{delta}</span>')
    if split:
        for k, key in (("open_issues", "p.g.s_issues"), ("open_prs", "p.g.s_prs")):
            if r.get(k) is not None:
                items.append(f'<span><span class="k">{escape(t(key, lang))}</span> <b>{r[k]}</b></span>')
    if not items:
        return ""
    return (f'<div class="stats">{"".join(items)}' + (f'<span class="k">'
            f'{escape(t("p.g.as_of", lang, day=s.get("snapshot_on", "")))}</span>' if s else "") + '</div>')


def _own(r: dict, days: int, lang: str) -> str:
    """issue #20: clones as GitHub counts them, ours from the logs, and the outside estimate."""
    x = r.get("est")
    if x is None:
        return ""
    e = lambda k, **kw: escape(t(k, lang, **kw))
    head = (f'<div class="stats"><span><span class="k">{e("p.g.o.total", days=days)}</span> <b>{r["clones"]}</b></span>'
            f'<span><span class="k">{e("p.g.o.ours")}</span> <b>{x["ours"]}</b>'
            + (f' <span class="k">{e("p.g.o.remote", n=x["remote"])}</span>' if x.get("remote") else "") + '</span>'
            + f'<span><span class="k">{e("p.g.o.outside")}</span> <b>≈ {x["outside"]}</b> '
            f'<span class="badge">{e("p.g.o.est")}</span></span>'
            + (f'<span class="k">{e("p.g.o.fetches", n=x["fetches"])}</span>' if x["fetches"] else "") + "</div>")
    if not x["days"]:
        return head
    body = "".join(
        f'<tr><td class="mono">{d["day"]}</td><td class="n">{d["clones"] if d["have"] else "—"}</td>'
        f'<td class="n">{d["uniques"] if d["have"] else "—"}</td><td class="n">{d["ours"]}</td>'
        f'<td class="n">≈ {d["outside"]}</td><td class="n">≈ {d["outside_uniques"]}</td>'
        f'<td>{e("p.g.o.bot") if d["bot"] else ""}</td></tr>' for d in reversed(x["days"]))
    return (head + f'<details><summary class="k">{e("p.g.o.by_day")}</summary><table><thead><tr>'
            f'<th>{e("p.g.o.c_day")}</th><th class="n">{e("p.g.o.c_total")}</th><th class="n">{e("p.g.o.c_uniques")}</th>'
            f'<th class="n">{e("p.g.o.c_ours")}</th><th class="n">{e("p.g.o.c_outside")}</th>'
            f'<th class="n">{e("p.g.o.c_outside_u")}</th><th></th></tr></thead><tbody>{body}</tbody></table></details>')


def render(data: dict, lang: str = "ko", vis: str = "all", sort: str = "views", created: str = "all",
           since: str = "") -> str:
    e = lambda k, **kw: escape(t(k, lang, **kw))
    o = view_opts(vis, sort, created, since)
    vis = o["vis"]
    parts = [f'<h1>{e("p.g.h1")}</h1><p class="sub">{e("p.g.sub", days=data["days"])}</p>']
    st = data["state"]
    if st == "off":
        parts.append(f'<div class="card note"><p><b>{e("p.g.off")}</b></p><p>{e("p.g.off_kept")}</p>'
                     f'<p><a href="/usage#gh">{e("p.g.off_switch")}</a></p><p>{e("p.g.off_how")}</p>'
                     f'<pre class="mono">[gh_traffic]\nenabled = true\nmnemento_db = "C:/Users/you/.mnemento/mnemento.db"\n'
                     f'mnemento_dir = "C:/path/to/mnemento"</pre><p class="k">{e("p.g.off_more")}</p></div>')
    elif st != "ok":
        parts.append(f'<div class="card note"><p><b>{e("p.g.state." + st)}</b></p>'
                     + (f'<p class="mono">{escape(", ".join(data["missing"]))}</p><p>{e("p.g.register_how")}</p>'
                        if st == "not_registered" else "") + "</div>")
    if data["enabled"] and not data["mnemento"]:
        parts.append(f'<div class="card note"><p>{e("p.g.no_mnemento")}</p></div>')
    if data["enabled"]:
        parts.append(f'<p class="k">{escape(data["last"])}</p>')
    if st in ("ok", "not_registered"):
        parts.append(f'<div class="card"><p><b>{e("p.g.o.h")}</b> <span class="badge">{e("p.g.o.est")}</span></p>'
                     f'<p class="k">{e("p.g.o.method")}</p><p class="k">{e("p.g.o.gaps")}</p>'
                     + ("" if data["own"] else f'<p class="k">{e("p.g.o.none")}</p>') + "</div>")
        if not data["repos"]:
            parts.append(f'<div class="card"><p class="empty">{e("p.g.empty")}</p></div>')
        shown = select(data["repos"], o, data["today"])   # issue #22: creation-date filter, then the sort
        if data["repos"]:
            parts.append(_controls(o, lang, sum(1 for r in shown if not r.get("created_on"))))
        if data.get("include_private") and data["repos"]:   # ADR-0013: all / public / private
            parts.append(_filter(shown, o, lang))
            if vis != "all":
                shown = [r for r in shown if r.get("private") == (vis == "private")]
        if data["repos"] and not shown:
            parts.append(f'<div class="card"><p class="empty">{e("p.g.none_match")}</p></div>')
        for r in shown:
            snap = f' <span class="k">{e("p.g.snap", day=r["snapshot"])}</span>' if r["snapshot"] else ""
            badge = f'<span class="badge private">{e("p.g.private")}</span>' if r.get("private") else ""
            made = (f'<span class="k">{e("p.g.created.on", day=r["created_on"])}</span>' if r.get("created_on")
                    else f'<span class="k">{e("p.g.created.unknown")}</span>' if o["created"] != "all" else "")
            parts.append(
                f'<section class="repo"><h2><span class="mono">{escape(r["repo"])}</span>{badge}<span class="k">'
                f'{e("p.g.totals", days=data["days"], v=r["views"], c=r["clones"])}</span>{made}</h2>'
                f'<div class="card">{_stats(r["stats"], r["prev_stats"], lang, r)}'
                f'<div class="lg"><span><i style="background:var(--s1)"></i>{e("p.g.views")}</span>'
                f'<span><i style="background:var(--s2)"></i>{e("p.g.clones")}</span>'
                + (f'<span><i style="background:var(--s3)"></i>{e("p.g.c.legend")}</span>' if r["has_commits"]
                   else "") + f'</div>{_bars(r["series"], lang)}{_push_line(r, lang)}'
                f'{_own(r, data["days"], lang)}'
                f'<div class="cols"><div><h3 class="k">{e("p.g.h_ref")}{snap}</h3>{_table(r["referrers"], "referrer", lang)}</div>'
                f'<div><h3 class="k">{e("p.g.h_path")}{snap}</h3>{_table(r["paths"], "path", lang)}</div></div></div></section>')
    return (head(t("p.title.github", lang), CSS, lang) + "<body>" + shell_html("github", "", lang)
            + "<main>" + "".join(parts) + "</main></body></html>")
