# Changelog

## 0.3.0 — unreleased

- **LangGraph board: graphs run by thread id** (issue https://github.com/reddol18/moni_token/issues/27, ADR-0014
  addendum).
  - `/lg` shows `thread: "id"` graphs as thread rows (rows = threads, columns = nodes): threads with a node waiting,
    failed or running first, whatever day they were recorded; completed threads newest first, latest 10 unless
    `?all=<graph_id>`. `thread: "date"` graphs keep the weekly table.
  - Read limit: the newest 400 threads plus every older active thread (up to 5000 looked at per read, decoded
    boards cached per checkpoint id), so a thread waiting for weeks is no longer pushed out by newer ones.
  - Parallel waits: the board merges `board` writes still pending on the latest checkpoint, so a node resumed with
    `{interrupt_id: answer}` shows done while its sibling still waits (before, both showed waiting).
  - Shared checkpoint files: an id-threaded graph skips threads that hold none of its nodes (another graph's threads).
  - `/lg/graph` colours id-threaded graphs by active threads (failed > waiting > running, with a thread count),
    else the newest thread's record; times from other days show the date.

- **Launcher** (issue https://github.com/reddol18/moni_token/issues/25, [ADR-0016](docs/adr/0016-launcher.md)): page
  `/launch` (a tab on served pages) opens chosen projects in one VS Code window, a multi-root workspace with one `claude`
  terminal per project (new session or `claude -c`).
  - Root folder `[launcher] root` in config.toml, edited on the page; projects = its immediate subfolders, most recently
    active first (from usage.db).
  - Writes `~/.moni_token/workspaces/*.code-workspace` (folders, `folderOpen` task per project, a fallback terminal
    profile, terminals in the editor area) and runs only the VS Code CLI on it: `Code.exe <cli.js> <file>`,
    argument list, no shell, never `code.cmd`.
  - Tabs and sessions named after the project folder (issue https://github.com/reddol18/moni_token/issues/29, ADR-0016
    addendum): task label and terminal profile are `<name>` (was `claude: <name>`), and claude runs as
    `claude -n <name>` / `claude -c -n <name>`, so the prompt box, `/resume` list and terminal title show the project.
    The name goes strongly quoted and only after `name_ok` (no quotes, no leading `-`).
  - One automatic task (same issue): a real window with three projects started only one terminal (one `folderOpen`
    task per project). Now the project tasks have no `runOn`, and a single compound task `moni_token: open all`
    (`dependsOn` every project task, `dependsOrder: "parallel"`, no command) is the only `folderOpen` task.
  - Live-session guard (same issue): a "continue" project whose last session is still running (a top-level `*.jsonl`
    in its log folder written within the agent map's 2-minute `RUNNING_MS`; file times only) is opened as a new
    session, so `claude -c` never joins a session another process holds. The /launch response carries `switched`
    and the page names those projects; the saved launch keeps the owner's choice and re-open/add check again.
  - Path guard: only real immediate subfolders of a local root (no `..`, other absolute paths, UNC, symlinks or
    junctions). Token-protected POSTs with Host/Origin checks, strict field lists.
  - Recent launches in usage.db (`launches`, kept across schema rebuilds): open, rename, delete, add projects to a
    launch's window (the folder joins at once; its terminal is one click there, since VS Code runs `folderOpen` tasks
    only when a window opens).
  - Clean up workspace files (2026-12-18, ADR-0016 addendum): deleting an entry keeps its workspace file, so the page
    has a two-step clean-up — `POST /api/launch/clean/preview` lists `launch-*.code-workspace` files no entry refers to
    (name, modified time, size; 50 at a time), `POST /api/launch/clean` deletes exactly the names sent back, each
    re-checked as a still-unreferenced regular file in the workspaces folder (no links/reparse points).
  - `moni-token open launch`.
  - Optional local VS Code extension `moni-token.launcher` (issue https://github.com/reddol18/moni_token/issues/28,
    [ADR-0017](docs/adr/0017-launcher-extension.md)): a real run showed VS Code running only the last of several
    workspace-file tasks (also with the compound task), so the terminals now come from the VS Code API. The launcher
    always writes a `moniToken.launch` settings block (`version`, `terminals: [{name, cwd, args}]`); the extension
    (plain `extension.js` + `package.json` in `src/moni_token/vscode_ext/`, no dependencies) acts only in
    `~/.moni_token/workspaces/launch-*.code-workspace` windows, reads only the workspace file's value, re-checks every
    entry, and creates panel terminals (the editor area kept only the last of several in a real run) named after the folder: on Windows always Windows PowerShell with
    `-NoExit` (profile first, then `Set-Location` to the project and `claude.exe` by full path, npm: `claude`; macOS/
    Linux: the exe directly), `isTransient`, skipping names that already have a terminal. Projects
    added to an open window start by themselves (configuration change). With the extension installed the launcher
    leaves out the `moni_token: open all` task; the page shows whether it is installed.
    `moni-token setup vscode-ext [--remove]` copies it to `~/.vscode/extensions/moni-token.launcher-<version>/` and
    adds/removes only its own `extensions.json` entry (backup first; VS Code 1.150 loads user extensions from that list).
    - Terminals through PowerShell (issue https://github.com/reddol18/moni_token/issues/30): the user's profile now
      runs before claude, and after `/quit` the terminal stays in the project folder with the restart command
      (`claude -c -n '<name>'`) instead of closing; the close warning says "the <name> terminal exited".
      - Launcher workspace files (with or without the extension) set `python.terminal.activateEnvironment: false` and
        `python-envs.terminal.autoActivationType: "off"`: in a real run the Python extensions typed their activation
        command into each new PowerShell terminal, where claude was already running, so it landed in Claude's input.
    - Staggered start (2026-12-17): the extension creates the first terminal at once and each next one 5 s later
      (`STAGGER_MS`; entries added to an open window join the same queue, a name opened meanwhile is skipped at its
      turn, the timer is cleared on dispose). Started together, 8 (5) sessions saturated a 6-core PC and the stdio
      MCP server `mnemento` missed Claude Code's 30 s connect timeout in 7 of 8 (3 of 5).
- Map server: a refused POST's body is read before the 403, so Windows no longer resets the connection (the
  occasional `ConnectionAbortedError` in the server tests).
- **Prompt log** (issue https://github.com/reddol18/moni_token/issues/23, [ADR-0015](docs/adr/0015-prompt-log.md)),
  off by default (`[prompt_log] enabled`). The owner's approved exception to "no message text": the prompts you typed
  and Claude Code's own session titles (with history), compaction summaries and PR links go into
  `~/.moni_token/promptlog.db`, append-only, secrets masked first (`redact.py`, counts kept), never assistant answers,
  tool I/O, file contents, wrappers, hook output or subagent prompts. Backfills what is still on disk, then reads new
  lines from `check` and the page; survives deleted JSONL files; deletion only by explicit action (tombstones).
  - Each prompt carries tokens, list-price USD, tool calls and duration up to the next prompt (from usage.db).
  - Page `/prompts` (tab while on): `git log`-style timeline grouped by session title, title history, compaction
    summaries, PR links, commit days from gh-traffic, "open in VS Code"; project/date filters, SQLite FTS5 trigram
    search; SVG charts (tokens per prompt, prompts per day, most expensive prompts); token-protected delete.
  - CLI `moni-token prompts status|collect|list|delete|sync-mnemento|enable|disable`; `open prompts`.
  - Optional copy into Mnemento through its deterministic series API (`cc_prompt_log`, schema proposal in
    `docs/mnemento-schemas/`), one revertible batch per hour at most, stable ids; skipped with a status message until
    the type is registered.
- **LangGraph board** (issue https://github.com/reddol18/moni_token/issues/26,
  [ADR-0014](docs/adr/0014-langgraph-board.md)). Graphs stay in, and are run by, their owning projects; moni_token
  runs nothing, calls no LLM and no network.
  - `moni-token lg register|list|show|unregister`: a validated JSON graph spec registry in
    `~/.moni_token/langgraph/graphs/` (nodes, edges, weekdays, cross-graph `depends_on`, checkpoint file, a resume
    command shown as text). Guide: [`docs/langgraph-register.md`](docs/langgraph-register.md).
  - `moni_token.lg` helper library for owning projects (`moni-token[langgraph]` extra): builds a StateGraph from a spec,
    keeps the agreed `board` channel, marks judge / human nodes waiting before `interrupt()`, `resume()` and `pending()`.
  - Pages `/lg` (weekly table, week picker, project / session filters), `/lg/graph` (global graph with cross-graph
    dependencies, server-rendered SVG) and `/lg/pending` (waiting nodes with the resume command to copy); a LangGraph
    tab once a graph is registered; `open lg`.
  - `moni-token lg pending --one-line` for SessionStart hooks (`⏸ 대기 N건`, nothing when 0) and `--json`.
  - Checkpoints are read read-only and only their `board` channel is decoded (no objects rebuilt, no pickle). Tested
    with langgraph 1.3.3 / langgraph-checkpoint-sqlite 3.2.0.
- **Claude Code plugin.** Install with `/plugin marketplace add reddol18/moni_token` and
  `/plugin install moni-token@moni-token`. It adds four commands:
  - `/moni-token:install-task` registers the scheduled tasks (Windows).
  - `/moni-token:statusline` sets up the status line recorder in `~/.claude/settings.json`. It shows the change first,
    writes a backup, keeps an existing status line with `--wrap`, and `remove` undoes it.
  - `/moni-token:usage` and `/moni-token:map` open the local pages and start the page server if it is not running.
- The status line, the scheduled tasks and the page server run from a stable copy in `~/.moni_token/venv`, so plugin
  updates do not break them ([ADR-0009](docs/adr/0009-claude-code-plugin.md)).
- New CLI subcommands: `open map|usage|accuracy` and `setup statusline|task|env`.
- Windows only so far. macOS and Linux are untested.
- **GitHub traffic into Mnemento (opt-in, off by default).** `moni-token gh-traffic check|collect|status|install-task`
  reads views, clones, top referrers, popular pages and star/fork counts of your public repos once a day with
  read-only `gh` calls, and keeps them in Mnemento as series beyond GitHub's 14 days. Shown on the new `/github` page
  (`open github`), never in the status line ([ADR-0010](docs/adr/0010-github-traffic-into-mnemento.md)).
- `/github` marks commit days under each repo's daily clones and adds an observation line, "N of M clone spikes came
  within 1 day after a push". One more read-only call per repo and day (`gh api repos/{o}/{r}/commits`); only commits
  per day are kept. Clones by your Claude Code remote sessions, found from the commits' `Claude-Session:` trailers,
  now count as yours ([ADR-0012](docs/adr/0012-commit-days-and-remote-sessions.md)).
- **Private repos on `/github` (opt-in).** `[gh_traffic] include_private = true` drops `--visibility public` from the
  one `gh repo list` call, so your private repos (no forks, no archived ones) are collected too. They get a
  **private** badge, and the page gets an **All / Public / Private** filter (`/github?vis=`). Default: off.
- `/github` shows **open issues** (without PRs) and **open PRs** separately. Both come from the same list call
  (`--json nameWithOwner,isPrivate,issues,pullRequests`) and go into a local table, `gh_repo_meta`. No extra call
  ([ADR-0013](docs/adr/0013-private-repos-and-open-counts.md)).
- `/github` can **sort repos by open issues** (`?sort=issues` most first, `?sort=issues_asc` fewest first; ties keep
  the views order) and **filter by creation date** (`?created=30d|90d|365d`, or `?created=since&since=YYYY-MM-DD`).
  Both combine with `?vis=` and every link keeps the other controls. The creation day comes from the
  `gh api repos/{o}/{r}` answer the daily run already fetches and is stored as `gh_repo_meta.created_on` (the date
  only; an existing DB gets the column by `ALTER TABLE`). No new call. Repos without the day yet are still shown, with
  a note (issue #22).

## 0.2.0 and earlier

See the git history.
