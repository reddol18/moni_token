---
description: Open moni_token's live agent map (http://127.0.0.1:4990/) in the browser, starting the local server if it is not running. Local only, no LLM calls.
disable-model-invocation: true
# The `!` pre-run aborts the command unless a permission rule allows it (moni_pod ADR-0008):
# pin PowerShell (Windows setups often deny Bash) and pre-approve only this one call.
shell: powershell
allowed-tools: Bash(uv run --quiet --project * moni-token open map) PowerShell(uv run --quiet --project * moni-token open map)
---

## moni_token agent map (already opened)

!`uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" moni-token open map`

Tell the user, in their language, what happened above: the URL that was opened, and whether the server was already
running or was just started. Rules:

- Do not start, stop or restart anything yourself. If the output says nothing answers on the port, tell the user to
  run `uv run --project "${CLAUDE_PLUGIN_ROOT}" moni-token map` in a terminal to see the error.
- If the server was just started, mention that it stops at logoff and that `/moni-token:install-task` starts it at
  every logon.
- Repeat any `note:` line as it is.
- The same server also serves the usage page (`/moni-token:usage`) and the forecast accuracy page at `/accuracy`.
