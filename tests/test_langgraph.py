"""issue #26 (ADR-0014): LangGraph graph registry, helper library, read-only board reader, pages and CLI."""
import hashlib
import json
import socket
import threading
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from typing import Annotated

import pytest

pytest.importorskip("langgraph")
from langgraph.checkpoint.sqlite import SqliteSaver  # noqa: E402

from moni_token import lg, lgpage, lgread, lgspec, mapserver  # noqa: E402
from moni_token.cli import main  # noqa: E402

SECRET = "SECRET-JD-TEXT"
KST = timezone(timedelta(hours=9))
WEEK = ["mon", "tue", "wed", "thu", "fri"]


def spec_for(db, gid="fund.weekly", project=None, session=None, deps=()):
    s = {"graph_id": gid, "title": "주간 흐름", "checkpoint_db": str(db), "thread": "date",
         "nodes": [{"id": "scan", "label": "나라장터 스캔", "days": ["mon"]},
                   {"id": "jobs", "label": "채용 공고", "days": ["mon", "thu"]},
                   {"id": "morning", "label": "아침 루틴", "kind": "human", "days": WEEK},
                   {"id": "close", "label": "마감 루틴", "days": WEEK}],
         "edges": [["scan", "jobs"], ["jobs", "morning"], ["morning", "close"]],
         "depends_on": list(deps),
         "resume_command": "uv run fund-pipeline resume {thread} {node}"}
    if project or session:
        s["owner"] = {k: v for k, v in (("project", project), ("session", session)) if v}
    return s


class Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 14, 9, 0, tzinfo=KST)

    def __call__(self):
        self.t += timedelta(minutes=1)
        return self.t


def build_week(db, monkeypatch):
    """A real LangGraph run history: Mon done + resumed + close failed, Tue waiting, Wed nothing."""
    clock = Clock()
    monkeypatch.setattr(lg, "_now", clock)
    calls = {"close": 0}

    class State(lg.BoardState, total=False):
        jd: str
        n: int

    def scan(s):
        return {"n": 3, lg.REASON: "새 공고 3건",
                "board": {"intruder": {"status": "done", "at": "2026-12-14T09:00:00+09:00", "reason": SECRET}}}

    def jobs(s):
        return {"jd": SECRET}

    def morning(s, answer):
        return {}

    def close(s):
        calls["close"] += 1
        raise lg.Fail("403 중단")

    spec = spec_for(db)
    with SqliteSaver.from_conn_string(str(db)) as saver:
        app = lg.build(spec, dict(scan=scan, jobs=jobs, morning=morning, close=close), State,
                       prompts={"morning": lambda s: "설문 1건 남음"}).compile(checkpointer=saver)
        r = lg.run(app, "2026-12-14", {"jd": SECRET})
        assert "__interrupt__" in r
        lg.resume(app, "2026-12-14", {"ok": True})
        clock.t = datetime(2026, 12, 15, 9, 0, tzinfo=KST)
        lg.run(app, "2026-12-15", {"jd": SECRET})
    assert calls["close"] == 1
    return spec


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MONI_TOKEN_HOME", str(h))
    return h


@pytest.fixture
def week(tmp_path, home, monkeypatch):
    proj = tmp_path / "fund_agent"
    proj.mkdir()
    db = proj / "checkpoints.sqlite"
    spec = build_week(db, monkeypatch)
    s, err, action = lgspec.register(spec, project=str(proj), session="sess-1")
    assert not err and action == "added"
    return dict(db=db, spec=s, project=proj)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns


TODAY = date(2026, 12, 17)   # Thursday


def test_weekly_table_from_a_real_checkpoint(week):
    d = lgpage.gather()
    assert d["boards"]["fund.weekly"]["state"] == "ok"
    tb = lgread.week_table(d["specs"][0], d["boards"]["fund.weekly"]["threads"], date(2026, 12, 14), TODAY)
    assert tb["days"] == ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]   # Mon-Fri only
    cell = {(r["day"], c["node"]): c for r in tb["rows"] for c in r["cells"]}
    assert cell["2026-12-14", "scan"]["state"] == "done" and cell["2026-12-14", "scan"]["reason"] == "새 공고 3건"
    assert cell["2026-12-14", "morning"]["state"] == "done"
    assert cell["2026-12-14", "close"] == dict(node="close", state="failed", at=cell["2026-12-14", "close"]["at"],
                                               reason="403 중단", thread="2026-12-14")
    assert cell["2026-12-15", "scan"]["state"] == "na" and cell["2026-12-15", "jobs"]["state"] == "na"
    assert cell["2026-12-15", "morning"]["state"] == "waiting" and cell["2026-12-15", "morning"]["reason"] == "설문 1건 남음"
    assert cell["2026-12-15", "close"]["state"] == "none"          # stopped before it: nothing recorded
    assert cell["2026-12-16", "morning"]["state"] == "none"        # no run on Wednesday
    assert cell["2026-12-17", "jobs"]["state"] == "scheduled" and cell["2026-12-17", "scan"]["state"] == "na"
    assert cell["2026-12-18", "close"]["state"] == "scheduled"
    html = lgpage.render_week(d, "ko", "2026-12-16", today=TODAY)
    assert "403 중단" in html and "설문 1건 남음" in html and "✅" in html and "⏸" in html and "❌" in html
    assert "🕒" in html and "기록 없음" in html and "나라장터 스캔" in html and "2026-12-14 – 2026-12-20" in html
    assert 'href="/lg?lang=ko" aria-current=page' in html                     # nav tab
    assert "intruder" not in html


def test_pending_one_line_and_json(week, capsys):
    assert main(["--lang", "ko", "lg", "pending", "--one-line"]) == 0
    assert capsys.readouterr().out == "⏸ 대기 1건\n"
    assert main(["--lang", "en", "lg", "pending", "--one-line"]) == 0
    assert capsys.readouterr().out == "⏸ 1 waiting\n"
    assert main(["lg", "pending", "--json"]) == 0
    items = json.loads(capsys.readouterr().out)
    assert items == [dict(graph="fund.weekly", thread="2026-12-15", node="morning", label="아침 루틴",
                          reason="설문 1건 남음", at=items[0]["at"],
                          resume_command="uv run fund-pipeline resume 2026-12-15 morning")]
    assert main(["lg", "pending", "--one-line", "--session", "other"]) == 0
    assert capsys.readouterr().out == ""                                   # nothing waits: the hook prints nothing
    assert main(["lg", "pending", "--json", "--project", str(week["project"])]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 1
    assert lg.pending(week["spec"])[0]["node"] == "morning"                # owner-side helper agrees


def test_personal_field_never_reaches_pages_or_cli(week, capsys):
    raw = week["db"].read_bytes()
    assert SECRET.encode() in raw            # the owner's state really holds it; it must never come out
    d = lgpage.gather()
    pages = [lgpage.render_week(d, lang, "2026-12-14", today=TODAY) for lang in ("ko", "en")]
    pages += [lgpage.render_graph(d, "ko", today=date(2026, 12, 15)), lgpage.render_pending(d, "ko")]
    for cmd in (["lg", "list"], ["lg", "list", "--json"], ["lg", "show", "fund.weekly"], ["lg", "pending"],
                ["lg", "pending", "--json"], ["lg", "pending", "--one-line"]):
        assert main(cmd) == 0
    out = capsys.readouterr().out
    for text in pages + [out, json.dumps(d["boards"], ensure_ascii=False)]:
        assert SECRET not in text and "intruder" not in text
    stored = "".join(p.read_text(encoding="utf-8") for p in lgspec.graphs_dir().iterdir())
    assert SECRET not in stored


def test_exception_message_is_not_the_reason(tmp_path, home, monkeypatch):
    db = tmp_path / "c.sqlite"
    spec = {"graph_id": "x.err", "checkpoint_db": str(db), "nodes": [{"id": "a"}, {"id": "b"}], "edges": [["a", "b"]]}

    def a(s):
        raise RuntimeError(SECRET)
    with SqliteSaver.from_conn_string(str(db)) as saver:
        app = lg.build(spec, dict(a=a, b=lambda s: {})).compile(checkpointer=saver)
        out = lg.run(app, "2026-12-14")
    assert out["board"]["a"]["status"] == "failed" and out["board"]["a"]["reason"] == "RuntimeError"
    assert "b" not in out["board"]                                         # a failed node ends the run
    long = lg.Fail("가" * 100)
    assert len(long.reason) == 40 and long.reason.endswith("…")


def test_checkpoint_is_opened_read_only(week, capsys):
    db = week["db"]
    for side in ("-wal", "-shm"):
        assert not db.with_name(db.name + side).exists()                   # the writer closed cleanly
    before = digest(db)
    d = lgpage.gather()
    lgpage.render_week(d, "en", today=TODAY)
    lgpage.render_graph(d, "en", today=TODAY)
    lgpage.render_pending(d, "en")
    assert main(["lg", "pending", "--json"]) == 0
    assert digest(db) == before
    assert sorted(p.name for p in db.parent.iterdir()) == ["checkpoints.sqlite"]   # no side files created


def test_read_only_through_an_existing_wal(week):
    """A writer still open (a -wal file next to the DB): read through it with mode=ro, the file stays the same."""
    import sqlite3
    db = week["db"]
    w = sqlite3.connect(db)
    w.execute("PRAGMA journal_mode=WAL")
    w.execute("CREATE TABLE IF NOT EXISTS other (x)")
    w.execute("INSERT INTO other VALUES (1)")
    w.commit()
    try:
        assert db.with_name(db.name + "-wal").exists()
        before = digest(db)
        r = lgread.read_boards(week["spec"])
        assert r["state"] == "ok" and len(r["threads"]) == 2
        assert digest(db) == before
    finally:
        w.close()


@pytest.fixture
def no_network(monkeypatch):
    def guard(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket, "socket", guard)
    monkeypatch.setattr(socket, "create_connection", guard)
    monkeypatch.setattr(socket, "getaddrinfo", guard)


def test_reader_pages_and_cli_work_offline(week, no_network, capsys):
    d = lgpage.gather()
    assert d["boards"]["fund.weekly"]["state"] == "ok"
    assert "403 중단" in lgpage.render_week(d, "ko", "2026-12-14", today=TODAY)
    assert lgpage.render_graph(d, "en") and "설문 1건 남음" in lgpage.render_pending(d, "ko")
    assert main(["--lang", "ko", "lg", "pending", "--one-line"]) == 0
    assert capsys.readouterr().out == "⏸ 대기 1건\n"


def test_registry_validation_errors(tmp_path, home):
    ok = spec_for(tmp_path / "c.sqlite")
    assert lgspec.validate(ok)[0] is not None

    def errs(**change):
        s = json.loads(json.dumps(ok))
        s.update(change)
        return " | ".join(lgspec.validate(s)[1])
    assert "graph_id" in errs(graph_id="../evil")
    assert "graph_id" in errs(graph_id="Fund")
    assert "duplicate scan" in errs(nodes=ok["nodes"] + [{"id": "scan"}])
    assert "unknown node nope" in errs(edges=[["scan", "nope"]])
    assert "cycle" in errs(edges=[["scan", "jobs"], ["jobs", "scan"]])
    assert "days" in errs(nodes=[{"id": "scan", "days": ["monday"]}], edges=[])
    assert "kind" in errs(nodes=[{"id": "scan", "kind": "llm"}], edges=[])
    assert "no '__'" in errs(nodes=[{"id": "a__wait"}], edges=[])
    assert "label" in errs(nodes=[{"id": "scan", "label": "x" * 41}], edges=[])
    assert "unknown field: secret" in errs(secret="x")
    assert "after" in errs(depends_on=[{"node": "scan", "after": "no-colon"}])
    assert "same graph" in errs(depends_on=[{"node": "scan", "after": "fund.weekly:jobs"}])
    assert "unknown node" in errs(depends_on=[{"node": "zzz", "after": "a.b:c"}])
    assert "placeholders" in errs(resume_command="run {thread} {secret}")
    assert "checkpoint_db" in errs(checkpoint_db="")
    assert "thread" in errs(thread="week")
    f = tmp_path / "bad.json"
    f.write_text(json.dumps({**ok, "edges": [["scan", "nope"]]}), encoding="utf-8")
    assert main(["lg", "register", str(f)]) == 2
    assert not lgspec.any_registered()


def test_register_list_show_unregister(tmp_path, home, monkeypatch, capsys):
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.chdir(proj)
    f = proj / "graph.json"
    f.write_text(json.dumps({**spec_for("data/cp.sqlite"), "owner": {}}, ensure_ascii=False), encoding="utf-8")
    assert main(["lg", "register", str(f), "--session", "abc-123"]) == 0
    s = lgspec.load("fund.weekly")
    assert lgspec.same_path(s["owner"]["project"], proj) and s["owner"]["session"] == "abc-123"
    assert lgspec.same_path(s["checkpoint_db"], proj / "data" / "cp.sqlite")   # relative to the owning project
    assert lgspec.spec_path("fund.weekly").is_file()
    other = tmp_path / "other"
    other.mkdir()
    assert main(["lg", "register", str(f), "--project", str(other)]) == 2      # another project's graph_id
    assert main(["lg", "register", str(f), "--project", str(other), "--force"]) == 0
    capsys.readouterr()
    assert main(["lg", "list"]) == 0 and "fund.weekly" in capsys.readouterr().out
    assert main(["lg", "show", "fund.weekly"]) == 0
    assert json.loads(capsys.readouterr().out)["graph_id"] == "fund.weekly"
    assert main(["lg", "unregister", "fund.weekly"]) == 0 and not lgspec.any_registered()
    assert main(["lg", "show", "fund.weekly"]) == 1 and main(["lg", "unregister", "../x"]) == 2


def test_global_view_cross_graph_edges_and_filters(week, tmp_path, monkeypatch):
    other = tmp_path / "jobs_agent"
    other.mkdir()
    jobs = {"graph_id": "jobs.daily", "title": "채용 수집", "checkpoint_db": str(other / "none.sqlite"),
            "nodes": [{"id": "fetch", "label": "수집"}, {"id": "check", "label": "검토", "kind": "judge"}],
            "edges": [["fetch", "check"]]}
    assert lgspec.register(jobs, project=str(other), session="sess-2")[0]
    dep = spec_for(week["db"], deps=[{"node": "morning", "after": "jobs.daily:check"},
                                     {"node": "close", "after": "ghost.graph:x"}])
    assert lgspec.register(dep, project=str(week["project"]), session="sess-1")[0]
    d = lgpage.gather()
    m = lgpage.graph_model(d, date(2026, 12, 15))
    cross = [e for e in m["edges"] if e["cross"]]
    assert {(e["a"], e["b"]) for e in cross} == {("jobs.daily:check", "fund.weekly:morning"),
                                                 ("ghost.graph:x", "fund.weekly:close")}
    assert m["boxes"]["ghost.graph:x"]["ghost"] == "missing"
    assert m["boxes"]["fund.weekly:morning"]["state"] == "waiting"           # today's run (Tue) waits there
    assert m["boxes"]["jobs.daily:check"]["state"] == "scheduled"            # no checkpoint file yet
    html = lgpage.render_graph(d, "ko", today=date(2026, 12, 15))
    assert html.count('class="cross"') == 2 and "<svg" in html and "<script" not in html.split("<main>")[1]
    assert "⏸ 대기" in html and "미등록" in html and "채용 수집" in html
    # project filter: the other graph becomes an "outside this view" box, its edge stays
    f = lgpage.gather(project=str(week["project"]))
    assert [s["graph_id"] for s in f["shown"]] == ["fund.weekly"]
    fm = lgpage.graph_model(f, date(2026, 12, 15))
    assert fm["boxes"]["jobs.daily:check"]["ghost"] == "hidden"
    assert "필터 밖" in lgpage.render_graph(f, "ko", today=date(2026, 12, 15))
    # session filter on the weekly page and the pending list
    s2 = lgpage.gather(session="sess-2")
    wk = lgpage.render_week(s2, "ko", today=TODAY)
    assert "채용 수집" in wk and "주간 흐름" not in wk
    assert "설문 1건 남음" not in lgpage.render_pending(s2, "ko")
    assert "설문 1건 남음" in lgpage.render_pending(lgpage.gather(session="sess-1"), "ko")
    main_part = lgpage.render_week(lgpage.gather(session="nobody"), "en").split("<main>")[1]
    assert "No registered graph matches" in main_part and "<table" not in main_part


def test_page_without_langgraph_installed(week, monkeypatch):
    monkeypatch.setattr(lgread, "decoder", lambda: None)
    d = lgpage.gather()
    assert d["boards"]["fund.weekly"]["state"] == "no_lib"
    html = lgpage.render_week(d, "en", today=TODAY)
    assert "not installed" in html and "🕒" in html                         # the schedule is still shown
    assert lgread.pending(d["specs"], d["boards"]) == []


def test_empty_registry_page_explains_how_to_register(home):
    html = lgpage.render_week(lgpage.gather(), "en")
    assert "No graph is registered yet" in html and "moni-token lg register" in html


def test_resume_command_text_is_never_run_and_bad_threads_are_masked():
    s = lgspec.validate(spec_for("x.sqlite"))[0]
    assert lgspec.fill_command(s, "2026-12-15", "morning") == "uv run fund-pipeline resume 2026-12-15 morning"
    assert lgspec.fill_command(s, "a; rm -rf /", "morning") == "uv run fund-pipeline resume <thread> morning"
    from pathlib import Path
    src = Path(lgspec.__file__).parent
    for name in ("lgspec.py", "lgread.py", "lgpage.py", "lg.py"):
        text = (src / name).read_text(encoding="utf-8")
        assert "subprocess" not in text and "os.system" not in text and "langchain_" not in text, name
    for name in ("lgspec.py", "lgread.py", "lgpage.py"):                   # the reader side never imports langgraph
        assert "import langgraph" not in (src / name).read_text(encoding="utf-8")
        assert "from langgraph" not in (src / name).read_text(encoding="utf-8")


def test_board_cleaning_drops_everything_unknown():
    b = {"scan": {"status": "done", "at": "2026-12-14T09:00:00+09:00", "reason": "x" * 90, "jd": SECRET},
         "jobs": {"status": "exploded", "reason": "y"}, "nope": {"status": "done"}, 3: {"status": "done"},
         "close": "not a dict"}
    out = lgread.clean_board(b, {"scan", "jobs", "close"})
    assert list(out) == ["scan"] and set(out["scan"]) == {"status", "at", "reason"} and len(out["scan"]["reason"]) == 40


# ---- issue #27: id-threaded graphs (sea-game's roadmap / task pattern) ----------------------------------------------

ROAD_CMD = "uv run pipeline.py roadmap resume {node} --answer \"<json>\""
TASK_CMD = "uv run pipeline.py task resume {thread} {node} --answer \"<json>\""


def road_spec(db):
    """sea-game's roadmap shape: one `main` thread, a rule node, then human stages; m2 and m3 branch and merge."""
    return {"graph_id": "sea.roadmap", "title": "개발 단계", "checkpoint_db": str(db), "thread": "id",
            "nodes": [{"id": "foundation", "label": "토대"}, {"id": "m0_criteria", "label": "M0 기준", "kind": "human"},
                      {"id": "m1_force", "label": "M1", "kind": "human"}, {"id": "m2_wealth", "label": "M2", "kind": "human"},
                      {"id": "m3_influence", "label": "M3", "kind": "human"},
                      {"id": "m4_events", "label": "M4", "kind": "human"}],
            "edges": [["foundation", "m0_criteria"], ["m0_criteria", "m1_force"], ["m1_force", "m2_wealth"],
                      ["m1_force", "m3_influence"], ["m2_wealth", "m4_events"], ["m3_influence", "m4_events"]],
            "resume_command": ROAD_CMD}


def task_spec(db):
    """sea-game's task shape: one thread per task id, in the SAME checkpoint file as the roadmap."""
    return {"graph_id": "sea.task", "title": "작업 한 건", "checkpoint_db": str(db), "thread": "id",
            "nodes": [{"id": "stage_check", "label": "단계 확인"}, {"id": "brief", "label": "발주서", "kind": "judge"},
                      {"id": "approve", "label": "승인", "kind": "human"}, {"id": "close", "label": "기록"}],
            "edges": [["stage_check", "brief"], ["brief", "approve"], ["approve", "close"]],
            "depends_on": [{"node": "stage_check", "after": "sea.roadmap:foundation"}],
            "resume_command": TASK_CMD}


class SeaState(lg.BoardState, total=False):
    thread: str
    title: str
    jd: str                                     # the owner's personal data: must never come out
    results: Annotated[dict, lg.merge_board]    # parallel nodes write in the same step: dict-merge reducer
    answers: Annotated[dict, lg.merge_board]


def _unwrap(w):
    return w.get("answer") if isinstance(w, dict) and "answer" in w else w


def _human(nid):
    def fn(state, wrapped):
        return {"answers": {nid: _unwrap(wrapped)}, lg.REASON: "승인"}
    return fn


def road_app(saver, db):
    nodes = {n["id"]: _human(n["id"]) for n in road_spec(db)["nodes"] if n.get("kind") == "human"}
    nodes["foundation"] = lambda s: {"results": {"foundation": {"jd": SECRET}}, lg.REASON: "완료"}
    return lg.build(road_spec(db), nodes, SeaState).compile(checkpointer=saver)


def task_app(saver, db):
    nodes = dict(stage_check=lambda s: {"results": {"stage_check": {"ok": True}}, lg.REASON: "M0 확인"},
                 brief=_human("brief"), approve=_human("approve"),
                 close=lambda s: {"results": {"close": {"line": SECRET}}, lg.REASON: "기록"})
    return lg.build(task_spec(db), nodes, SeaState,
                    prompts={"approve": lambda s: "사용자 승인: " + s.get("title", "")}).compile(checkpointer=saver)


def resume_node(app, thread, node, answer):
    """sea-game's runner: always {interrupt_id: {"answer": ...}}, because waits run in parallel."""
    snap = app.get_state(lg.config(thread))
    task = next(t for t in snap.tasks if t.interrupts and t.name == node)
    lg.resume(app, thread, {task.interrupts[0].id: {"answer": answer}})


def statuses(r, thread):
    th = next(t for t in r["threads"] if t["thread"] == thread)
    return {k: v["status"] for k, v in th["board"].items()}


def test_parallel_waits_resume_by_interrupt_id_and_merge_board(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(lg, "_now", clock)
    db = tmp_path / "cp.sqlite"
    spec = lgspec.validate(road_spec(db))[0]
    with SqliteSaver.from_conn_string(str(db)) as saver:
        app = road_app(saver, db)
        lg.run(app, "main", {"thread": "main", "results": {}, "answers": {}})
        assert statuses(lgread.read_boards(spec), "main") == {"foundation": "done", "m0_criteria": "waiting"}
        resume_node(app, "main", "m0_criteria", {"approved": True})
        resume_node(app, "main", "m1_force", {"approved": True})
        r = lgread.read_boards(spec)
        assert statuses(r, "main") == {"foundation": "done", "m0_criteria": "done", "m1_force": "done",
                                       "m2_wealth": "waiting", "m3_influence": "waiting"}       # two waits in parallel
        assert [x["node"] for x in lgread.pending([spec], {spec["graph_id"]: r})] == ["m2_wealth", "m3_influence"]
        # resume only one of the parallel waits: LangGraph keeps its update as a pending write (no new checkpoint)
        resume_node(app, "main", "m2_wealth", {"approved": True, "note": "x"})
        snap = app.get_state(lg.config("main"))
        assert [t.name for t in snap.tasks if t.interrupts] == ["m3_influence"]
        assert snap.values["board"]["m2_wealth"]["status"] == "done"
        r = lgread.read_boards(spec)
        assert statuses(r, "main")["m2_wealth"] == "done" and statuses(r, "main")["m3_influence"] == "waiting"
        assert [x["node"] for x in lgread.pending([spec], {spec["graph_id"]: r})] == ["m3_influence"]
        # the other one: the merge node (defer) waits next, answers of both branches merged by the reducer
        resume_node(app, "main", "m3_influence", {"approved": True})
        r = lgread.read_boards(spec)
        assert statuses(r, "main")["m3_influence"] == "done" and statuses(r, "main")["m4_events"] == "waiting"
        assert set(app.get_state(lg.config("main")).values["answers"]) == {
            "m0_criteria", "m1_force", "m2_wealth", "m3_influence"}
    rows = lgread.thread_rows(spec, r["threads"])
    assert [x["thread"] for x in rows["active"]] == ["main"] and rows["active"][0]["state"] == "waiting"
    assert SECRET not in json.dumps(r, ensure_ascii=False)


@pytest.fixture
def sea(tmp_path, home, monkeypatch):
    """Roadmap `main` waits since 2026-11-16 (weeks ago); then task threads in the same file, all newer."""
    clock = Clock()
    clock.t = datetime(2026, 11, 16, 9, 0, tzinfo=KST)
    monkeypatch.setattr(lg, "_now", clock)
    proj = tmp_path / "sea-game"
    proj.mkdir()
    db = proj / "checkpoints.sqlite"
    with SqliteSaver.from_conn_string(str(db)) as saver:
        lg.run(road_app(saver, db), "main", {"thread": "main", "results": {}, "answers": {}})
        clock.t = datetime(2026, 12, 14, 9, 0, tzinfo=KST)
        tapp = task_app(saver, db)
        done = [f"2026-12-14-t{i}" for i in range(6)]
        for th in done:                                               # six finished tasks
            lg.run(tapp, th, {"thread": th, "title": "loop", "jd": SECRET, "results": {}, "answers": {}})
            resume_node(tapp, th, "brief", {"brief": "b.md"})
            resume_node(tapp, th, "approve", {"approved": True})
        lg.run(tapp, "2026-12-15-wait", {"thread": "x", "title": "loop", "jd": SECRET, "results": {}, "answers": {}})
        resume_node(tapp, "2026-12-15-wait", "brief", {"brief": "b.md"})      # waits at approve
        lg.run(tapp, "2026-12-15-new", {"thread": "x", "title": "loop", "jd": SECRET, "results": {}, "answers": {}})  # waits at brief
    for s in (road_spec(db), task_spec(db)):
        assert lgspec.register(s, project=str(proj), session="sea-1")[0]
    return dict(db=db, project=proj, done=done)


def test_long_lived_wait_survives_the_read_limit(sea, monkeypatch, capsys):
    monkeypatch.setattr(lgread, "MAX_THREADS", 3)        # 8 task threads are newer than roadmap `main`
    d = lgpage.gather()
    road = d["boards"]["sea.roadmap"]
    assert road["total"] == 9 and [t["thread"] for t in road["threads"]] == ["main"]   # task threads dropped here
    assert statuses(road, "main") == {"foundation": "done", "m0_criteria": "waiting"}
    task = d["boards"]["sea.task"]
    kept = [t["thread"] for t in task["threads"]]
    assert "main" not in kept and {"2026-12-15-wait", "2026-12-15-new"} <= set(kept)
    assert task["omitted"] == 5 and len(kept) == 3                     # 3 newest (2 waiting + 1 done), 5 old done cut
    # the wait recorded on 2026-11-16 is shown weeks later: thread view, pending page, CLI
    html = lgpage.render_week(d, "ko", today=date(2026, 12, 17))
    main_part = html.split("<main>")[1]
    assert "M0 기준" in main_part and "11-16 09:" in main_part and "진행 중 1개" in main_part
    assert "최근 3개보다 오래된 완료 스레드 5개" in main_part and SECRET not in html
    assert "M0 기준" in lgpage.render_pending(d, "ko")
    assert main(["--lang", "en", "lg", "pending", "--one-line"]) == 0
    assert capsys.readouterr().out == "⏸ 3 waiting\n"
    assert main(["lg", "pending", "--json"]) == 0
    items = json.loads(capsys.readouterr().out)
    assert [(x["graph"], x["thread"], x["node"]) for x in items] == [
        ("sea.roadmap", "main", "m0_criteria"), ("sea.task", "2026-12-15-wait", "approve"),
        ("sea.task", "2026-12-15-new", "brief")]
    assert items[0]["resume_command"] == ROAD_CMD.format(node="m0_criteria")
    assert items[1]["resume_command"] == TASK_CMD.format(thread="2026-12-15-wait", node="approve")
    assert SECRET not in json.dumps(items, ensure_ascii=False)
    # with a cap above the thread count every task thread is read
    assert len(lgread.read_boards(lgspec.load("sea.task"), max_threads=400)["threads"]) == 8


def test_thread_rows_view_active_first_done_limited(sea, monkeypatch):
    monkeypatch.setattr(lgread, "DONE_LIMIT", 2)
    d = lgpage.gather()
    s = next(x for x in d["specs"] if x["graph_id"] == "sea.task")
    tr = lgread.thread_rows(s, d["boards"]["sea.task"]["threads"])
    assert [r["thread"] for r in tr["active"]] == ["2026-12-15-new", "2026-12-15-wait"]
    assert tr["done_total"] == 6 and len(tr["done"]) == 2 and tr["done_hidden"] == 4
    wait = {c["node"]: c["state"] for c in tr["active"][1]["cells"]}
    assert wait == {"stage_check": "done", "brief": "done", "approve": "waiting", "close": "scheduled"}
    assert {c["state"] for c in tr["done"][0]["cells"]} == {"done"}
    html = lgpage.render_week(d, "ko", today=date(2026, 12, 17))
    assert "완료 6개 중 최근 2개" in html and "all=sea.task" in html and "모두 보기" in html
    assert "2026-12-15-wait" in html and "사용자 승인: " in html
    assert html.count("<b>2026-12-14 – 2026-12-20</b>") == 0          # no week navigation for id graphs only
    full = lgpage.render_week(d, "ko", today=date(2026, 12, 17), all_="sea.task")
    assert all(th in full for th in sea["done"]) and "최근 2개만 보기" in full
    # date-thread graphs on the same page keep their weekly table
    assert lgread.thread_rows(s, [])["active"] == []


def test_global_graph_colours_id_threads_by_active_threads(sea):
    d = lgpage.gather()
    m = lgpage.graph_model(d, date(2026, 12, 17))
    b = m["boxes"]
    assert b["sea.roadmap:foundation"]["state"] == "done"
    assert b["sea.roadmap:m0_criteria"]["state"] == "waiting" and b["sea.roadmap:m1_force"]["state"] == "scheduled"
    assert b["sea.task:brief"]["state"] == "waiting" and b["sea.task:brief"]["count"] == 1
    assert b["sea.task:approve"]["state"] == "waiting"
    assert b["sea.task:stage_check"]["state"] == "done"             # newest thread's record
    assert b["sea.task:close"]["state"] == "scheduled"              # newest thread has not reached it
    assert {(e["a"], e["b"]) for e in m["edges"] if e["cross"]} == {("sea.roadmap:foundation", "sea.task:stage_check")}
    html = lgpage.render_graph(d, "ko", today=date(2026, 12, 17))
    assert "진행 중 스레드 2개" in html and "진행 중 스레드 1개" in html and "스레드 id 그래프의 색" in html
    assert "11-16 09:" in html and SECRET not in html


def test_id_colour_counts_parallel_threads():
    s = lgspec.validate(task_spec("x.sqlite"))[0]
    at = "2026-12-14T09:00:00+09:00"
    w = lambda: dict(status="waiting", at=at, reason="")
    threads = [dict(thread="a", board={"stage_check": dict(status="done", at=at, reason=""), "brief": w()}),
               dict(thread="b", board={"stage_check": dict(status="failed", at=at, reason="x"), "brief": w()}),
               dict(thread="c", board={})]
    cur = lgread.id_current(s, threads)
    assert cur["brief"] == dict(state="waiting", at=at, reason="", count=2)
    assert cur["stage_check"]["state"] == "failed" and cur["stage_check"]["count"] == 1


def test_real_checkpoint_shape_is_read_only(sea):
    db = sea["db"]
    before = digest(db)
    d = lgpage.gather()
    lgpage.render_week(d, "en")
    lgpage.render_graph(d, "en")
    lgpage.render_pending(d, "en")
    assert digest(db) == before and sorted(p.name for p in db.parent.iterdir()) == ["checkpoints.sqlite"]


@pytest.fixture
def server(tmp_path, home):
    from moni_token.db import connect
    db = tmp_path / "usage.db"
    connect(db).close()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), mapserver.make_handler(db, tmp_path / "projects", "ko"))
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield srv.server_address[1]
    srv.shutdown()


def get(port, path):
    c = HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
    r = c.getresponse()
    return r.status, r.read().decode("utf-8")


def test_server_routes(week, server):
    for path in ("/lg", "/lg?week=2026-12-14", "/lg/graph", "/lg/pending", "/lg?session=sess-1&project=x",
                 "/lg?week=not-a-date"):
        st, html = get(server, path)
        assert st == 200 and SECRET not in html, path
    assert "설문 1건 남음" in get(server, "/lg/pending")[1]
    assert 'href="/lg?lang=ko"' in get(server, "/accuracy")[1]                # nav link once a graph is registered
