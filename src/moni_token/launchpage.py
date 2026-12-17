"""The launcher page (issue #25, ADR-0016), served by the map server at /launch.

Root folder, the projects under it (most recently active first, from usage.db), one VS Code window for the chosen
ones, recent launches (re-open, add projects, rename, delete). Every change is a POST with the page's per-process
token; the server does the checks (launcher.py). Templates only, no LLM, no request leaves the PC.
"""
import json
from datetime import datetime
from html import escape

from . import launcher as ln
from . import vscodeext
from .i18n import t
from .ui import head, shell_html

CSS = r"""
main{max-width:1180px;margin:0 auto;padding:18px 16px 64px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:0 0 8px}.sub{color:var(--text-secondary);margin:0 0 12px}
.k{color:var(--text-secondary);font-size:12px}.card{background:var(--surface-1);border:1px solid var(--border);
border-radius:10px;padding:14px;margin-top:12px;min-width:0}.note{border-left:3px solid var(--warn)}
.bad{color:var(--critical)}.ok{color:var(--good)}
input[type=text],select,button{font:inherit;padding:3px 8px;border-radius:6px;border:1px solid var(--border);
background:var(--surface-1);color:var(--text-primary)}button{cursor:pointer}button.pri{border-color:var(--line);
background:var(--surface-2);font-weight:600}input.root{width:min(520px,100%)}input.label{width:260px}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}td .k{white-space:nowrap}tr.off td{color:var(--muted)}
#msg,#cmsg{margin-top:8px;min-height:1.5em}#msg.err,#cmsg.err{color:var(--critical)}#msg.ok,#cmsg.ok{color:var(--good)}
#clean table{margin-top:8px}
ol.help li{margin:4px 0}code{background:var(--surface-2);padding:0 4px;border-radius:4px}
"""


def _dt(ms) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M") if ms else "—"


def _tk(n) -> str:
    if not n:
        return "—"
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{round(n / 1e3)}k" if n >= 1e3 else str(n)


def build(root_s: str, con, now_ms: int, code=None) -> dict:
    """Everything the page shows. `code` (tests) replaces the VS Code CLI lookup."""
    d = dict(root=root_s, root_err=None, projects=[], history=[], code=code if code is not None else ln.find_code(),
             ext=vscodeext.status())
    if root_s:
        try:
            root = ln.check_root(root_s)
            d["projects"] = ln.list_projects(root, con, now_ms)
        except ln.LaunchError as e:
            d["root_err"] = e.code
    d["history"] = ln.history(con) if con is not None else []
    return d


def _projects(d: dict, lang: str) -> str:
    e = lambda k, **kw: escape(t(k, lang, **kw))
    if not d["root"]:
        return f'<p class="k">{e("p.ln.no_root")}</p>'
    if d["root_err"]:
        return f'<p class="bad">{e("p.ln.err." + d["root_err"])}</p>'
    if not d["projects"]:
        return f'<p class="k">{e("p.ln.no_projects")}</p>'
    rows = []
    for p in d["projects"]:
        nm = escape(p["name"])
        if not p["ok"]:
            rows.append(f'<tr class="off"><td></td><td class="mono">{nm}</td><td colspan="3" class="k">'
                        f'{e("p.ln.skip_" + p["why"])}</td></tr>')
            continue
        cont = p["session_ms"] is not None
        rows.append(
            f'<tr data-name="{nm}"{" hidden" if p["hidden"] else ""}><td><input type="checkbox" class="pick" '
            f'aria-label="{nm}"></td><td class="mono">{nm}</td><td class="k">{_dt(p["last_ms"])}</td>'
            f'<td class="k n">{_tk(p["tokens_week"])}</td><td><select class="mode" aria-label="{e("p.ln.mode")}">'
            f'<option value="continue"{" selected" if cont else ""}>{e("p.ln.m_continue")}</option>'
            f'<option value="new"{"" if cont else " selected"}>{e("p.ln.m_new")}</option></select>'
            + ("" if cont else f' <span class="k">{e("p.ln.no_session")}</span>') + "</td></tr>")
    hidden = sum(1 for p in d["projects"] if p["hidden"] and p["ok"])
    return (f'<table><thead><tr><th></th><th>{e("p.ln.h_project")}</th><th>{e("p.ln.h_last")}</th>'
            f'<th class="n">{e("p.ln.h_week")}</th><th>{e("p.ln.h_mode")}</th></tr></thead><tbody>{"".join(rows)}'
            f'</tbody></table>' + (f'<p class="k"><label><input type="checkbox" id="showhidden"> '
                                   f'{e("p.ln.show_hidden", n=hidden)}</label></p>' if hidden else "")
            + f'<div class="row" style="margin-top:10px"><input type="text" class="label" id="label" maxlength="80" '
              f'placeholder="{e("p.ln.label_ph")}" aria-label="{e("p.ln.label_ph")}">'
              f'<button type="button" class="pri" id="go">{e("p.ln.open")}</button>'
              f'<span class="k">{e("p.ln.open_k")}</span></div>')


def _history(d: dict, lang: str) -> str:
    e = lambda k, **kw: escape(t(k, lang, **kw))
    if not d["history"]:
        return f'<p class="k">{e("p.ln.no_history")}</p>'
    rows = []
    for h in d["history"]:
        projs = ", ".join(f'{escape(p["name"])}{"" if p["mode"] == "new" else " (-c)"}' for p in h["projects"])
        other = ln._norm(h["root"]) != ln._norm(d["root"]) if d["root"] else True
        rows.append(
            f'<tr data-id="{h["id"]}"><td><b>{escape(h["label"])}</b><div class="k mono">{escape(h["name"])}'
            f'.code-workspace</div></td><td class="k">{_dt(h["last_ms"])}</td><td>{projs}'
            + (f'<div class="k bad">{e("p.ln.err.root_changed")}</div>' if other else "") + '</td><td class="row">'
            f'<button type="button" data-act="reopen">{e("p.ln.reopen")}</button>'
            f'<button type="button" data-act="add" title="{e("p.ln.add_tip")}">{e("p.ln.add")}</button>'
            f'<button type="button" data-act="rename">{e("p.ln.rename")}</button>'
            f'<button type="button" data-act="delete">{e("p.ln.delete")}</button></td></tr>')
    return (f'<table><thead><tr><th>{e("p.ln.h_launch")}</th><th>{e("p.ln.h_when")}</th><th>{e("p.ln.h_projects")}'
            f'</th><th></th></tr></thead><tbody>{"".join(rows)}</tbody></table>')


def _clean(lang: str) -> str:
    """Clean-up of workspace files no launch refers to (ADR-0016 addendum, 2026-12-18): a preview button; the list and
    the confirm button come from the preview POST, and the confirm sends back exactly the names shown."""
    e = lambda k, **kw: escape(t(k, lang, **kw))
    return (f'<div class="card" id="cleancard"><h2>{e("p.ln.h_clean")}</h2><p class="k">{e("p.ln.clean_k")}</p>'
            f'<div class="row"><button type="button" id="cleanprev">{e("p.ln.clean_preview")}</button></div>'
            f'<div id="clean"></div><div id="cmsg"></div></div>')


def _help(d: dict, lang: str) -> str:
    e = lambda k, **kw: escape(t(k, lang, **kw))
    code = (f'<p class="k ok">{e("p.ln.code_ok", path=d["code"][0])}</p>' if d["code"] else
            f'<p class="bad">{e("p.ln.err.code_missing")}</p>')
    x = d.get("ext") or {}
    if x.get("installed"):
        ext = f'<p class="k ok" id="ext">{e("p.ln.ext_ok", id=x["id"], version=x["version"] or "")}</p>'
    elif x.get("folder"):
        ext = f'<p class="bad" id="ext">{e("p.ln.ext_unregistered", path=x["folder"])}</p>'
    else:
        ext = f'<p class="k" id="ext">{e("p.ln.ext_missing")}</p>'
    on = bool(x.get("installed"))
    return (f'<div class="card"><h2>{e("p.ln.h_help")}</h2>{code}{ext}<ol class="help">'
            f'<li>{e("p.ln.help_trust")}</li><li>{e("p.ln.help_ext" if on else "p.ln.help_auto")}</li>'
            f'<li>{e("p.ln.help_add_ext" if on else "p.ln.help_add")}</li>'
            f'<li>{e("p.ln.help_reopen")}</li></ol></div>')


SCRIPT = r"""<script>
const $=s=>document.querySelector(s),msg=(s,ok,el)=>{const m=$(el||'#msg');m.textContent=s;m.className=ok?'ok':'err'};
async function post(path,body,el){
 const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Moni-Token':TOKEN},body:JSON.stringify(body)});
 const d=await r.json().catch(()=>({}));if(!r.ok){msg(T('p.ln.err.'+(d.error||'x'))+(d.error?'':' ('+r.status+')'),false,el);return null}return d}
const kb=n=>n>=1024?(n/1024).toFixed(1)+' KB':n+' B';
$('#cleanprev')&&($('#cleanprev').onclick=async()=>{const box=$('#clean');box.textContent='';msg('',true,'#cmsg');
 const d=await post('/api/launch/clean/preview',{},'#cmsg');if(!d)return;
 if(!d.files.length){msg(T('p.ln.clean_none'),true,'#cmsg');return}
 const tb=document.createElement('table'),hd=tb.createTHead().insertRow();
 [T('p.ln.clean_h_file'),T('p.ln.clean_h_mtime'),T('p.ln.clean_h_size')].forEach(s=>{const th=document.createElement('th');th.textContent=s;hd.appendChild(th)});
 const bd=tb.createTBody();d.files.forEach(f=>{const r=bd.insertRow();r.insertCell().textContent=f.name;r.cells[0].className='mono';
  r.insertCell().textContent=fmtDT(f.mtime_ms);r.insertCell().textContent=kb(f.size);r.cells[2].className='n'});
 const p=document.createElement('p');p.className='k';p.textContent=T('p.ln.clean_count',{n:d.files.length})+(d.files.length>=d.max?' '+T('p.ln.clean_more',{n:d.max}):'');
 const w=document.createElement('p');w.className='bad';w.textContent=T('p.ln.clean_warn');
 const b=document.createElement('button');b.type='button';b.className='pri';b.id='cleango';b.textContent=T('p.ln.clean_go',{n:d.files.length});
 b.onclick=async()=>{b.disabled=true;const r=await post('/api/launch/clean',{names:d.files.map(f=>f.name)},'#cmsg');b.disabled=false;if(!r)return;
  box.textContent='';msg(T('p.ln.clean_done',{n:r.deleted})+(r.refused.length?' '+T('p.ln.clean_refused',{n:r.refused.length}):''),!r.refused.length,'#cmsg')};
 box.append(tb,p,w,b)});
function picked(){return [...document.querySelectorAll('tr[data-name]')].filter(tr=>tr.querySelector('.pick').checked)
 .map(tr=>({name:tr.dataset.name,mode:tr.querySelector('.mode').value}))}
const after=d=>{const h=(d.added&&d.added.length?' '+T(d.ext?'p.ln.added_ext':'p.ln.added_hint',{names:d.added.join(', ')}):'')
 +(d.switched&&d.switched.length?' '+T('p.ln.switched',{names:d.switched.join(', ')}):'');
 msg(T('p.ln.opened')+h,true);setTimeout(()=>location.reload(),h?12000:1500)};
$('#saveroot')&&($('#saveroot').onclick=async()=>{const d=await post('/api/launch/root',{root:$('#root').value});if(d){msg(T('p.ln.root_saved'),true);setTimeout(()=>location.reload(),600)}});
$('#go')&&($('#go').onclick=async()=>{const p=picked();if(!p.length){msg(T('p.ln.pick_some'),false);return}
 const b={projects:p};if($('#label').value.trim())b.label=$('#label').value.trim();msg(T('p.ln.opening'),true);
 const d=await post('/api/launch/open',b);if(d)after(d)});
$('#showhidden')&&($('#showhidden').onchange=e=>document.querySelectorAll('tr[data-name]').forEach(tr=>{if(tr.dataset.name.startsWith('.'))tr.hidden=!e.target.checked}));
document.addEventListener('click',async ev=>{const b=ev.target.closest('button[data-act]');if(!b)return;
 const id=+b.closest('tr').dataset.id,a=b.dataset.act;let d;
 if(a==='reopen'){msg(T('p.ln.opening'),true);d=await post('/api/launch/reopen',{id});if(d)after(d);return}
 if(a==='add'){const p=picked();if(!p.length){msg(T('p.ln.pick_some'),false);return}msg(T('p.ln.opening'),true);
  d=await post('/api/launch/add',{id,projects:p});if(d)after(d);return}
 if(a==='rename'){const cur=b.closest('tr').querySelector('b').textContent,l=prompt(T('p.ln.rename_q'),cur);if(l==null||!l.trim())return;
  d=await post('/api/launch/rename',{id,label:l.trim()});if(d)location.reload();return}
 if(a==='delete'){if(!confirm(T('p.ln.delete_q')))return;d=await post('/api/launch/delete',{id});if(d)location.reload()}});
</script>"""


def render(d: dict, lang: str = "ko", token: str | None = None) -> str:
    e = lambda k, **kw: escape(t(k, lang, **kw))
    parts = [f'<h1>{e("p.ln.h1")}</h1><p class="sub">{e("p.ln.sub")}</p>',
             f'<div class="card"><h2>{e("p.ln.h_root")}</h2><div class="row"><input type="text" class="root mono" '
             f'id="root" value="{escape(d["root"])}" placeholder="E:/claude-dev/base" maxlength="260" '
             f'aria-label="{e("p.ln.h_root")}"><button type="button" id="saveroot">{e("p.ln.save")}</button></div>'
             f'<p class="k">{e("p.ln.root_k")}</p></div>',
             f'<div class="card"><h2>{e("p.ln.h_projects_pick")}</h2>{_projects(d, lang)}<div id="msg"></div></div>',
             f'<div class="card"><h2>{e("p.ln.h_history")}</h2>{_history(d, lang)}</div>', _clean(lang),
             _help(d, lang)]
    tok = f'<script>window.TOKEN={json.dumps(token or "")};</script>'
    return (head(t("p.title.launch", lang), CSS, lang) + "<body>" + shell_html("launch", "", lang)
            + "<main>" + "".join(parts) + "</main>" + tok + SCRIPT + "</body></html>")
