---
description: Show the current 5-hour window, speed and calibration from moni_token, and open the local usage page (http://127.0.0.1:4990/usage). Local only, no LLM calls.
disable-model-invocation: true
# See commands/map.md: PowerShell pinned, only these two read-only calls pre-approved.
shell: powershell
allowed-tools: Bash(uv run --quiet --project * moni-token status) PowerShell(uv run --quiet --project * moni-token status) Bash(uv run --quiet --project * moni-token open usage) PowerShell(uv run --quiet --project * moni-token open usage)
---

## moni_token usage (already fetched)

!`uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" moni-token status`

!`uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" moni-token open usage`

Show the status above to the user, in their language, and give the URL of the usage page that was opened. Rules:

- The dollar figures are API-price equivalents computed from local logs, and the limit % is an estimate unless the
  status line recorder is set up (`/moni-token:statusline`). Say so once.
- If there is no data yet, the database fills as the map server or the scheduled task collects logs
  (`/moni-token:install-task`).
- Do not run other commands to "fix" anything. Repeat any `note:` line as it is.
