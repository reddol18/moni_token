"""The prompt log page (issue #23, ADR-0015), served by the map server at /prompts while [prompt_log] is on.

A `git log`-style timeline of the owner's prompts, grouped under each session's title (with its title history),
compaction summaries and PR links folded in, moni_token's numbers up to the next prompt, and commit days gh-traffic
already stored. Filters and search are plain GET parameters (SQLite FTS5, local); the three charts are server-rendered
SVG. Deleting is a POST with the page's per-process token. Templates only, no LLM, no request leaves the PC.
"""
import json
from datetime import date, datetime, timedelta
from html import escape

from . import promptlog as pl
from .i18n import t
from .ui import head, shell_html

PAGE = 100           # timeline rows per page
TOKENS_N = 120       # bars in "tokens per prompt"
DAYS_MAX = 90        # bars in "prompts per day"
TOP_N = 10

CSS = r"""
main{max-width:1280px;margin:0 auto;padding:18px 16px 64px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:22px 0 8px}.sub{color:var(--text-secondary);margin:0 0 12px}
.k{color:var(--text-secondary);font-size:12px}.card{background:var(--surface-1);border:1px solid var(--border);
border-radius:10px;padding:14px;margin-top:8px;min-width:0}.note{border-left:3px solid var(--warn)}
form.f{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}form.f input,form.f select,form.f button{font:inherit;
padding:3px 8px;border-radius:6px;border:1px solid var(--border);background:var(--surface-1);color:var(--text-primary)}
form.f input[type=search]{width:260px}.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:12px}
svg{display:block;max-width:100%}.sess{margin-top:14px}.sh{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap;
padding:6px 0;border-bottom:1px solid var(--border)}.sh b{font-size:14px}.sh a{color:var(--line)}
.row{display:grid;grid-template-columns:110px 74px minmax(0,1fr) auto;gap:10px;padding:5px 0;border-bottom:1px solid var(--grid);
align-items:start}.row .t{font-family:var(--mono);font-size:12px;color:var(--text-secondary)}.row .id{font-family:var(--mono);
font-size:12px;color:var(--s4)}.row .n{font-family:var(--mono);font-size:12px;color:var(--text-secondary);white-space:nowrap;text-align:right}
details>summary{cursor:pointer;list-style:none;overflow-wrap:anywhere}details>summary::before{content:"▸ ";color:var(--muted)}
details[open]>summary::before{content:"▾ "}pre.txt{white-space:pre-wrap;overflow-wrap:anywhere;font-family:var(--mono);
font-size:12px;background:var(--surface-2);padding:8px;border-radius:6px;margin:6px 0;max-height:60vh;overflow:auto}
.cs{color:var(--s7)}button.del{font:inherit;font-size:11px;padding:0 6px;border-radius:4px;border:1px solid var(--border);
background:transparent;color:var(--muted);cursor:pointer;margin-left:6px}button.del:hover{color:var(--critical);border-color:var(--critical)}
.hist{margin:2px 0 6px}.hist li{font-size:12px}.empty{color:var(--muted)}.more{margin:14px 0}.top td{font-size:12px}
.red{color:var(--warn)}
"""


def opts(project: str = "", frm: str = "", to: str = "", q: str = "", offset: str = "0") -> dict:
    """The page's URL state, cleaned: dates must be YYYY-MM-DD, the offset a small non-negative number."""
    day = lambda s: date.fromisoformat(s).isoformat() if isinstance(s, str) and len(s) == 10 and _is_day(s) else ""
    try:
        off = max(0, min(int(offset or 0), 10_000_000))
    except ValueError:
        off = 0
    return dict(project=(project or "")[:200], frm=day(frm), to=day(to), q=(q or "").strip()[:200], offset=off)


def _is_day(s: str) -> bool:
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _ms(day: str, plus: int = 0) -> int | None:
    if not day:
        return None
    return int(datetime.combine(date.fromisoformat(day) + timedelta(days=plus), datetime.min.time()).timestamp() * 1000)


def build(con, ucon, o: dict, p=None) -> dict:
    cond, args = pl.where(con, o["project"] or None, _ms(o["frm"]), _ms(o["to"], 1), o["q"] or None)
    shown = pl.rows(con, cond, args, PAGE, o["offset"])
    pcond, pargs = cond + " AND e.kind = 'prompt'", args
    recent = list(reversed(pl.rows(con, pcond, pargs, TOKENS_N, 0)))
    top = pl.rows(con, pcond + " AND s.usd IS NOT NULL", pargs, TOP_N, 0, order="s.usd DESC, e.ts_ms DESC")
    names = {r["project"] or r["project_dir"] for r in shown}
    return dict(enabled=True, rows=shown, total=pl.total(con, cond, args), sessions=pl.sessions_meta(
        con, [r["session_id"] for r in shown]), projects=pl.projects(con), per_day=pl.per_day(con, cond, args),
        recent=recent, top=top, commits=pl.commits_by_day(ucon, names), counts=pl.counts(con),
        mnemento=pl.mnemento_status_line(con), fts=pl.has_fts(con))


def off() -> dict:
    return dict(enabled=False)


# --- formatting -----------------------------------------------------------------------------------------------------

def tk(n) -> str:
    if n is None:
        return "—"
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{round(n / 1e3)}k" if n >= 1e3 else str(n)


def dur(ms) -> str:
    if ms is None:
        return "—"
    s = round(ms / 1000)
    return f"{s}s" if s < 60 else f"{s // 60}m" if s < 3600 else f"{s // 3600}h{(s % 3600) // 60:02d}m"


def _first_line(text: str, n: int = 140) -> str:
    line = next((x for x in text.splitlines() if x.strip()), "")
    return line[:n] + ("…" if len(line) > n or len(text.strip()) > len(line.strip()) else "")


def _dt(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


def _url(o: dict, lang: str, **change) -> str:
    from urllib.parse import urlencode
    o = {**o, **change}
    q = {k2: o[k] for k, k2 in (("project", "project"), ("frm", "from"), ("to", "to"), ("q", "q"), ("offset", "offset"))
         if o[k]}
    q["lang"] = lang
    return escape("/prompts?" + urlencode(q))


# --- charts (server-rendered SVG, the GitHub page's style) ----------------------------------------------------------

def _bars_tokens(recent: list[dict], lang: str) -> str:
    w, h = 640, 120
    vals = [r["tokens"] or 0 for r in recent]
    if not vals:
        return f'<p class="empty">{escape(t("p.pl.none", lang))}</p>'
    mx, bw = max([1, *vals]), w / max(len(vals), 1)
    parts = []
    for i, r in enumerate(recent):
        v = r["tokens"] or 0
        bh = v / mx * (h - 4)
        tip = escape(t("p.pl.tip_tok", lang, at=_dt(r["ts_ms"]), tok=tk(r["tokens"]),
                       usd=f"{r['usd']:.2f}" if r["usd"] is not None else "—", tools=r["tools"] or 0))
        parts.append(f'<g><title>{tip}</title><rect x="{i * bw + 0.5:.1f}" y="{h - bh:.1f}" width="{max(bw - 1, 1):.1f}" '
                     f'height="{bh:.1f}" fill="var(--s1)"/><rect x="{i * bw:.1f}" y="0" width="{bw:.1f}" height="{h}" '
                     f'fill="transparent"/></g>')
    return (f'<svg viewBox="0 0 {w} {h + 16}" width="{w}" height="{h + 16}" role="img" '
            f'aria-label="{escape(t("p.pl.c_tokens", lang))}">{"".join(parts)}'
            f'<text x="0" y="{h + 13}" font-size="11" fill="var(--muted)">{_dt(recent[0]["ts_ms"])}</text>'
            f'<text x="{w}" y="{h + 13}" font-size="11" fill="var(--muted)" text-anchor="end">{_dt(recent[-1]["ts_ms"])} '
            f'(max {tk(mx)})</text></svg>')


def _bars_days(per_day: list[tuple[str, int]], lang: str) -> str:
    w, h = 640, 120
    if not per_day:
        return f'<p class="empty">{escape(t("p.pl.none", lang))}</p>'
    have = dict(per_day)
    last = date.fromisoformat(per_day[-1][0])
    first = max(date.fromisoformat(per_day[0][0]), last - timedelta(days=DAYS_MAX - 1))
    days = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
    mx, bw = max([1, *(have.get(d, 0) for d in days)]), w / len(days)
    parts = []
    for i, d in enumerate(days):
        n = have.get(d, 0)
        bh = n / mx * (h - 4)
        parts.append(f'<g><title>{escape(t("p.pl.tip_day", lang, day=d, n=n))}</title><rect x="{i * bw + 0.5:.1f}" '
                     f'y="{h - bh:.1f}" width="{max(bw - 1, 1):.1f}" height="{bh:.1f}" fill="var(--s3)"/>'
                     f'<rect x="{i * bw:.1f}" y="0" width="{bw:.1f}" height="{h}" fill="transparent"/></g>')
    return (f'<svg viewBox="0 0 {w} {h + 16}" width="{w}" height="{h + 16}" role="img" '
            f'aria-label="{escape(t("p.pl.c_days", lang))}">{"".join(parts)}'
            f'<text x="0" y="{h + 13}" font-size="11" fill="var(--muted)">{days[0]}</text>'
            f'<text x="{w}" y="{h + 13}" font-size="11" fill="var(--muted)" text-anchor="end">{days[-1]} (max {mx})</text>'
            f'</svg>')


def _top(top: list[dict], lang: str) -> str:
    if not top:
        return f'<p class="empty">{escape(t("p.pl.none", lang))}</p>'
    mx = max([1e-9, *(r["usd"] or 0 for r in top)])
    body = "".join(
        f'<tr><td class="mono">{_dt(r["ts_ms"])}</td><td>{escape(_first_line(r["text"], 60))}'
        f'<div style="height:4px;background:var(--s2);border-radius:2px;width:{(r["usd"] or 0) / mx * 100:.0f}%"></div></td>'
        f'<td class="n">${r["usd"]:.2f}</td><td class="n">{tk(r["tokens"])}</td><td class="n">{r["tools"] or 0}</td></tr>'
        for r in top)
    e = lambda k: escape(t(k, lang))
    return (f'<table class="top"><thead><tr><th>{e("p.pl.h_when")}</th><th>{e("p.pl.h_prompt")}</th>'
            f'<th class="n">USD</th><th class="n">{e("p.pl.h_tokens")}</th><th class="n">{e("p.pl.h_tools")}</th></tr>'
            f'</thead><tbody>{body}</tbody></table>')


# --- the timeline ---------------------------------------------------------------------------------------------------

def _row(r: dict, lang: str) -> str:
    e = lambda k, **kw: escape(t(k, lang, **kw))
    badge = ""
    if r["kind"] == "compact_summary":
        badge = f'<span class="badge cs">{e("p.pl.compact")}</span> '
    elif r["source"] in ("queued", "suggestion_accepted"):
        badge = f'<span class="badge">{e("p.pl.src_" + r["source"])}</span> '
    extra = ""
    if r["images"]:
        extra += f' <span class="k">{e("p.pl.images", n=r["images"])}</span>'
    if r["redacted"]:
        extra += f' <span class="k red">{e("p.pl.redacted", n=r["redacted"])}</span>'
    nums = ""
    if r["kind"] == "prompt":
        nums = (f'<span title="{e("p.pl.nums_tip")}">{tk(r["tokens"])} · '
                + (f'${r["usd"]:.2f}' if r["usd"] is not None else "—")
                + f' · {e("p.pl.n_tools", n=r["tools"] if r["tools"] is not None else "—")} · {dur(r["dur_ms"])}'
                + ("" if r["final"] or r["tokens"] is None else " …") + "</span>")
    summary = escape(_first_line(r["text"])) or f'<span class="k">{e("p.pl.no_text")}</span>'
    return (f'<div class="row" data-uuid="{escape(r["uuid"])}"><span class="t">{_dt(r["ts_ms"])}</span>'
            f'<span class="id" title="{escape(r["uuid"])}">{escape(r["uuid"][:8])}</span>'
            f'<details><summary>{badge}{summary}{extra}</summary><pre class="txt">{escape(r["text"])}</pre>'
            f'<span class="k">{e("p.pl.chars", n=r["orig_len"])}</span></details>'
            f'<span class="n">{nums}<button type="button" class="del" data-uuid="{escape(r["uuid"])}" '
            f'title="{e("p.pl.del_tip")}">{e("p.pl.del")}</button></span></div>')


def _session_head(sid: str | None, m: dict, rows: list[dict], commits: dict, lang: str) -> str:
    e = lambda k, **kw: escape(t(k, lang, **kw))
    title = (m or {}).get("title")
    proj = rows[0]["project"] or rows[0]["project_dir"]
    parts = [f'<b>{escape(title["text"]) if title else e("p.pl.untitled")}</b>',
             f'<span class="k">{escape(proj)}</span>',
             f'<span class="k mono" title="{escape(sid or "")}">{escape((sid or "-")[:8])}</span>']
    if sid:
        parts.append(f'<a class="k" href="vscode://anthropic.claude-code/open?session={escape(sid)}" '
                     f'title="{e("p.pl.vscode_tip")}">{e("p.pl.vscode")}</a>')
    for pr in (m or {}).get("prs", []):
        label = f'#{pr["number"]}' if pr.get("number") else "PR"
        parts.append(f'<a class="k" href="{escape(pr["url"])}" rel="noreferrer" title="{escape(pr["url"])}">'
                     f'{escape(label)}</a>')
    days = sorted({datetime.fromtimestamp(r["ts_ms"] / 1000).strftime("%Y-%m-%d") for r in rows})
    # gh_commits days are UTC; a local day is close enough for "commits around this session"
    c = [(d, commits.get((proj, d))) for d in days if commits.get((proj, d))]
    if c:
        parts.append(f'<span class="k">{e("p.pl.commits", list=", ".join(f"{d[5:]} {n}" for d, n in c))}</span>')
    if sid:
        parts.append(f'<button type="button" class="del" data-session="{escape(sid)}" title="{e("p.pl.del_s_tip")}">'
                     f'{e("p.pl.del_s")}</button>')
    titles = (m or {}).get("titles", [])
    hist = ""
    if len(titles) > 1:
        hist = (f'<details class="hist"><summary class="k">{e("p.pl.title_hist", n=len(titles))}</summary><ul>'
                + "".join(f'<li><span class="mono k">{_dt(x["ts_ms"])}</span> '
                          f'<span class="badge">{e("p.pl." + x["kind"])}</span> {escape(x["text"])}</li>' for x in titles)
                + "</ul></details>")
    return f'<div class="sh">{" ".join(parts)}</div>{hist}'


def _timeline(data: dict, lang: str) -> str:
    rows = data["rows"]
    if not rows:
        return f'<div class="card"><p class="empty">{escape(t("p.pl.none_match", lang))}</p></div>'
    groups: list[tuple[str | None, list[dict]]] = []
    for r in rows:   # consecutive rows of one session form a group, like a branch in `git log --graph`
        if groups and groups[-1][0] == r["session_id"]:
            groups[-1][1].append(r)
        else:
            groups.append((r["session_id"], [r]))
    return "".join(f'<section class="sess">{_session_head(sid, data["sessions"].get(sid), rs, data["commits"], lang)}'
                   + "".join(_row(r, lang) for r in rs) + "</section>" for sid, rs in groups)


def _form(data: dict, o: dict, lang: str) -> str:
    e = lambda k, **kw: escape(t(k, lang, **kw))
    opts_html = f'<option value="">{e("p.pl.all_projects")}</option>' + "".join(
        f'<option value="{escape(p)}"{" selected" if p == o["project"] else ""}>{escape(p)} ({n})</option>'
        for p, n in data["projects"])
    return (f'<form class="f" method="get" action="/prompts"><select name="project" aria-label="{e("p.pl.project")}">'
            f'{opts_html}</select><label class="k">{e("p.pl.from")} <input type="date" name="from" value="{o["frm"]}">'
            f'</label><label class="k">{e("p.pl.to")} <input type="date" name="to" value="{o["to"]}"></label>'
            f'<input type="search" name="q" value="{escape(o["q"])}" placeholder="{e("p.pl.search")}" '
            f'aria-label="{e("p.pl.search")}"><input type="hidden" name="lang" value="{escape(lang)}">'
            f'<button type="submit">{e("p.pl.apply")}</button> <a class="k" href="/prompts?lang={escape(lang)}">'
            f'{e("p.pl.clear")}</a></form>')


SCRIPT = r"""<script>
document.addEventListener('click',async ev=>{const b=ev.target.closest('button.del');if(!b)return;
 const body=b.dataset.session?{session:b.dataset.session}:{uuid:b.dataset.uuid};
 if(!confirm(T(b.dataset.session?'p.pl.del_s_confirm':'p.pl.del_confirm')))return;
 const r=await fetch('/api/prompts/delete',{method:'POST',headers:{'Content-Type':'application/json','X-Moni-Token':TOKEN},body:JSON.stringify(body)});
 const d=await r.json().catch(()=>({}));
 if(r.ok){location.reload()}else{alert(T('p.pl.del_fail')+' ('+(d.error||r.status)+')')}});
</script>"""


def render(data: dict, lang: str = "ko", o: dict | None = None, token: str | None = None) -> str:
    o = o or opts()
    e = lambda k, **kw: escape(t(k, lang, **kw))
    parts = [f'<h1>{e("p.pl.h1")}</h1>']
    if not data["enabled"]:
        parts.append(f'<div class="card note"><p><b>{e("p.pl.off")}</b></p><p>{e("p.pl.off_what")}</p>'
                     f'<pre class="mono">[prompt_log]\nenabled = true</pre><p class="k">{e("p.pl.off_cli")}</p></div>')
    else:
        c = data["counts"]
        k = c["kinds"]
        parts.append(f'<p class="sub">{e("p.pl.sub", prompts=k.get("prompt", 0), sessions=c["sessions"], summaries=k.get("compact_summary", 0), titles=k.get("ai_title", 0) + k.get("custom_title", 0), prs=k.get("pr_link", 0), red=sum(c["redactions"].values()))}</p>'
                     f'<p class="k">{e("p.pl.local")} · {escape(data["mnemento"])}</p>')
        parts.append(_form(data, o, lang))
        parts.append(f'<div class="charts"><div class="card"><h2>{e("p.pl.c_tokens")}</h2>'
                     f'{_bars_tokens(data["recent"], lang)}</div><div class="card"><h2>{e("p.pl.c_days")}</h2>'
                     f'{_bars_days(data["per_day"], lang)}</div></div>'
                     f'<div class="card"><h2>{e("p.pl.c_top")}</h2>{_top(data["top"], lang)}</div>')
        shown_to = o["offset"] + len(data["rows"])
        parts.append(f'<h2>{e("p.pl.timeline")} <span class="k">'
                     f'{e("p.pl.range", a=o["offset"] + 1 if data["rows"] else 0, b=shown_to, n=data["total"])}'
                     + (f' · {e("p.pl.search_like")}' if o["q"] and not data["fts"] else "") + '</span></h2>')
        parts.append(_timeline(data, lang))
        nav = []
        if o["offset"] > 0:
            nav.append(f'<a href="{_url(o, lang, offset=max(0, o["offset"] - PAGE))}">{e("p.pl.newer")}</a>')
        if shown_to < data["total"]:
            nav.append(f'<a href="{_url(o, lang, offset=shown_to)}">{e("p.pl.older")}</a>')
        if nav:
            parts.append(f'<p class="more">{" · ".join(nav)}</p>')
    tok = f'<script>window.TOKEN={json.dumps(token or "")};</script>' if data["enabled"] else ""
    return (head(t("p.title.prompts", lang), CSS, lang) + "<body>" + shell_html("prompts", "", lang)
            + "<main>" + "".join(parts) + "</main>" + tok + (SCRIPT if data["enabled"] else "") + "</body></html>")
