# Changelog

## 0.3.0 — unreleased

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
