# moni_token

**English** · [한국어](README.ko.md)

**moni_token is a local usage monitor for Claude Code that never calls an LLM, so it spends zero tokens.** It reads
Claude Code's own logs on your PC. It shows your 5-hour and weekly limit % against a baseline of your usual range, and
it explains every spike with rule-based causes (which session, which pattern, how much you could have saved). A live
agent map shows where the main session and its subagents are working in your source tree. Each running subagent gets
a progress forecast, and the tool scores how accurate those forecasts turn out to be. Nothing leaves your machine.

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/) (more under [Install](#install)).

As a Claude Code plugin, inside Claude Code:

```text
/plugin marketplace add reddol18/moni_token
/plugin install moni-token@moni-token
/moni-token:install-task      # collect every 2 minutes, and serve the pages at logon
/moni-token:statusline        # optional: record the real limit % from the status line
/moni-token:usage             # or /moni-token:map
```

Or from a clone:

```powershell
git clone https://github.com/reddol18/moni_token.git; cd moni_token; uv sync
uv run moni-token collect     # read existing Claude Code logs into ~/.moni_token/usage.db
uv run moni-token map         # usage page, agent map and forecast accuracy at http://127.0.0.1:4990/
```

The UI is in English or Korean. Pick one with `?lang=en|ko` on a page, `--lang` on the CLI or `lang = "en"` in
`~/.moni_token/config.toml`; otherwise the OS locale decides. The page header also has a toggle
(see [Adding a language](#adding-a-language)).

---

> "I only did a little work, so why did 5% of my Claude limit disappear in 50 minutes?"

moni_token reads Claude Code's local logs and answers that question. When your limit usage jumps, it tells you
**which session** caused it, **which pattern** was behind it (a long conversation calling tools over and over, a big
session resumed after a long break, several sessions running in parallel, …) and **how much you could have saved**
by doing it differently.

It does three things:

1. **Explains spikes** — a static dashboard of limit % over time with every spike, its cause and the saving
   (refreshed every 2 minutes, with a desktop notification).
2. **Warns while it happens** — a short `⚠ +4.0%p · cause` segment on Claude Code's status line, also in front of
   [claude-hud](https://github.com/jarrodwatts/claude-hud) if you use it.
3. **Shows where agents are working** — a live map of the main session and its subagents on the project's real
   source tree, the UI they touch (HTML pages, web routes, desktop windows) and the features of a contract document.

Principles:

- **No LLM calls.** A tool meant to save tokens should not spend them. Every judgement is a fixed rule, and every
  sentence comes from a template.
- **Nothing leaves your PC.** No network access. The dashboard is a static HTML file; the agent map is served on
  127.0.0.1 only. The one exception is opt-in and off by default: [AWS cost in the status line](#optional-aws-cost-in-the-status-line)
  reads your own AWS bill through free, read-only AWS CLI calls and sends no local data ([ADR-0008](docs/adr/0008-aws-cost-free-apis.md)).
- **No conversation text is stored.** Only numbers (tokens, times, call counts) and metadata (session id, project
  folder name, model, tool names, sizes, and the project-relative path a tool worked on — [ADR-0004](docs/adr/0004-agent-map-paths-and-server.md)).
- **Logs are read-only.** It never changes or deletes Claude Code's files.

![moni_token dashboard](docs/img/dashboard.png)

<sub>Screenshot from synthetic demo data (`scripts/demo_report.py --lang en`).
Dark theme: [docs/img/dashboard-dark.png](docs/img/dashboard-dark.png) — it follows the OS setting, or the ◐ button.</sub>

Charts are drawn with [uPlot](https://github.com/leeoniya/uPlot), bundled in the repo: drag to zoom, double-click to
reset, the cursor is shared between the 5-hour and weekly charts, and clicking a red spike band opens that spike.

## What it shows

| Section | What you learn |
|---|---|
| Tiles at the top | Current 5-hour and weekly limit usage in %, when they reset, and spikes in the last 24 hours |
| Savings summary | How many %p you could have saved this week, per cause, with the alternative (e.g. "start a new session") |
| Large chunks | How often raw tool output (whole files, long command output) was sent instead of a conclusion, and what carrying it in the context cost, per project |
| Limit charts | Limit % over time. Solid line = measured (from Claude Code's status line), dashed line = estimated from the logs. Red bands are spikes |
| Spike list | Each spike with its cause. Click a row for the per-project share, the evidence numbers and a timeline of the calls |

![Spike detail](docs/img/event-detail.png)

### Causes it recognises

| Cause | How it is detected | Typical advice |
|---|---|---|
| Long conversation × many calls | Each call re-reads a large cached context, and there are many calls in the window | `/compact`, or continue in a new session; bundle repetitive steps into a script |
| Resumed after idle (cache expired) | The first call after a gap longer than the cache TTL writes the whole context to the cache again | Don't resume a large session after a long break; start a new one |
| Parallel sessions / subagents | Several sessions or sidechains are active in the same window | Run fewer at once, or one after another |
| Cache miss | Cache writes surge in the middle of a session | Avoid switching model or settings mid-task |
| Large input | Context jumps right after reading an image or a big file | Read only the part you need; pass raw content as a file |
| Web research | Many WebSearch / WebFetch calls | Narrow the research and keep only summaries |
| Output burst | Output tokens take an unusual share | Have long results written to a file; limit output length |

The cause and its numbers are facts from the logs; the interpretation is labelled as an estimate.

### Add-ons (optional, off by default)

The core reads local logs only. The add-ons below run only when you turn them on (the LangGraph board: once you register a graph), read only, and send no local data anywhere.

| Add-on | Where it shows | What it does |
|---|---|---|
| [AWS cost](#optional-aws-cost-in-the-status-line) | status line, a card on the usage page | Month-to-date estimated charges and the forecast. Uses only three free AWS CLI calls; paid APIs are refused in code |
| [GitHub traffic](#optional-github-traffic) | a separate `/github` page | Daily views and clones, top referrers and paths, stars and forks of your public repos (private ones optional), stored once a day in Mnemento so the history outlives GitHub's 14-day window |
| [Prompt log](#optional-prompt-log) | a separate `/prompts` page, `prompts` CLI | Your own prompts and Claude Code's session titles, compaction summaries and PR links, stored locally (append-only, secrets masked) with tokens and tool calls up to the next prompt; search, filters, charts |
| [LangGraph board](#optional-langgraph-board) | `/lg` pages, `lg pending` CLI | Weekly status table, global graph and pending list for LangGraph graphs your own projects run. Reads only an agreed `board` channel from their SQLite checkpoints, read-only; never runs a graph. Shown once a graph is registered |

## How it differs from existing tools

**Usage and cost tools**

| Tool | What it does well | What moni_token adds |
|---|---|---|
| [ccusage](https://github.com/ryoppippi/ccusage) | Token and cost totals per day, session and 5-hour block | Explains *why* a period was expensive and records it as an incident |
| [Claude Code Usage Monitor](https://github.com/Maciek-roboblog/Claude-Code-Usage-Monitor) | Live terminal dashboard, burn rate, limit predictions | Attributes a spike to a session and a pattern, with a counterfactual saving |
| ccflare | Local web UI with token, cost and speed charts | Incident list with causes and per-call timelines |
| [claude-hud](https://github.com/jarrodwatts/claude-hud) | Status line: context, limits, active tools, running agents, todos | Spike warning with its cause in front of claude-hud's line (moni_token wraps it rather than re-implementing it) |
| [agents-observe](https://github.com/simple10/agents-observe) | Hook events into a local web UI: subagent tree, timeline, per-agent tokens | Positions on the source tree / UI pages / contract features; reads past sessions from the logs; no Docker, no prompt or file text stored |

**Progress and time-left tools** (as described on each tool's own page, checked 2026-11-13; "not stated" means the
page does not say, not "no")

| Tool | Shows | How progress / time is estimated | Model calls | Tracks own accuracy | 5-hour / weekly limit | Runs as |
|---|---|---|---|---|---|---|
| Claude Code built-in subagent progress summaries | Short status text on each running subagent's row | Written by a model from the subagent's work | Yes: the changelog calls them "requests"; cost is reported by users, not documented | No | No | Built in; off with `CLAUDE_CODE_DISABLE_AGENT_PROGRESS_SUMMARIES=1` |
| [claude-time-left](https://github.com/DJsluxx/claude-time-left) | Subagents, long tool calls, current turn: elapsed, time left, bar | Median of the last 20 runs of the same kind (`agent:Explore`, `tool:Bash`); built-in default marked `(guess)` | Not stated | No (shows "over by …") | Not mentioned | Plugin pane beside the chat |
| [claude-time-estimate](https://github.com/TomerBenShimol/claude-time-estimate) | Countdown above the prompt; background agents with `sub-agents 2/5` | Task list: average time per completed task × open tasks; else median of past responses longer than the current one (≥5 needed) | None described; no network calls | No ("a rough guide") | Not mentioned | Mod band above the prompt |
| [claude-code-progress-board](https://github.com/ewxgwy1987/claude-code-progress-board) | Goal, tasks, subagents, workflows, tool activity, each with bar and time left | Median of the last 30 durations of the same kind; % = elapsed / estimate, capped until done | Timers: none. One small Haiku call (≤120 output tokens) to name an untitled workflow agent | No (flags "over estimate") | Not mentioned (points to a separate meter) | Mod pane (terminal and desktop) |
| [progress-hud](https://github.com/jandro-es/progress-hud) | Subagents, tasks, shells, totals: ETA, cost, burn rate, context, rate-limit windows | Durations learned across sessions; time-based bars; task done/total | Not stated; cost priced from token counts | Not stated | Shows rate-limit windows | Mod pane + one-line status line |
| [task-progress-bar](https://github.com/PRAFULREDDYM/task-progress-bar) | Task completion %, done / in progress / pending, time left | Task files; EMA (α 0.3) of intervals between completions × tasks left | None ("no tokens consumed") | No | No | Status line + `PostToolUse` hook, also CLI |
| [claude-code-agent-status](https://github.com/hg913488/claude-code-agent-status) | Main thread + up to 12 subagents: current action, progress, model, elapsed | Task list done/total; otherwise a step-based estimate capped at 90% | Not stated; "nothing is added to Claude's prompt" | Not stated | Not mentioned | Mod panel (`/agent-status`) |
| [savvy-progress](https://claude-mods.com/savvy-progress/) | Every subagent: task, model, effort, context fill, cost, elapsed | Counts only: planned tasks (with savvy-flow) and steps the worker reports; no forecast | No model calls; adds a short tool description to the prompt | No | No | Mod panel + bar above the prompt |
| **moni_token** | Limit % with baselines, spike causes, agent map, per-file token cost | Subagents compared with ≥10 finished runs of the same `agentType` that got as far: P50/P85 for calls, time and remaining 5-hour %p | None | Yes: `/accuracy` page and `moni-token forecast` replay | Yes: both, with baselines | Local web page + status-line segment |

- **Built-in summaries.** Officially, the [changelog](https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md)
  (2.1.323) says `CLAUDE_CODE_DISABLE_AGENT_PROGRESS_SUMMARIES=1` turns off "subagent progress summaries and the
  requests that write them"; the variable has existed since 2.1.318. As of 2026-11-13 the
  [env-var docs page](https://code.claude.com/docs/en/env-vars) does not list it. The cost is *reported*, not
  documented: [one test](https://bestagent.dev/claude-code-background-agent-labels-cost-2026) measured 0.1–0.2% of
  session cost with Haiku writing the labels, and about 19% when telemetry was off and the whole agent context went to
  the main model; other reports range up to 15–20%. moni_token does not replace these labels; it records what you
  spend, with or without them.
- **Where the others are better.** Most of these tools live inside Claude Code as a pane, band or status line, so you
  see progress without leaving the terminal. moni_token's map and forecasts are on a local web page; only the spike
  warning is on the status line. claude-time-estimate, task-progress-bar and claude-code-agent-status use Claude's own
  task list (`TaskCreate` / `TodoWrite`) for progress. moni_token does not; it reads checklist ticks only from
  contract documents. progress-hud also tracks shells and per-agent cost, and claude-time-left and progress-board also
  time tool calls and the main turn.
- **Where moni_token differs.** It forecasts subagents only (the main agent gets none) and works in calls, minutes and
  5-hour %p, not just minutes. It conditions on how far a run has already got. It is the only tool here that scores
  its own forecasts, on an `/accuracy` page. None of the progress tools above ties a forecast to the 5-hour or weekly
  limit. progress-hud shows the rate-limit windows, but it does not forecast against them.
- **Cold start.** moni_token needs 10 comparable past runs before it shows a forecast. claude-time-estimate needs 1
  run for agents and 5 for turns, and claude-time-left and progress-board start from a default or show "no estimate
  yet".
- **Token use.** moni_token, task-progress-bar and claude-time-estimate describe no model calls. progress-board makes
  one small Haiku call in one case, and savvy-progress adds a short tool description to the prompt.
  claude-time-left, progress-hud and claude-code-agent-status do not say either way.
- **Licences.** Every tool here is MIT except claude-time-estimate, whose page states no licence.

moni_token does not try to replace these tools. Use ccusage for totals and claude-hud for the live HUD; use moni_token
when a number surprises you or you want to see where your agents are.

<details>
<summary>Sources (checked 2026-11-13)</summary>

Official (Anthropic):
- [Claude Code changelog](https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md): the 2.1.318,
  2.1.321 and 2.1.323 entries on progress summaries
- [Environment variables docs](https://code.claude.com/docs/en/env-vars): `CLAUDE_CODE_DISABLE_AGENT_PROGRESS_SUMMARIES` is not listed
- [Subagents docs](https://code.claude.com/docs/en/sub-agents): no section on progress summaries

Reported by the community (not official):
- [bestagent.dev](https://bestagent.dev/claude-code-background-agent-labels-cost-2026): one-machine measurement,
  0.1–0.2% with Haiku labels, ~19% with telemetry off
- [wmedia.es](https://wmedia.es/en/tips/claude-code-background-agents-status-cost): one-session `--debug-file`
  measurement (~50k input tokens for 14 output tokens on the old path)
- [flamerix-ai gist](https://gist.github.com/flamerix-ai/c3905705cc4205e5de3011fa2e74efce): 16.4% of one team's
  spend, as cited by bestagent.dev
- [Hacker News thread](https://news.ycombinator.com/item?id=50284255): a reported reply from an Anthropic engineer,
  as cited by bestagent.dev

Tools: each tool's own README or page, linked in the table above. The usage and cost rows were written earlier and
were not re-checked on 2026-11-13.

</details>

## Install

Requirements: Python 3.12+ and [uv](https://docs.astral.sh/uv/). Developed and used on Windows 10/11. The code has
macOS (`osascript`) and Linux (`notify-send`) notification paths, but they are untested; the setup commands below are
for Windows.

There are two routes: the Claude Code plugin, or a clone run with `uv`. Both use the same code and the same data in
`~/.moni_token/`.

### Claude Code plugin

In Claude Code (2.1 or later):

```text
/plugin marketplace add reddol18/moni_token
/plugin install moni-token@moni-token
```

From a terminal, the same is `claude plugin marketplace add reddol18/moni_token` and
`claude plugin install moni-token@moni-token`. The plugin adds four commands:

| Command | What it does |
|---|---|
| `/moni-token:install-task` | Registers the Task Scheduler tasks (Windows): `check` every 2 minutes, and the page server at logon. Arguments: `no-map`, `no-battery`, `interval N`, `remove` |
| `/moni-token:statusline` | Adds the status line recorder to `~/.claude/settings.json` (see below). Shows the change first and asks before writing. `remove` undoes it |
| `/moni-token:usage` | Prints the current 5-hour window and opens the usage page, http://127.0.0.1:4990/usage |
| `/moni-token:map` | Opens the live agent map, http://127.0.0.1:4990/ |

`/moni-token:usage` and `/moni-token:map` start the local page server if it is not running.

How it is wired, and why:

- The commands run `uv run --project <plugin folder> moni-token …`, so `uv` must be on your PATH. On the first run uv
  builds the package. That build may download Python 3.12+ and the build backend if they are not cached yet. After
  that, nothing is downloaded.
- **A plugin cannot set the main status line.** Claude Code reads `statusLine` only from your settings files. So
  `/moni-token:statusline` edits `~/.claude/settings.json` with moni_token's own code. It writes a timestamped backup
  next to the file and uses forward slashes. If you already have a status line, for example claude-hud's, it keeps it
  with `--wrap`.
- The plugin folder has the version in its path (`~/.claude/plugins/cache/moni-token/moni-token/<version>/`), and an
  old version's folder is deleted 14 days after an update. So the status line, the scheduled tasks and the page
  server do not run from that folder. They run from a copy that `/moni-token:statusline` and `/moni-token:install-task`
  install into `~/.moni_token/venv` ([ADR-0009](docs/adr/0009-claude-code-plugin.md)). **After updating the
  plugin, run one of those two commands again** to refresh that copy. The page commands remind you when it is out of
  date.
- Uninstalling the plugin leaves the tasks, the status line entry and `~/.moni_token/` in place. Run
  `/moni-token:install-task remove` and `/moni-token:statusline remove` first, then delete `~/.moni_token/` if you
  want your data gone.

Windows only so far (Windows 10, Claude Code 2.1.332). macOS and Linux have not been tried: `install-task` is Windows only
(use cron or launchd to run `moni-token check`), and the status line setup and page commands should work there but are
untested.

### From a clone (uv)

```powershell
git clone https://github.com/reddol18/moni_token.git
cd moni_token
uv sync
uv run moni-token collect     # first run reads all existing logs into ~/.moni_token/usage.db
uv run moni-token report      # writes ~/.moni_token/report.html
start $HOME\.moni_token\report.html
```

That's it for a one-off look. The steps below make it run on its own.

### 1. Refresh every 2 minutes (recommended)

`check` collects new log lines, shows a desktop notification for a new spike and rewrites the report. It takes
about a second. On Windows, register it with Task Scheduler (with the plugin: `/moni-token:install-task`):

```powershell
uv run moni-token install-task                 # every 2 minutes, also on battery
uv run moni-token install-task --no-battery    # pause while on battery
uv run moni-token install-task --map           # also start the agent map server at logon (and now)
uv run moni-token uninstall-task               # remove both
```

It runs only while you are logged on. Running `install-task` again replaces the task, so you can switch the battery
option at any time.

### 2. Status line recorder (recommended)

Claude Code passes the real limit % to the status line command. moni_token records just those numbers, which gives
the solid "measured" line and calibrates the estimate automatically. With the plugin, `/moni-token:statusline` does
this for you. By hand, add this to `~/.claude/settings.json`:

```json
"statusLine": {
  "type": "command",
  "command": "C:/path/to/moni_token/.venv/Scripts/moni-token-statusline.exe"
}
```

Use forward slashes. On Windows, Claude Code runs this command through Git Bash, which drops backslashes, so a
`C:\\path\\...` command silently never runs.

The status line then shows something like `5h 12% ~15:06 · ctx 40%`. If you already have a status line command,
keep it and wrap it: `moni-token-statusline.exe --wrap "<your old command>"`.
It starts recording from the next new Claude Code session.

While a spike is in progress, the status line starts with a short warning such as `⚠ +4.0%p · Resumed after idle`
(it comes from the last `check` run and disappears after `realert_min`).

**With [claude-hud](https://github.com/jarrodwatts/claude-hud).** moni_token doesn't try to be a full HUD. If you use
claude-hud, keep moni_token as the status line command and wrap claude-hud's command, so the limit numbers are still
recorded and the warning appears in front of claude-hud's line:

```json
"statusLine": {
  "type": "command",
  "command": "C:/path/to/moni_token/.venv/Scripts/moni-token-statusline.exe --wrap \"<claude-hud's command>\""
}
```

claude-hud's `/hud` setup writes its own command into `statusLine`; copy that command into `--wrap` afterwards.
On Windows with Git Bash that is `--wrap "C:\Users\<you>\.claude\plugins\claude-hud\statusline.cmd"` (keep the
quotes; backslashes are fine inside them).

### 3. Without the status line: enter `/usage` by hand

Type `/usage` in Claude Code and copy the numbers:

```powershell
uv run moni-token observe --session 49 --session-reset "2026-10-07 02:30" --week 7 --week-reset "2026-10-13 18:00"
```

One reading is enough to draw the estimate. More readings make it more accurate.

## Live agent map

```powershell
uv run moni-token map          # http://127.0.0.1:4990/
```

![Live agent map](docs/img/agent-map.png)

<sub>Synthetic demo data (`scripts/demo_report.py`), paused at one moment:
- a running subagent (general-purpose) and the main agent, marked "Progress forecast: not for main";
- edited files in red, each touched file with its token cost; Grep scopes as hollow marks in the timeline and
  dashed folders with hollow dots in the tree;
- "UI being worked on" lists only the two HTML pages that were read or edited.</sub>

Shows where each agent (main session and subagents) is working right now:

- **Agent timeline**: one row per agent over the selected period, one mark per tool call, coloured by kind
  (read / search / edit / run / web / subagent / MCP; a Grep/Glob search is an outlined mark). Click a mark to jump to its file in the tree. Grid lines sit on round
  clock times (every 5 / 15 / 30 min), so they slide with the marks; a mark's tooltip gives its time to the second.
- **Pause**: the `⏸ Pause` button (or the space bar) freezes every panel at the current moment; hover, click-to-tree,
  search, period and project changes keep working on that moment, ◀ ▶ step by one minute, and `Link to this moment`
  links to it (`?at=…&project=…&window=…`). `▶ Live` returns to live. `?paused=1` opens the map already paused.
- **Source tree**: the real directory tree. Files an agent read or edited in the period are bold (red when edited),
  a bar shows how often each file or folder was touched, and a ringed dot marks where each running agent is now.
  A folder (or file) that was only the scope of a Grep/Glob search gets a dashed underline and a hollow dot instead
  (tooltip: `Grep scope · main · 23:25:19`): a search is not work on that folder, so it is not bold, not counted in
  the bar, not the agent's current position, and the files under it are not marked. A legend sits above the tree.
  Large folders are cut at 200 entries; touched files always show. A search box filters the tree.
  Next to each touched file: **what it cost in tokens**, e.g. `9k ×65 → 352k` — its tool result added 9k tokens to
  the context and was re-read by 65 later calls, so the conversation carried 352k tokens of it (≈ %p of the 5-hour
  limit when calibrated). Folders show the sum; each agent shows its heaviest file. Same measurement as
  `moni-token chunks`.
- **Project root**: the git root of the main session's folder (else the launch folder, else the common ancestor of the
  main session's folders), using only calls up to the moment shown. A main session that `cd`s into a subfolder does
  not shrink the tree, and `?at=` uses the folders of that moment.
- **UI being worked on** ([ADR-0007](docs/adr/0007-ui-panel-touched-ui.md)): only UI that an agent **read or edited**
  in the period (a Grep/Glob scope does not count), each with the agent's colour dot and `tool · agent · time`; click
  an entry to show its file in the tree. What an entry is depends on how the project renders:
  - static HTML: the `*.html` file itself;
  - web app: the route URL a touched file belongs to — Next.js `app/` (route file, its folder, files it imports),
    Next.js `pages/`, SvelteKit `src/routes/` and Flask/Jinja (`@app.route` views that `render_template` the touched
    template); imports are followed one level (`./`, `../`, `@/`, `$lib/`);
  - desktop: XAML (`x:Name` / `AutomationId`) and WinForms (`*.Designer.cs`) element trees with the touched elements
    checked — all of them when the UI file itself is touched, the ones its code-behind mentions otherwise.
  Opt-in: `[map] uia = true` in `~/.moni_token/config.toml` also shows the **running window's Windows UI Automation
  tree** (a window whose program lives in the project folder, or `uia_window = "title part"`), with elements whose
  AutomationId matches a touched element checked. It is read through PowerShell (no extra dependency) in the
  background, at most every 15 s, and element names are shown only, never stored. With nothing touched the panel says
  "No UI touched in this window", and "No UI found in this project" when there is none.
- **Features**: sections of a contract document (`docs/PLAN.md`, `PLAN.md`, `SPEC.md`, `docs/tasks/*.md`), linked to
  files only through paths or unique file names written in backticks in that section; `- [x]` items give progress.

**Progress forecast** ([ADR-0005](docs/adr/0005-progress-forecast.md)): each unfinished subagent is compared with
finished runs of the same kind (`agentType`) that got at least as far, e.g. "call 4 · usually done by 21 (P50) – 46
(P85) · 3–9 min left · 193 past runs". Fewer than 10 comparable runs shows "not enough history". The agents panel
also shows how much of the 5-hour limit the running agents will probably still use (≈ +%p, P50–P85) and warns when
P85 would cross 100%. Contract documents get a completion estimate from the pace of past checklist ticks (snapshots
taken by `check`). `moni-token forecast` replays the past to check the ranges: on the author's PC, 92% of forecasts
fell within P85 and 59% within P50 — slightly wide, on the safe side.

The same server also serves the usage page at **http://127.0.0.1:4990/usage**, built from live data. Both pages share
a top line with the current 5-hour and weekly limit % and the live spike warning. Every spike on the usage page has a
**"Map at that time"** link that opens the map at the spike's end, on its top project; on the map, each agent and
project shows its share of the current 5-hour window (≈ %p via calibration, labelled as an estimate).

**Is this usage normal?**
- Both limit charts on the usage page draw a baseline behind the current line:
  - the usual curve: the P50, with a P25–P75 band, of every earlier window at the same point into the window;
  - last week's line.
- A label next to each chart title gives the verdict with its numbers, for example: "▲ high · 20% now · usually 5.9% at day 2 (P25–P75 0–14%) · 10 past windows". Below 5 past windows it says "not enough history".
- A pace line shows the % you would reach at the reset if the last hour's slope (the last day's for the weekly chart) continues, and when 100% would come first.

The main agent gets no forecast: in the recommended setup it only directs and reviews. A tooltip on the map says so.

![Forecast accuracy](docs/img/accuracy.png)

**Forecast accuracy** at **http://127.0.0.1:4990/accuracy**:
- **Live record:** the map server (every 20 s) and `check` store the forecast shown for each running subagent, once per call count. Only numbers are stored, in a `forecast_snaps` table. Each forecast is scored once the run finishes.
- **What the page shows:**
  - the P50 and P85 hit rates (targets about 50% and 85%);
  - the median error;
  - a verdict: well calibrated, too wide or too narrow;
  - these numbers per agent type, per session (small charts of the P50/P85 given at each call count against the real total) and as a weekly trend.
- **Backtest tab:** the same views for the replay that `moni-token forecast` runs.
- **Closed sessions:** runs whose session closed before they finished count as "unresolved", not as misses.

Add `?at=<epoch ms>` to the URL to look at a past moment (the tree is today's). The server listens on 127.0.0.1 only
and collects new log lines every 5 seconds. From the logs it keeps only tool names and project-relative target paths
(ADR-0004); subagent task descriptions are not shown.

## Commands

| Command | What it does |
|---|---|
| `collect` | Read new log lines (incremental; only the new part of each file) |
| `check` | `collect` + notification for new spikes + report refresh (for the scheduled task) |
| `install-task [--no-battery]` / `uninstall-task` | Register / remove the 2-minute `check` task (Windows) |
| `report [--days 7]` | Write the HTML dashboard |
| `map [--port 4990]` | Live agent map on 127.0.0.1 |
| `forecast` | Backtest the progress forecast on past subagent runs (P50/P85 coverage) |
| `status` | Current 5-hour window, speed and projection |
| `events` | Recorded spikes with their savings sentence |
| `savings` | What could have been saved this week, by cause |
| `analyze --from "2026-10-06 12:31" --to "2026-10-06 12:56"` | Explain any window you choose (`--save` records it) |
| `chunks` | Raw chunks sent to the API, per project |
| `daily` / `blocks` | Token totals per day / 5-hour windows |
| `observe` / `calibrate` | Enter limit % you saw, for calibration |
| `spikes`, `backfill-events`, `suggest-floor` | Detection details and tuning |
| `cloud check` / `cloud status` | Optional AWS cost: test the setup (at most 3 free calls) / show the cache (no call) |
| `gh-traffic check` / `collect [--dry-run]` / `status` / `install-task` | Optional GitHub traffic into Mnemento: test the setup (one `gh` call, writes nothing) / one daily run / last run (no call) / daily task |
| `open map\|usage\|accuracy [--no-browser]` | Open a local page; starts the page server if it is not running |
| `setup statusline [--dry-run] [--replace] [--remove]` / `setup task [--map] [--remove]` | What the plugin commands run: status line in `settings.json`, scheduled tasks, both from `~/.moni_token/venv` |

Run any of them as `uv run moni-token <command>`.

### Settings

Detection thresholds live in `~/.moni_token/config.toml` (all optional):

```toml
[spike]
pct_jump = 3.0          # 5-hour limit rising this many %p within window_min is a spike
window_min = 15
realert_min = 30        # no repeat notification within this many minutes
single_call_cache_write_tokens = 200000   # one call re-caching this much is a spike by itself
```

## Optional: AWS cost in the status line

Off by default. When it is off, nothing AWS-related runs: no process is started. When it is on, the status line
shows the month-to-date estimated charges of your AWS account, the Budgets forecast and the age of the data:

```
AWS $0.88 (fc $1.08) · 2h
```

**It costs nothing.** Only three read-only AWS CLI operations can run, and the code refuses anything else
([ADR-0008](docs/adr/0008-aws-cost-free-apis.md)):

| Call | How often | Calls a month | Price |
|---|---|---|---|
| `cloudwatch get-metric-statistics` (AWS/Billing `EstimatedCharges`, us-east-1) | every 10 min | ~4,320 | inside the always-free 1,000,000 CloudWatch API requests ([pricing](https://aws.amazon.com/cloudwatch/pricing/)) |
| `budgets describe-budget` (`ActualSpend`, `ForecastedSpend`) | every 6 h | ~120 | budgets without actions are free ([pricing](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/)) |
| `sts get-caller-identity` (the account ID for the call above; kept in memory, never stored) | at start and on Check | a few | free |

Cost Explorer (`aws ce`, $0.01 per request) and CloudWatch `GetMetricData` (always charged) are refused in code, and a
test fails if any code path could call them. A monthly cap (`max_calls_month`, default 6,000) stops every call until
next month. The free tier is shared with your account's other CloudWatch API use: see Billing → Free Tier.

The refresher is a background thread of `moni-token map`, so it runs only while the map task runs. It writes
`~/.moni_token/cloud_cost.json` (amounts, currency, timestamps, call counts, error codes; never the account ID, keys
or resource names). The status line only reads that file, so it never waits for AWS, and hides the segment when the
data is older than 12 hours.

### One-time setup (manual)

1. Install AWS CLI v2: `winget install -e --id Amazon.AWSCLI` (or the MSI), then open a new terminal.
2. Billing and Cost Management → Billing preferences → turn on **Receive CloudWatch billing alerts** (free, cannot be
   turned off again).
3. Budgets → create one monthly cost budget with no actions and no filters (or reuse one) and note its name. The
   forecast appears after about 5 weeks of history.
4. IAM → create a user with only this policy, then an access key for the CLI:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {"Effect": "Allow", "Action": ["cloudwatch:GetMetricStatistics", "aws-portal:ViewBilling"], "Resource": "*"},
       {"Effect": "Allow", "Action": "budgets:ViewBudget",
        "Resource": "arn:aws:budgets::ACCOUNT_ID:budget/BUDGET_NAME"}
     ]
   }
   ```
5. In a separate terminal: `aws configure --profile moni-token-billing` (region `us-east-1`, output `json`). Never paste
   the keys into Claude or into the dashboard.
6. Open the live dashboard, **Usage** page, card **AWS cost** (`http://127.0.0.1:4990/usage`), enter the profile, the
   budget name and, if `aws` is not on the map task's PATH, the full path to `aws.exe`. Press **Check**, then
   **Turn on**. Turning on is refused until a Check with the same settings has passed.

Check (also `uv run moni-token cloud check`) shows each step with a hint: AWS CLI found, profile works, billing metric
present, budget found, and the calls per month for these settings.

**AWS Organizations:** only the management (payer) account sees the billing metric. In a member account the budget is
used alone.

**Turning it off:** press **Turn off** on the card, or set `enabled = false` under `[cloud]` in
`~/.moni_token/config.toml`. The settings live there (the dashboard writes only the `[cloud]` table):

```toml
[cloud]
enabled = true
aws_profile = "moni-token-billing"
budget_name = "monthly"
aws_path = ""            # optional; else PATH, then the usual install folders
metric_min = 10
budget_h = 6
max_calls_month = 6000
```

The dashboard's write endpoint accepts only requests from its own page: same host and origin (127.0.0.1), a
per-process token embedded in the page, JSON with the known fields only, each validated. The static `report.html` has
no server and only shows the values and a note.

## Optional: GitHub traffic

GitHub keeps repo traffic (views, clones, referrers, popular pages) for **14 days only**. Turned on, moni_token reads
it once a day for your public repos (and, with `include_private = true`, your private ones) and stores it in [Mnemento](https://github.com/reddol18/mnemento) as time series,
so the history outlives the window and can be asked about later ("pnu_api_mcp views per week since launch"). The data
is shown on its own page, **http://127.0.0.1:4990/github**, never in the status line.

- **Off by default, switched from the dashboard.** The usage page (`/usage`) has a **GitHub traffic** card with
  **Check** (runs `gh-traffic check`, writes nothing) and **Turn on / Turn off**; turning on needs a passed check, as
  with AWS cost. The CLI does the same: `moni-token gh-traffic enable` (runs the check first) and `disable`. Only the
  `enabled` line of `[gh_traffic]` in `config.toml` is rewritten; other keys and comments stay. While off,
  `gh-traffic collect` (and the scheduled task) returns at once without starting any process, `/github` shows only a
  short note and the top bar has no link to it. **Data already stored in Mnemento is kept.**
- **Read-only GitHub calls through your own `gh` login**; moni_token stores no token and sends no local data. Only
  `gh repo list --visibility public --source --no-archived --json nameWithOwner,isPrivate,issues,pullRequests`
  (without `--visibility public` when `include_private = true`), `gh api repos/{owner}/{repo}` and
  `gh api repos/{owner}/{repo}/traffic/{views,clones,popular/referrers,popular/paths}` and
  `gh api "repos/{owner}/{repo}/commits?since=<day>T00:00:00Z&per_page=100"` (a 2nd/3rd page only when the page before
  is full) can run; anything else is refused in code. That is 6 calls per repo and one list call per day.
- **Private repos (opt-in).** `include_private = true` under `[gh_traffic]` adds your private repos (no forks, no
  archived repos). They get a small **private** badge on `/github`, and the page gets an **All / Public / Private**
  filter. Their names and numbers stay local, like everything else
  ([ADR-0013](docs/adr/0013-private-repos-and-open-counts.md)).
- **Open issues and open PRs apart.** The list call also returns each repo's open issue and open PR counts, so
  `/github` shows them separately (GitHub's `open_issues_count` mixes the two). No extra call.
- **Sort and filter.** `/github` sorts repos by open issues (`?sort=issues`, `?sort=issues_asc`) and filters them by
  creation date (`?created=30d|90d|365d`, or `?created=since&since=YYYY-MM-DD`), together with `?vis=`. The creation
  day is taken from the `gh api repos/{owner}/{repo}` answer above (only the date is kept). Repos whose day has not
  been collected yet stay on the page with a note.
- **No LLM.** Rows are written with Mnemento's deterministic series API (`mnemento.series.ingest`), not with its
  text-ingest or `record` tools. Re-fetched days update the same point, so a second run the same day changes nothing,
  and a missed day is filled on the next run as long as it is within the 14 days.
- Details and the reasoning: [ADR-0010](docs/adr/0010-github-traffic-into-mnemento.md).

### One-time setup

1. `gh auth login` (once). Traffic needs push access, which you have on your own repos.
2. Register the four series types in your Mnemento database: review the files in
   [`docs/mnemento-schemas/`](docs/mnemento-schemas/) (`gh_repo_traffic`, `gh_repo_referrer`, `gh_repo_path`,
   `gh_repo_stats`), copy them into your `MNEMENTO_SCHEMAS` folder and restart the Mnemento MCP server.
3. Add to `~/.moni_token/config.toml`:

```toml
[gh_traffic]
enabled = true
mnemento_db = "C:/Users/you/.mnemento/mnemento.db"   # else the MNEMENTO_DB environment variable
mnemento_dir = "C:/path/to/mnemento"                 # a Mnemento checkout with its .venv (the MCP server's --directory)
# mnemento_python = ""   # or a python that can `import mnemento`
# repos = ["someone/repo-you-can-push-to"]           # extra repos
# exclude = ["old-repo"]                             # leave these out
# gh_path = ""           # optional; else PATH, then the usual install folder
# max_repos = 50
# include_private = false   # true: your private repos too
```

moni_token has no dependencies of its own, so it runs Mnemento in Mnemento's own interpreter and hands it the rows.
Without Mnemento, `check` says `MnementoNotInstalled` and nothing is written.

4. Check, try, then schedule:

```powershell
moni-token gh-traffic check              # gh found, logged in, the repo list, the DB and its types; writes nothing
moni-token gh-traffic collect --dry-run  # fetch and print the rows; writes nothing
moni-token gh-traffic collect            # one run: one Mnemento batch per series type
moni-token gh-traffic install-task       # Windows: daily at 09:00 (--at HH:MM); a missed day runs when the PC is on
moni-token gh-traffic status             # the last run in one line; no calls
```

A run is undone with Mnemento's `revert_series_batch` (the batch ids are printed and kept in
`~/.moni_token/gh_traffic.json`). If `gh` is missing, not logged in or rate-limited, the run is skipped with a
one-line status, and a repo you cannot read (`Forbidden`) is skipped while the others are stored.

On macOS or Linux, run `moni-token gh-traffic collect` once a day from cron or launchd.

### Your own clones (an estimate)

GitHub's clone counts include your own clones, and the traffic API gives only daily totals (`count`, `uniques`), so
they cannot be taken out exactly. `/github` therefore shows three numbers per repo: **total** (GitHub), **ours** and
**outside ≈**, labelled as an estimate, with a by-day table.

- **Ours** is counted from this PC's Claude Code logs: `git clone`, `gh repo clone`, `claude plugin marketplace add`
  (and the `/plugin` command) and `uv`/`pip` `git+https://github.com/...` installs of your tracked repos. `git
  fetch`/`pull` with a URL, `marketplace update` and `plugin install` are counted too but not subtracted: GitHub
  counts full clones, not fetches.
- **Remote sessions** (Claude Code on the web, claude.ai/code) clone the repo in Anthropic's cloud, so they are not in
  this PC's logs. They are found from the commits list (below): a commit's `Claude-Session:
  https://claude.ai/code/session_…` trailer names the session that made it, and this PC's logs record which sessions
  are local. A session that is not local counts as one clone of that repo (kind `remote_session`), on the UTC day of
  its first commit, once. Only a truncated hash of the session id is kept.
- **Outside ≈ total − ours.** Outside cloners ≈ unique cloners − 1 on a day you cloned (this PC is one cloner).
- A day with many clones from few cloners (≥ 20 clones and ≥ 5 per cloner) is flagged as likely a bot or automation.
- Only `(UTC day, owner/name, kind, count)` is stored, in moni_token's own `usage.db`; the command is matched in
  memory and dropped, and any repo that is not one of yours is never stored. Mnemento is not changed.
- The count updates when `/github` is opened and before each daily run; `moni-token gh-traffic own-clones` runs it by
  hand and prints the table (the first run reads all logs once, about a minute).
- **Known gaps:** clones made outside Claude Code (a plain terminal, an IDE, another PC) are not seen, and your CI
  counts as outside. A `git pull` that names no URL cannot be tied to a repo. A remote session is seen only if one of
  its commits reaches the default branch with the trailer: an unmerged `claude/*` branch, a session that never
  committed, or a squash merge that drops the trailer is missed, and a session that re-cloned counts once. The facts,
  the 14-day comparison and the reasoning are in [ADR-0011](docs/adr/0011-own-clones-estimate.md) and
  [ADR-0012](docs/adr/0012-commit-days-and-remote-sessions.md).

### Commit days next to the clone spikes

Clones often far exceed views, likely from automated cloners that re-clone after each push. To check that, each
repo's daily chart on `/github` has a row of marks under the bars for the days with commits on the default branch
(commit days stand in for push days), and one template line labelled **observation**: "N of M clone spikes came within
1 day after a push".

- **Spike:** a collected day with at least `max(10, 2 × the repo's median clones per day)` clones over the page's 30
  days. **Within 1 day after a push:** the repo has a commit (committer date, UTC) on the spike day or the day before.
  Spikes whose window reaches before the commit data are left out. It shows a coincidence in time, not a cause.
- The daily run reads the commits list once per repo: since 14 days back the first time, then since the last fetch
  day minus 2 days. Only commits per UTC day per repo are stored, in moni_token's own `usage.db` (`gh_commits`); SHAs,
  messages and authors are dropped in memory.

## Optional: LangGraph board

For LangGraph graphs that **your own projects run** (issue https://github.com/reddol18/moni_token/issues/26,
[ADR-0014](docs/adr/0014-langgraph-board.md)). moni_token never runs a graph, never imports your node code, never
executes your resume command and calls no LLM and no network. Judgement happens in an interactive Claude Code
session: the graph stops at `interrupt()`, the session reads the pending list, decides, and runs your project's
resume command.

- **Register** a JSON spec (nodes, edges, weekdays, cross-graph dependencies, the checkpoint file, a resume command
  to display): `moni-token lg register graph.json --session <id>`, then `lg list`, `lg show <id>`,
  `lg unregister <id>`. Example: [`docs/langgraph/example-graph.json`](docs/langgraph/example-graph.json); guide:
  [`docs/langgraph-register.md`](docs/langgraph-register.md).
- **Build** the graph in your project with the helper library `moni_token.lg` (`uv add "moni-token[langgraph]"`): it
  keeps the agreed `board` channel `{node: {status, at, reason <= 40 chars}}`, marks failed nodes (the `lg.Fail` reason
  or only the exception's class name), and makes judge / human nodes mark themselves waiting before `interrupt()`.
- **Look**: `/lg` (weekly table: ✅ done, ⏸ waiting, ❌ failed, 🕒 scheduled, ○ no record, — not scheduled; week
  picker; project and session filters), `/lg/graph` (all graphs with cross-graph dependencies, server-rendered SVG),
  `/lg/pending` (waiting nodes with the resume command to copy).
- **Graphs run by thread id** (`"thread": "id"`, e.g. one long-lived `main` thread, or one thread per task;
  issue https://github.com/reddol18/moni_token/issues/27): `/lg` shows them as thread rows instead of the weekly
  table. Threads with a node waiting, failed or running come first, however long ago it was recorded; completed
  threads follow, latest 10 (`?all=<graph_id>` shows all). `/lg/graph` colours a node failed / waiting / running if
  any active thread is in that state there (×N threads), else by the newest thread. Waits stay in `/lg/pending` and
  `lg pending` until they are resumed.
- **SessionStart hook**: `moni-token lg pending --one-line` prints `⏸ 3 waiting` (`⏸ 대기 3건` in Korean) and nothing
  when nothing waits; `--json` lists graph, thread, node, label, reason, at, resume_command.
- **What is read**: the latest checkpoint per thread, opened read-only (`sqlite3` `mode=ro`, `immutable=1` when no
  `-wal` file exists), and in it only the `board` channel, plus `board` writes still pending on it (a node resumed
  while a parallel sibling still waits). The newest 400 threads and every older thread still in progress are read
  (up to 5000 threads per read); objects in your state are never rebuilt and pickle blobs are
  never loaded. Only node, status, time and a short reason reach a page. Tested with langgraph 1.3.3 and
  langgraph-checkpoint-sqlite 3.2.0. Without the `langgraph` extra the page shows the schedule and says so.

## Optional: prompt log

A `git log` for your own Claude Code prompts (issue https://github.com/reddol18/moni_token/issues/23,
[ADR-0015](docs/adr/0015-prompt-log.md)). **Off by default.** It is the one place moni_token stores message text, and
only text you typed or Claude Code itself already wrote about a session. No token is spent: no LLM, no network.

- **What is kept**: the prompts you typed (`origin.kind = human` in the main session file; typed, queued or an accepted
  suggestion), slash commands you typed (only the command and its arguments, e.g. `/loop 30m check`), each session's
  titles (Claude Code's `ai-title` and your `custom-title`; every distinct title once, so the history stays),
  compaction summaries (`isCompactSummary`) and PR links (`pr-link`). Long pastes are kept whole. Each session has one
  project name: the folder it started in.
- **What is never kept**: assistant answers, tool inputs and results, file contents, system reminders, hook output,
  slash-command output and the skill text Claude Code injects for a command, `!` shell input and output, task
  notifications, messages from other
  sessions, and anything a subagent was told (those prompts were written by Claude, not by you).
- **Secrets are masked before storing** with fixed patterns (Anthropic/OpenAI/AWS/GitHub/GitLab/Slack/Google/Hugging
  Face/RunPod/npm keys, JWTs, bearer tokens, passwords in URLs, private key blocks, `password=`-style assignments). The
  number masked per entry is kept and shown.
- **Where**: `~/.moni_token/promptlog.db`, a SQLite file of its own. Append-only (a trigger refuses updates), no
  duplicates on re-read, and the rows outlive the JSONL files Claude Code deletes. On the first run everything still
  on disk is read; after that only new lines, from the scheduled `check` and when the page opens.
- **Numbers**: each prompt carries moni_token's own count up to the next prompt of the session: tokens, list-price
  USD, tool calls and duration (subagent calls included).
- **Page** `/prompts` (a tab while it is on): one row per prompt, grouped under the session title with its history,
  compaction summaries and PR links folded in, commit days gh-traffic already stored, an "open in VS Code" link per
  session; filters by project and dates and a local full-text search (SQLite FTS5, trigram, so Korean works too);
  charts of tokens per prompt, prompts per day and the most expensive prompts.
- **Deleting** happens only when you ask: the page's delete buttons (a POST with the page's token) or
  `moni-token prompts delete --uuid ID | --session ID --yes`. A tombstone with the key only keeps the entry from coming
  back on the next read.
- **Mnemento copy (optional)**: when a Mnemento DB is configured (`[prompt_log]` keys, else `[gh_traffic]`'s, else
  `MNEMENTO_DB`) and the record type [`cc_prompt_log`](docs/mnemento-schemas/cc_prompt_log.json) is registered there,
  stored entries are also copied through Mnemento's deterministic series API, at most one revertible batch per hour,
  each entry once (stable ids). The local file stays the source of truth; a missing or failing Mnemento never blocks
  it. Until the type is registered the copy is skipped with a status message.

```toml
[prompt_log]
enabled = true
# mnemento = true            # copy into Mnemento when it is set up (default true)
# mnemento_every_min = 60
```

```powershell
moni-token prompts enable          # or the lines above
moni-token prompts collect         # read now (the scheduled check does it every 2 minutes)
moni-token prompts status          # counts per kind, masked secrets, Mnemento status
moni-token prompts list --search "flaky test" --project moni_token --since 2026-12-01
moni-token prompts delete --session <id> --yes
moni-token open prompts
```

## Launcher: several projects in one VS Code window

Page `/launch` (issue https://github.com/reddol18/moni_token/issues/25, [ADR-0016](docs/adr/0016-launcher.md)): pick
projects and open them in **one** VS Code window, all of them in the Explorer (a multi-root workspace) and one `claude`
terminal per project, each either a new session or `claude -c` (continue the last one in that folder).

- **Root folder**: typed on the page, saved as `[launcher] root` in `~/.moni_token/config.toml`. Its immediate
  subfolders are the projects, most recently active first (last call and tokens in the last 7 days, from moni_token's
  own data). Local folders only: no network (UNC) path, no symlink or junction, nothing outside the root.
- **What it writes**: `~/.moni_token/workspaces/launch-<time>.code-workspace` with the folders, one task per project
  (`claude -n <name>` or `claude -c -n <name>`, `cwd` = the folder, its own terminal), one compound task
  `moni_token: open all` that depends on all of them (`dependsOrder: "parallel"`) and is the only task with
  `runOptions.runOn: "folderOpen"`, one terminal profile per project as a manual fallback, and
  `terminal.integrated.defaultLocation: "editor"`. (One `folderOpen` task per project started only one terminal in a
  real window, https://github.com/reddol18/moni_token/issues/29.) Task and profile are named after the project folder, and `-n` gives the Claude session the
  same name (prompt box, `/resume` list, terminal title), so each tab reads as its project.
- **Live-session guard**: a project set to continue whose last session is still running — a top-level `*.jsonl` in
  its Claude Code log folder written in the last 2 minutes, the same "running" window the agent map uses; only file
  times are read — is opened as a new session instead, so two `claude` processes never share one session. The page
  says which projects were switched. The saved launch keeps your choice; re-open and add check again. An open session
  that has been quiet for longer than 2 minutes is not detected.
- **What it runs**: only the VS Code CLI on that file. On Windows `code` is `bin\code.cmd`, a batch file; moni_token never
  runs it (a `.cmd` always goes through `cmd.exe`). It runs the pair `code.cmd` runs: `Code.exe <cli.js> <workspace file>`
  with `ELECTRON_RUN_AS_NODE=1`, as an argument list, no shell, found on PATH or in the default install folders.
- **First time in VS Code**: trust the root folder if it asks (tasks run only in trusted workspaces), and answer
  **Allow** when VS Code asks whether to allow automatic tasks in this folder. That sets `task.allowAutomaticTasks` to
  `on` in your user settings (it cannot be set from a workspace file); `Tasks: Manage Automatic Tasks` changes it later.
- **Recent launches**: kept in `usage.db`; open (re-creates the workspace and starts the terminals again), rename,
  delete (the entry only; the workspace file stays), and **add checked**: adds the projects checked above to that
  launch. The folder joins the open window's Explorer at once (VS Code reloads the workspace file), but VS Code starts
  `folderOpen` tasks only when a window opens, so in a window that is already open start it yourself with one click:
  `Ctrl+Shift+P` → `Tasks: Run Task` → `<name>`, or the terminal `+` menu → `<name>`. A window that was
  closed opens with every terminal. Re-open on a window that is still open only focuses it; nothing starts again.
  **Clean up workspace files** lists the `launch-*.code-workspace` files no entry refers to any more and deletes them
  only after you confirm (close any window that still uses them first).
- VS Code also runs the tasks when it restores the window after a restart; `claude -c` then continues where you were.
- **Optional VS Code extension** (issue https://github.com/reddol18/moni_token/issues/28,
  [ADR-0017](docs/adr/0017-launcher-extension.md)): VS Code runs only one automatic task per workspace file well, and
  none in a window that is already open. The small local extension `moni-token.launcher` (plain JavaScript in
  `src/moni_token/vscode_ext/`, no dependencies, no build) starts the terminals through the VS Code API instead:
  - The launcher always writes `"moniToken.launch": {"version": 1, "terminals": [{"name", "cwd", "args"}]}` into the
    workspace file's settings. The extension reads it only when the window's workspace file is
    `~/.moni_token/workspaces/launch-*.code-workspace` (only the workspace file's own value, never user or folder
    settings), checks every entry again (folder-name rule, `cwd` = a folder of this window with that name, args exactly
    `-n <name>` or `-c -n <name>`), and creates one terminal per entry in the panel (the editor area kept only the last of several in a real run), named after the folder.
    On Windows each terminal always runs Windows PowerShell with `-NoExit` (issue
    https://github.com/reddol18/moni_token/issues/30): your profile runs first, then it moves to the project folder and
    starts claude (`claude.exe` by its full path; an npm install runs `claude`). After `/quit` the terminal stays open
    in the project folder and shows the restart command (`claude -c -n '<name>'`); a slow profile delays claude.
    macOS/Linux start `claude` directly. A name that already has a terminal is skipped.
    The terminals start one after another, 5 s apart (projects added later join the same queue): started all at once,
    8 sessions overloaded the PC and the `mnemento` MCP server missed Claude Code's 30 s connect timeout in most of them.
    Every launcher workspace file also sets `"python.terminal.activateEnvironment": false` and
    `"python-envs.terminal.autoActivationType": "off"`: the VS Code Python extensions would otherwise type their
    environment-activation command into Claude's input box. This applies only to launcher windows; activate a Python
    environment by hand there if you need one.
  - Adding projects to an open window rewrites the workspace file; the extension starts the added projects only.
  - When it is installed, the launcher leaves out the `moni_token: open all` task (so nothing starts twice); the
    per-project tasks and profiles stay as the manual fallback. The `/launch` page says whether it is installed.
  - Install / update / remove (a local copy, nothing downloaded), then restart VS Code:

```powershell
moni-token setup vscode-ext            # copies it to ~/.vscode/extensions/moni-token.launcher-<version>/
moni-token setup vscode-ext --remove
```

  It copies two files and adds only its own entry to `~/.vscode/extensions/extensions.json` (VS Code loads user
  extensions from that list; a backup `extensions.json.moni_token.bak` is written first). It never follows a link and
  replaces only its own folder.

```powershell
moni-token open launch
```

## Try it without your own data

```powershell
uv run python scripts/demo_report.py demo --lang en
start demo\report.html
```

This writes fake logs with all the patterns above and builds a report from them (`--lang ko` for Korean). It also
writes a tiny fake site (`demo\work\shop-site`) worked on by a main session and a subagent, for the map:

```powershell
$env:MONI_TOKEN_HOME="demo\home"; $env:MONI_TOKEN_PROJECTS="demo\projects"; uv run moni-token map --port 4991
# open the ?at=… link the script printed, on http://127.0.0.1:4991/
```

The dashboard and map screenshots in this README come from it.

## Limitations

- **Limit % is the account's value; the logs only cover this PC.** claude.ai web chats, cloud sessions and other PCs
  use the same limit but are invisible here, so estimates (the dashed line) can be lower than reality. Measured values
  from the status line are exact.
- **Output tokens may be undercounted.** Claude Code logs can record a partial `output_tokens` value. moni_token takes
  the maximum across the lines of one response, but the true value can still be higher. See
  https://github.com/anthropics/claude-code/issues/22671.
- Usage is weighted with a bundled list-price table (`src/moni_token/pricing.toml`). Prices marked
  `verified = false` are estimates. The table only sets the relative weight of token types; the % comes from
  calibration.
- Causes are rule-based. A window that fits no rule is shown as "no matching cause".
- The Claude Code log format is not a public API and may change between versions.

## Development

```powershell
git config core.hooksPath .githooks   # once per clone
uv run pytest
```

Design notes are in `docs/adr/`. A test checks that the package never imports an LLM client.

Every commit names its GitHub issue: `.githooks/commit-msg` rejects a message without `#123` or the issue URL.
Subjects starting with `Docs:` or `README:` (documentation only), `Hotfix:` or `Chore:` (repository tooling only:
hooks, settings, CI) pass without one, as do merge, revert and fixup commits.

## Adding a language

Every user-facing string comes from a message catalog: one JSON file per language in `src/moni_token/locales/`
(`en.json`, `ko.json`). Nothing is translated at runtime.

1. Copy `en.json` to `<code>.json`, e.g. `ja.json`, and translate the values. Keep the keys and every `{placeholder}`
   exactly as they are; format specs such as `{share:.0%}` stay too. Keys that start with `p.` are page strings.
   Their placeholders are plain `{name}`, and `p.locale` is the locale used for dates and numbers, e.g. `ja-JP`.
2. Add the language's own name to `NATIVE` in `src/moni_token/i18n.py`. The language toggle shows that name.
3. Run `uv run pytest`. `tests/test_i18n.py` fails if a key or a placeholder is missing.

The language is chosen in this order: `--lang` on the CLI or `?lang=` on a page, then `lang = "<code>"` in
`~/.moni_token/config.toml`, then the OS locale, then English. The toggle in the page header switches between Korean
and English and remembers the choice in the browser. Events recorded earlier are shown in the current language too,
because each one keeps its template keys and numbers.

## License

MIT — see [LICENSE](LICENSE).

Bundled third-party code: uPlot 1.6.32, MIT, © Leon Sorokin — `src/moni_token/vendor/uplot/LICENSE`.
