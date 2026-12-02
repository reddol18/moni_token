---
description: Register (or remove) moni_token's Windows Task Scheduler tasks - `check` every 2 minutes (collect, spike notification, report) and, by default, the agent map server at logon. Windows only.
disable-model-invocation: true
argument-hint: "[no-map] [no-battery] [interval <min>] [remove]"
---

Register moni_token's scheduled tasks. Request: $ARGUMENTS

`moni-token` below means `uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" moni-token`.

1. Build the command from the request:
   - default: `moni-token setup task --map` (the map server also serves `/moni-token:map` and `/moni-token:usage`);
   - `no-map` drops `--map`; `no-battery` adds `--no-battery`; `interval N` adds `--interval N`;
   - `remove` / `uninstall`: `moni-token setup task --remove` (removes both tasks, nothing else).
2. Tell the user what it will register before running it: task `moni_token check` every N minutes while they are
   logged on (also on battery unless `no-battery`), and with `--map` task `moni_token map`, started at logon and now,
   on http://127.0.0.1:4990/. Running it again replaces the tasks. The tasks run from a stable copy in
   `~/.moni_token/venv`, installed with `uv` on the first run, so plugin updates do not break them.
3. Run it (Claude Code asks for permission) and show the output as it is.

Windows only. On macOS or Linux the command prints how to run `moni-token check` from cron or launchd instead; say
that this route has not been tested there.
