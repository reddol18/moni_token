"""LangGraph pages on the local server (issue #26, ADR-0014): /lg (weekly table), /lg/graph (global graph),
/lg/pending (waiting items with the owner's resume command). Server-rendered HTML and SVG, no external resources.

Shown per node: id / label, status, time and a reason of at most 40 characters - nothing else from the checkpoint
(the reader drops everything else before it gets here). Templates only, no LLM.
"""
import unicodedata
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from urllib.parse import urlencode

from . import lgread
from .i18n import t
from .lgspec import layers, load_all, parse_ref
from .ui import head, shell_html

ICON = dict(done="✅", waiting="⏸", failed="❌", running="▶", scheduled="🕒", none="○", na="—")
COLOR = dict(done="var(--good)", waiting="var(--warn)", failed="var(--critical)", running="var(--line)",
             scheduled="var(--muted)", none="var(--muted)", na="var(--grid)")
STATES = ("done", "waiting", "failed", "running", "scheduled", "none", "na")

CSS = r"""
main{max-width:1280px;margin:0 auto;padding:18px 16px 64px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:26px 0 8px;display:flex;gap:10px;align-items:baseline;
flex-wrap:wrap}.sub{color:var(--text-secondary);margin:0 0 12px}.k{color:var(--text-secondary);font-size:12px}
.card{background:var(--surface-1);border:1px solid var(--border);border-radius:10px;padding:14px;margin-top:8px;
min-width:0;overflow-x:auto}.note{border-left:3px solid var(--warn)}.empty{color:var(--muted)}
.tabs{display:flex;gap:14px;margin:6px 0 10px}.tabs .on{font-weight:600;text-decoration:underline}
.bar{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin:8px 0}.bar form{display:inline-flex;gap:6px;
align-items:center}.bar select,.bar input,.bar button{font:inherit;font-size:12px;padding:2px 6px;border-radius:6px;
border:1px solid var(--border);background:var(--surface-1);color:var(--text-primary)}
table.wk td,table.wk th{border-bottom:1px solid var(--grid);min-width:110px}table.wk tbody tr:nth-child(even) td{background:none}
table.wk tr.today th{color:var(--line)}table.wk tr.sec th{background:var(--surface-2);text-align:left;font-size:12px;
font-weight:600}td.c{border-left:3px solid transparent}
td.c .lbl{font-size:12px}td.c .r{font-size:12px;color:var(--text-secondary);overflow-wrap:anywhere}
.lg{display:flex;gap:14px;flex-wrap:wrap;color:var(--text-secondary);font-size:12px;margin:6px 0}
.lg i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:-1px}
svg.gg{display:block;max-width:none}svg.gg text{fill:var(--text-primary);font-size:12px}
svg.gg text.s{fill:var(--text-secondary);font-size:11px}svg.gg text.h{font-weight:600;font-size:13px}
code.cmd{display:block;white-space:pre-wrap;overflow-wrap:anywhere}button.cp{font:inherit;font-size:12px;
padding:1px 8px;border-radius:6px;border:1px solid var(--border);background:var(--surface-1);
color:var(--text-primary);cursor:pointer}
"""


def _e(key: str, lang: str, **kw) -> str:
    return escape(t(key, lang, **kw))


def gather(project: str = "", session: str = "") -> dict:
    """Registry + boards. `specs` are all registered graphs; `shown` the ones the filter keeps."""
    specs, bad = load_all()
    boards = {s["graph_id"]: lgread.read_boards(s) for s in specs}
    return dict(specs=specs, shown=lgread.select(specs, project, session), bad=bad, boards=boards,
                lib=lgread.decoder() is not None, project=project, session=session)


def _url(path: str, lang: str, **q) -> str:
    q = {k: v for k, v in q.items() if v}
    q["lang"] = lang
    return escape(path + "?" + urlencode(q))


def _tabs(cur: str, d: dict, lang: str, week: str = "") -> str:
    f = dict(project=d["project"], session=d["session"])
    items = [("week", "/lg", "p.lg.tab.week", dict(week=week)), ("graph", "/lg/graph", "p.lg.tab.graph", {}),
             ("pending", "/lg/pending", "p.lg.tab.pending", {})]
    return '<nav class="tabs">' + "".join(
        f'<a href="{_url(p, lang, **f, **x)}"{" class=on aria-current=page" if k == cur else ""}>{_e(lab, lang)}</a>'
        for k, p, lab, x in items) + "</nav>"


def _filter(path: str, d: dict, lang: str, extra: dict | None = None) -> str:
    projects = sorted({s["owner"].get("project", "") for s in d["specs"]} - {""})
    sessions = sorted({s["owner"].get("session", "") for s in d["specs"]} - {""})
    opt = lambda v, label, cur: (f'<option value="{escape(v)}"{" selected" if v == cur else ""}>'
                                 f'{escape(label)}</option>')
    ps = opt("", t("p.lg.f.all_projects", lang), d["project"]) + "".join(
        opt(p, Path(p).name or p, d["project"]) for p in projects)
    ss = opt("", t("p.lg.f.all_sessions", lang), d["session"]) + "".join(
        opt(s, s[:8], d["session"]) for s in sessions)
    hidden = "".join(f'<input type="hidden" name="{escape(k)}" value="{escape(v)}">'
                     for k, v in (extra or {}).items() if v)
    return (f'<form method="get" action="{path}">{hidden}<input type="hidden" name="lang" value="{escape(lang)}">'
            f'<label class="k">{_e("p.lg.f.project", lang)} <select name="project">{ps}</select></label> '
            f'<label class="k">{_e("p.lg.f.session", lang)} <select name="session">{ss}</select></label> '
            f'<button type="submit">{_e("p.lg.f.apply", lang)}</button></form>')


def _notes(d: dict, lang: str) -> str:
    out = []
    if not d["specs"]:
        out.append(f'<div class="card note"><p><b>{_e("p.lg.none", lang)}</b></p><p>{_e("p.lg.none_how", lang)}</p>'
                   f'<pre class="mono">moni-token lg register path/to/graph.json --session &lt;session id&gt;</pre>'
                   f'<p class="k">{_e("p.lg.none_more", lang)}</p></div>')
    if d["specs"] and not d["lib"]:
        out.append(f'<div class="card note"><p><b>{_e("p.lg.no_lib", lang)}</b></p>'
                   f'<pre class="mono">uv sync --extra langgraph</pre><p class="k">{_e("p.lg.no_lib_k", lang)}</p></div>')
    if d["bad"]:
        out.append(f'<div class="card note"><p>{_e("p.lg.bad", lang, files=", ".join(d["bad"]))}</p></div>')
    if d["specs"] and not d["shown"]:
        out.append(f'<div class="card"><p class="empty">{_e("p.lg.no_match", lang)}</p></div>')
    return "".join(out)


def _legend(lang: str, states=STATES) -> str:
    return '<div class="lg">' + "".join(
        f'<span><i style="background:{COLOR[s]}"></i>{ICON[s]} {_e("p.lg.st." + s, lang)}</span>' for s in states) + "</div>"


def _hm(at: str | None, day: str | None = None) -> str:
    x = lgread.parse_at(at)
    if not x:
        return ""
    return x.strftime("%H:%M") if day is None or x.date().isoformat() == day else x.strftime("%m-%d %H:%M")


def _page(title_key: str, body: str, lang: str) -> str:
    return (head(t(title_key, lang), CSS, lang) + "<body>" + shell_html("lg", "", lang) + "<main>" + body
            + "</main></body></html>")


def _state_note(gid: str, d: dict, lang: str) -> str:
    st = d["boards"].get(gid, {}).get("state", "ok")
    if st in ("ok", "no_lib"):
        return ""
    return f'<p class="k">{ICON["none"]} {_e("p.lg.db." + st, lang)}</p>'


def _owner(s: dict) -> str:
    p = s["owner"].get("project", "")
    ses = s["owner"].get("session", "")
    return escape(Path(p).name if p else "") + (f' · <span class="mono">{escape(ses[:8])}</span>' if ses else "")


def _cell_html(c: dict, n: dict, lang: str, day: str | None) -> str:
    st = c["state"]
    lab = t("p.lg.st." + st, lang)
    tm = _hm(c.get("at"), day)
    reason = c.get("reason") or ""
    tip = " · ".join(x for x in (n["label"], lab, tm, reason) if x)
    body = (f'{ICON[st]} <span class="lbl">{escape(lab)}</span>' if st != "na"
            else f'<span class="k" aria-label="{escape(lab)}">{ICON[st]}</span>')
    return (f'<td class="c" style="border-left-color:{COLOR[st]}" title="{escape(tip)}">{body}'
            + (f' <span class="k">{escape(tm)}</span>' if tm else "")
            + (f'<div class="r">{escape(reason)}</div>' if reason and st in ("waiting", "failed", "done", "running") else "")
            + "</td>")


def _head_row(s: dict, lang: str) -> str:
    return "".join(f'<th title="{escape(n["id"])} · {_e("p.lg.kind." + n["kind"], lang)}">{escape(n["label"])}'
                   f'{" <span class=k>(" + _e("p.lg.kind." + n["kind"], lang) + ")</span>" if n["kind"] != "rule" else ""}</th>'
                   for n in s["nodes"])


def _graph_h2(s: dict) -> str:
    return (f'<h2><span>{escape(s["title"])}</span><span class="k mono">{escape(s["graph_id"])}</span>'
            f'<span class="k">{_owner(s)}</span></h2>')


def render_threads(s: dict, d: dict, lang: str, all_: str = "", week: str = "") -> str:
    """Thread rows for an id-threaded graph (issue #27). `?all=<graph_id>` shows every completed thread."""
    gid = s["graph_id"]
    rd = d["boards"].get(gid, {})
    show_all = gid in {x.strip() for x in all_.split(",") if x.strip()}
    tr = lgread.thread_rows(s, rd.get("threads", []), show_all=show_all)
    ncol = len(s["nodes"]) + 2
    f = dict(project=d["project"], session=d["session"], week=week)

    def row(r: dict) -> str:
        cells = "".join(_cell_html(c, n, lang, None) for c, n in zip(r["cells"], s["nodes"]))
        return (f'<tr class="th-{r["state"]}"><th class="mono">{ICON[r["state"]]} {escape(r["thread"])}</th>{cells}'
                f'<td class="k">{escape(_hm(r["last"], ""))}</td></tr>')
    body = [f'<tr class="sec"><th colspan="{ncol}">{_e("p.lg.t.active", lang, n=len(tr["active"]))}</th></tr>']
    body += [row(r) for r in tr["active"]] or [f'<tr><td colspan="{ncol}" class="empty">{_e("p.lg.t.no_active", lang)}</td></tr>']
    if tr["done_total"]:
        if tr["done_hidden"]:
            label = _e("p.lg.t.done", lang, n=tr["done_total"], shown=len(tr["done"]))
            link = f' · <a href="{_url("/lg", lang, all=gid, **f)}">{_e("p.lg.t.show_all", lang)}</a>'
        elif show_all and tr["done_total"] > lgread.DONE_LIMIT:
            label = _e("p.lg.t.done_all", lang, n=tr["done_total"])
            link = f' · <a href="{_url("/lg", lang, **f)}">{_e("p.lg.t.show_less", lang, n=lgread.DONE_LIMIT)}</a>'
        else:
            label, link = _e("p.lg.t.done_all", lang, n=tr["done_total"]), ""
        body.append(f'<tr class="sec"><th colspan="{ncol}">{label}{link}</th></tr>')
        body += [row(r) for r in tr["done"]]
    notes = []
    if rd.get("total", 0) > rd.get("scanned", 0):
        notes.append(_e("p.lg.t.unscanned", lang, n=rd["total"] - rd["scanned"], max=lgread.MAX_SCAN))
    if rd.get("omitted"):
        notes.append(_e("p.lg.t.omitted", lang, n=rd["omitted"], max=lgread.MAX_THREADS))
    return (_graph_h2(s) + f'<div class="card">{_state_note(gid, d, lang)}<p class="k">{_e("p.lg.t.note", lang)}</p>'
            f'<table class="wk"><thead><tr><th>{_e("p.lg.t.thread", lang)}</th>{_head_row(s, lang)}'
            f'<th>{_e("p.lg.t.last", lang)}</th></tr></thead><tbody>{"".join(body)}</tbody></table>'
            + "".join(f'<p class="k">{x}</p>' for x in notes) + "</div>")


def render_week(d: dict, lang: str, week: str = "", today: date | None = None, all_: str = "") -> str:
    today = today or date.today()
    try:
        start = lgread.monday(date.fromisoformat(week)) if week else lgread.monday(today)
    except ValueError:
        start = lgread.monday(today)
    wk = start.isoformat()
    f = dict(project=d["project"], session=d["session"])
    nav = (f'<a href="{_url("/lg", lang, week=(start - timedelta(days=7)).isoformat(), **f)}">◀ {_e("p.lg.prev", lang)}</a>'
           f' · <a href="{_url("/lg", lang, **f)}">{_e("p.lg.this_week", lang)}</a> · '
           f'<a href="{_url("/lg", lang, week=(start + timedelta(days=7)).isoformat(), **f)}">{_e("p.lg.next", lang)} ▶</a>'
           f'<form method="get" action="/lg"><input type="hidden" name="lang" value="{escape(lang)}">'
           + "".join(f'<input type="hidden" name="{k}" value="{escape(v)}">' for k, v in f.items() if v)
           + f'<input type="date" name="week" value="{wk}" aria-label="{_e("p.lg.pick", lang)}">'
           f'<button type="submit">{_e("p.lg.go", lang)}</button></form>')
    parts = [f'<h1>{_e("p.lg.h1", lang)}</h1><p class="sub">{_e("p.lg.sub", lang)}</p>', _tabs("week", d, lang, week),
             f'<div class="bar">{_filter("/lg", d, lang, dict(week=week))}</div>', _notes(d, lang)]
    if any(s["thread"] == "date" for s in d["shown"]):
        parts.append(f'<div class="bar"><b>{_e("p.lg.week_of", lang, start=wk, end=(start + timedelta(days=6)).isoformat())}'
                     f'</b>{nav}</div>')
    if d["shown"]:
        parts.append(_legend(lang))
    for s in d["shown"]:
        if s["thread"] == "id":     # issue #27: thread rows, waits shown whatever day they were recorded
            parts.append(render_threads(s, d, lang, all_, week))
            continue
        tb = lgread.week_table(s, d["boards"][s["graph_id"]]["threads"], start, today)
        rows = []
        for r in tb["rows"]:
            cells = "".join(_cell_html(c, n, lang, r["day"]) for c, n in zip(r["cells"], s["nodes"]))
            rows.append(f'<tr{" class=today" if r["today"] else ""}><th>{_e("p.lg.wd." + r["wd"], lang)} '
                        f'<span class="k">{r["day"][5:]}</span></th>{cells}</tr>')
        parts.append(_graph_h2(s) + f'<div class="card">{_state_note(s["graph_id"], d, lang)}'
                     f'<table class="wk"><thead><tr><th>{_e("p.lg.day", lang)}</th>{_head_row(s, lang)}</tr></thead>'
                     f'<tbody>{"".join(rows)}</tbody></table></div>')
    return _page("p.title.lg", "".join(parts), lang)


# ---- global graph -------------------------------------------------------------------------------------------------

NW, NH, GX, GY, PAD, TOP, CGAP = 168, 46, 22, 34, 14, 60, 56
DASH = ' stroke-dasharray="4 3"'


def _fit(s: str, units: int) -> str:
    """Cut to a display width (East Asian wide characters count 2)."""
    w, out = 0, []
    for ch in s:
        cw = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        if w + cw > units:
            return "".join(out).rstrip() + "…"
        out.append(ch)
        w += cw
    return s


def graph_model(d: dict, today: date) -> dict:
    """Clusters (one per shown graph, plus one for endpoints outside the view), node boxes, edges. Deterministic:
    graphs by graph_id, nodes by longest-path layer then spec order."""
    shown = {s["graph_id"]: s for s in d["shown"]}
    by_id = {s["graph_id"]: s for s in d["specs"]}
    clusters, boxes, edges = [], {}, []
    x0 = 0
    for gid in sorted(shown):
        s = shown[gid]
        lay = layers(s)
        rows: dict[int, list[dict]] = {}
        for n in s["nodes"]:
            rows.setdefault(lay[n["id"]], []).append(n)
        thread, cur = lgread.current(s, d["boards"][gid]["threads"], today)
        width = max(260, max(len(v) for v in rows.values()) * (NW + GX) - GX + 2 * PAD)
        height = TOP + len(rows) * (NH + GY) - GY + PAD
        for li, ns in sorted(rows.items()):
            for j, n in enumerate(ns):
                c = cur[n["id"]]
                boxes[f"{gid}:{n['id']}"] = dict(x=x0 + PAD + j * (NW + GX), y=TOP + li * (NH + GY), label=n["label"],
                                                 node=n["id"], kind=n["kind"], graph=gid, ghost="",
                                                 day=today.isoformat(), **c)
        ths = d["boards"][gid]["threads"]
        clusters.append(dict(graph=gid, title=s["title"], owner=s["owner"], x=x0, w=width, h=height, thread=thread,
                             state=d["boards"][gid]["state"], by=s["thread"],
                             active=sum(1 for x in ths if x["board"] and lgread.is_active(x["board"]))))
        x0 += width + CGAP
        for a, b in s["edges"]:
            edges.append(dict(a=f"{gid}:{a}", b=f"{gid}:{b}", cross=False))
    ghosts: list[str] = []
    for s in d["specs"]:
        for dep in s["depends_on"]:
            a, b = dep["after"], f"{s['graph_id']}:{dep['node']}"
            if a not in boxes and b not in boxes:
                continue
            for end in (a, b):
                if end not in boxes and end not in ghosts:
                    ghosts.append(end)
            edges.append(dict(a=a, b=b, cross=True))
    if ghosts:
        h = TOP + len(ghosts) * (NH + GY) - GY + PAD
        clusters.append(dict(graph="", title="", owner={}, x=x0, w=260, h=h, thread=None, state="ghost"))
        for i, ref in enumerate(sorted(ghosts)):
            g, n = parse_ref(ref) or ("", ref)
            spec = by_id.get(g)
            known = spec is not None and any(x["id"] == n for x in spec["nodes"])
            label = next((x["label"] for x in spec["nodes"] if x["id"] == n), n) if known else n
            boxes[ref] = dict(x=x0 + PAD, y=TOP + i * (NH + GY), label=label, node=n, kind="", graph=g,
                              ghost="hidden" if known else "missing", state="na")
    W = max([c["x"] + c["w"] for c in clusters] or [0])
    H = max([c["h"] for c in clusters] or [0])
    return dict(clusters=clusters, boxes=boxes, edges=[e for e in edges if e["a"] in boxes and e["b"] in boxes],
                w=W, h=H)


def render_svg(m: dict, lang: str) -> str:
    if not m["clusters"]:
        return ""
    p = [f'<svg class="gg" width="{m["w"] + 2}" height="{m["h"] + 2}" viewBox="-1 -1 {m["w"] + 2} {m["h"] + 2}" '
         f'role="img" aria-label="{_e("p.lg.g.aria", lang)}"><defs>'
         '<marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
         '<path d="M0 0L10 5L0 10z" fill="var(--text-secondary)"/></marker></defs>']
    for c in m["clusters"]:
        title = (_fit(c["title"], 30) if c["graph"] else t("p.lg.g.outside", lang))
        sub = (c["graph"] + (" · " + Path(c["owner"].get("project", "")).name if c["owner"].get("project") else "")
               if c["graph"] else t("p.lg.g.outside_k", lang))
        if not c["graph"]:
            when = ""
        elif c.get("by") == "id":
            when = t("p.lg.g.active", lang, n=c["active"])
        else:
            when = t("p.lg.g.thread", lang, thread=c["thread"]) if c["thread"] else t("p.lg.g.no_thread", lang)
        p.append(f'<g><rect x="{c["x"]}" y="0" width="{c["w"]}" height="{c["h"]}" rx="10" fill="var(--surface-2)" '
                 f'stroke="var(--border)"{DASH if not c["graph"] else ""}/>'
                 f'<text class="h" x="{c["x"] + PAD}" y="18">{escape(title)}</text>'
                 f'<text class="s" x="{c["x"] + PAD}" y="34">{escape(_fit(sub, int((c["w"] - 2 * PAD) / 6.2)))}</text>' + (f'<text class="s" x="{c["x"] + PAD}" y="49">{escape(when)}</text>' if when else "") + "</g>")
    for e in m["edges"]:
        a, b = m["boxes"][e["a"]], m["boxes"][e["b"]]
        x1, y1 = a["x"] + NW / 2, a["y"] + NH
        x2, y2 = b["x"] + NW / 2, b["y"]
        if e["cross"]:
            if a["x"] + NW <= b["x"]:
                x1, y1, x2, y2 = a["x"] + NW, a["y"] + NH / 2, b["x"], b["y"] + NH / 2
            elif b["x"] + NW <= a["x"]:
                x1, y1, x2, y2 = a["x"], a["y"] + NH / 2, b["x"] + NW, b["y"] + NH / 2
            mx = (x1 + x2) / 2
            tip = escape(t("p.lg.g.dep", lang, a=e["a"], b=e["b"]))
            p.append(f'<path d="M{x1:.0f} {y1:.0f}C{mx:.0f} {y1:.0f} {mx:.0f} {y2:.0f} {x2:.0f} {y2:.0f}" fill="none" '
                     f'stroke="var(--text-secondary)" stroke-width="2" stroke-dasharray="6 4" marker-end="url(#ah)" '
                     f'class="cross"><title>{tip}</title></path>')
        else:
            p.append(f'<line x1="{x1:.0f}" y1="{y1:.0f}" x2="{x2:.0f}" y2="{y2 - 2:.0f}" stroke="var(--text-secondary)" '
                     f'stroke-width="1.5" marker-end="url(#ah)"/>')
    for key, b in m["boxes"].items():
        st = b.get("state", "na")
        lab = t("p.lg.st." + st, lang) if not b["ghost"] else t("p.lg.g.ghost_" + b["ghost"], lang)
        line2 = f'{ICON[st]} {lab}' if not b["ghost"] else lab
        if b.get("count", 0) > 1:
            line2 += f" ×{b['count']}"
            lab += f" ×{b['count']}"
        tm = _hm(b.get("at"), b.get("day"))
        if tm and not b["ghost"]:
            line2 += f" {tm}"
        tip = " · ".join(x for x in (key, b["label"], lab, tm, b.get("reason") or "") if x)
        p.append(f'<g class="node"><title>{escape(tip)}</title><rect x="{b["x"]}" y="{b["y"]}" width="{NW}" height="{NH}" '
                 f'rx="6" fill="var(--surface-1)" stroke="var(--border)"{DASH if b["ghost"] else ""}/>'
                 f'<rect x="{b["x"]}" y="{b["y"]}" width="5" height="{NH}" rx="2" fill="{COLOR[st]}"/>'
                 f'<text x="{b["x"] + 12}" y="{b["y"] + 18}">{escape(_fit(b["label"] if not b["ghost"] else key, 22))}</text>'
                 f'<text class="s" x="{b["x"] + 12}" y="{b["y"] + 36}">{escape(_fit(line2, 24))}</text></g>')
    p.append("</svg>")
    return "".join(p)


def render_graph(d: dict, lang: str, today: date | None = None) -> str:
    today = today or date.today()
    m = graph_model(d, today)
    parts = [f'<h1>{_e("p.lg.g.h1", lang)}</h1><p class="sub">{_e("p.lg.g.sub", lang, day=today.isoformat())}</p>',
             _tabs("graph", d, lang), f'<div class="bar">{_filter("/lg/graph", d, lang)}</div>', _notes(d, lang)]
    if m["clusters"]:
        parts.append(_legend(lang, ("done", "waiting", "failed", "running", "scheduled", "na"))
                     + f'<div class="lg"><span>── {_e("p.lg.g.edge", lang)}</span><span>╌╌ {_e("p.lg.g.cross", lang)}'
                     f'</span><span>┈ {_e("p.lg.g.ghost", lang)}</span></div>'
                     + (f'<p class="k">{_e("p.lg.g.id_rule", lang)}</p>'
                        if any(s["thread"] == "id" for s in d["shown"]) else ""))
        parts.append(f'<div class="card">{render_svg(m, lang)}</div>')
        rows = "".join(f'<tr><td class="mono">{escape(b["graph"] or "")}</td><td>{escape(b["label"])}</td>'
                       f'<td>{ICON[b.get("state", "na")]} {_e("p.lg.st." + b.get("state", "na"), lang)}</td>'
                       f'<td>{escape(_hm(b.get("at"), b.get("day")))}</td><td>{escape(b.get("reason") or "")}</td></tr>'
                       for b in m["boxes"].values() if not b["ghost"])
        deps = "".join(f'<li class="mono">{escape(e["a"])} → {escape(e["b"])}</li>' for e in m["edges"] if e["cross"])
        parts.append(f'<details class="card"><summary class="k">{_e("p.lg.g.table", lang)}</summary><table><thead><tr>'
                     f'<th>{_e("p.lg.c.graph", lang)}</th><th>{_e("p.lg.c.node", lang)}</th>'
                     f'<th>{_e("p.lg.c.status", lang)}</th><th>{_e("p.lg.c.at", lang)}</th>'
                     f'<th>{_e("p.lg.c.reason", lang)}</th></tr></thead><tbody>{rows}</tbody></table>'
                     + (f'<p class="k">{_e("p.lg.g.cross", lang)}</p><ul>{deps}</ul>' if deps else "") + "</details>")
    return _page("p.title.lg", "".join(parts), lang)


# ---- pending ------------------------------------------------------------------------------------------------------

COPY_JS = ("<script>document.querySelectorAll('button.cp').forEach(b=>b.onclick=()=>{navigator.clipboard&&"
           "navigator.clipboard.writeText(b.dataset.copy).then(()=>{b.textContent=b.dataset.done})})</script>")


def render_pending(d: dict, lang: str) -> str:
    items = lgread.pending(d["shown"], d["boards"])
    parts = [f'<h1>{_e("p.lg.p.h1", lang)}</h1><p class="sub">{_e("p.lg.p.sub", lang)}</p>', _tabs("pending", d, lang),
             f'<div class="bar">{_filter("/lg/pending", d, lang)}</div>', _notes(d, lang)]
    if d["shown"]:
        parts.append(f'<p><b>{escape(one_line(len(items), lang) or t("p.lg.p.zero", lang))}</b></p>')
    if items:
        rows = "".join(
            f'<tr><td>{escape(x["title"])}<div class="k mono">{escape(x["graph"])}</div></td>'
            f'<td class="mono">{escape(x["thread"])}</td><td>{ICON["waiting"]} {escape(x["label"])}'
            f'<div class="k mono">{escape(x["node"])}</div></td><td>{escape(x["reason"])}</td>'
            f'<td>{escape(_hm(x["at"], ""))}</td>'
            + (f'<td><code class="cmd">{escape(x["resume_command"])}</code> <button type="button" class="cp" '
               f'data-copy="{escape(x["resume_command"])}" data-done="{_e("p.lg.p.copied", lang)}">'
               f'{_e("p.lg.p.copy", lang)}</button></td>' if x["resume_command"]
               else f'<td class="k">{_e("p.lg.p.no_cmd", lang)}</td>') + "</tr>" for x in items)
        parts.append(f'<div class="card"><table><thead><tr><th>{_e("p.lg.c.graph", lang)}</th>'
                     f'<th>{_e("p.lg.c.thread", lang)}</th><th>{_e("p.lg.c.node", lang)}</th>'
                     f'<th>{_e("p.lg.c.reason", lang)}</th><th>{_e("p.lg.c.since", lang)}</th>'
                     f'<th>{_e("p.lg.c.resume", lang)}</th></tr></thead><tbody>{rows}</tbody></table>'
                     f'<p class="k">{_e("p.lg.p.how", lang)}</p></div>{COPY_JS}')
    return _page("p.title.lg", "".join(parts), lang)


def one_line(n: int, lang: str) -> str:
    """The SessionStart summary, e.g. '⏸ 3 waiting' (cli.lg.one_line); empty when nothing waits (a hook then prints nothing)."""
    return t("cli.lg.one_line", lang, n=n) if n else ""
