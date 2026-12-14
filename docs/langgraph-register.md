# How a Claude session registers a LangGraph graph with moni_token

Issue: https://github.com/reddol18/moni_token/issues/26 · Decision: [ADR-0014](adr/0014-langgraph-board.md)

moni_token shows graphs that **your own project runs**. It never runs a graph, never imports your node code, never
executes the resume command and never calls an LLM or the network. Judgement happens in an interactive Claude Code
session: the graph stops at `interrupt()`, the session reads the pending list, decides, and runs your project's
resume command.

## 1. Write a spec (JSON)

Example: [`docs/langgraph/example-graph.json`](langgraph/example-graph.json).

| Field | Required | Meaning |
|---|---|---|
| `graph_id` | yes | lowercase letters, digits, `.` `_` `-` (1-64, no `..`); also the registry file name |
| `title` | no | up to 80 characters (default: `graph_id`) |
| `owner` | no | `{"project": "<folder>", "session": "<Claude Code session id>"}`; both optional |
| `checkpoint_db` | yes | your LangGraph SQLite checkpoint file; a relative path is taken from the owning project folder |
| `thread` | no | `"date"` (default: each run's `thread_id` is its date, `YYYY-MM-DD`) or `"id"` (any thread id, e.g. one long-lived `main` or one per task: shown as thread rows, threads in progress first; several id graphs may share one checkpoint file) |
| `nodes` | yes | 1-40 of `{"id", "label" (<= 40), "kind": "rule"\|"judge"\|"human", "days": ["mon", ...]}`; no `days` = every day; ids may not contain `__` |
| `edges` | no | `[from, to]` pairs inside this graph; no cycles (keep loops inside a node) |
| `depends_on` | no | `{"node": "<this graph's node>", "after": "<other graph_id>:<node>"}`: cross-graph links for the global view |
| `resume_command` | no | one line, display only; `{thread}`, `{node}`, `{graph}` are filled in on the pending list |

Unknown fields are rejected, so free text cannot slip in.

## 2. Register it

```powershell
moni-token lg register path\to\graph.json --session <your session id>
moni-token lg list
moni-token lg show <graph_id>
moni-token lg unregister <graph_id>     # your checkpoints are untouched
```

The owning project is `--project`, else `owner.project` in the spec, else the folder you ran the command in. A
`graph_id` registered by another project is only replaced with `--force`. Specs are kept in
`~/.moni_token/langgraph/graphs/<graph_id>.json` (`MONI_TOKEN_HOME` moves it).

## 3. Build the graph in your project with `moni_token.lg`

```powershell
uv add "moni-token[langgraph] @ file:///E:/claude-dev/base/moni_token"
```

```python
from langgraph.checkpoint.sqlite import SqliteSaver
from moni_token import lg

class State(lg.BoardState, total=False):   # the agreed `board` channel comes from BoardState
    jobs: list                               # your own data: moni_token never reads it

def jobs(state):                             # rule node: return a state update
    found = ...
    return {"jobs": found, lg.REASON: f"{len(found)} new"}   # optional short reason (<= 40 chars)

def review(state, answer):                   # judge / human node: `answer` is what the session resumed with
    return {"picked": answer}

def close(state):
    raise lg.Fail("HTTP 403, stopped")       # shown as failed with this reason; the run ends here

with SqliteSaver.from_conn_string("data/langgraph/checkpoints.sqlite") as saver:
    app = lg.build("graph.json", {"jobs": jobs, "review": review, "morning": ..., "close": close}, State,
                   prompts={"review": lambda s: f"{len(s['jobs'])} postings to check"}).compile(checkpointer=saver)
    lg.run(app, "2026-12-17")                    # stops at review: the board says waiting
    lg.resume(app, "2026-12-17", {"ok": [1, 3]}) # your resume command calls this with the session's decision
    print(lg.pending("graph.json"))              # what moni_token's pending list shows for this graph
```

What the wrappers write into `board` (and the only thing moni_token reads):
`{node_id: {"status": "done"|"waiting"|"failed"|"running", "at": ISO time, "reason": <= 40 chars}}`.

- A node that raises `lg.Fail(reason)` is failed with that reason. Any other exception is failed with **only the
  exception's class name**: messages can quote your data.
- A judge / human node first marks itself waiting (reason from `prompts[node](state)`, else its label), then calls
  `interrupt({"reason": ...})`.
- A node whose `days` exclude the run's day passes through without a board entry. A failed node ends the run.

## 4. Look at it

- `http://127.0.0.1:4990/lg`: weekly table per graph (`?week=YYYY-MM-DD`, `?project=`, `?session=`).
- `/lg/graph`: all graphs as boxes, cross-graph dependencies as dashed arrows, coloured by today's run.
- `/lg/pending`: every waiting node with your resume command to copy.
- SessionStart hook: `moni-token lg pending --one-line` prints `⏸ 대기 N건` (`⏸ N waiting` in English) and nothing
  when nothing waits; `--json` gives graph, thread, node, label, reason, at and resume_command.
