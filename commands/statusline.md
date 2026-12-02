---
description: Set up (or remove) the moni_token status line recorder in ~/.claude/settings.json. It records only the limit % numbers Claude Code passes to the status line and keeps your current status line by wrapping it.
disable-model-invocation: true
argument-hint: "[remove] [replace]"
---

Set up the moni_token status line. Request: $ARGUMENTS

A plugin cannot set the main `statusLine` itself, so this command edits the user's `~/.claude/settings.json` through
moni_token's own setup code. `moni-token` below means
`uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" moni-token`.

1. Run `moni-token setup statusline --dry-run` (add `--remove` if the request says remove/undo, `--replace` if it
   says replace). It writes nothing. Show the user the `before` and `after` lines and explain:
   - The command runs `moni-token-statusline` from a stable copy in `~/.moni_token/venv`, not from the plugin folder,
     because the plugin folder changes with every update.
   - Paths use forward slashes: on Windows Claude Code runs the status line through Git Bash, which drops backslashes.
   - An existing status line (for example claude-hud) is kept: moni_token runs it with `--wrap` and shows its output
     unchanged, with a short spike warning in front when one is in progress. `replace` drops it instead.
   - Only numbers are recorded (limit %, reset times, context %) in `~/.moni_token/statusline.jsonl`.
2. Ask the user to confirm. Only after a yes, run the same command without `--dry-run`. Claude Code will ask for
   permission because it writes `settings.json`; a timestamped backup is written next to it.
   The first real run also installs moni_token into `~/.moni_token/venv` with `uv` (a few seconds).
3. Report the result and that it takes effect in the next new Claude Code session.

Do not edit `settings.json` with any other tool. If the output says the file is not valid JSON, stop and tell the
user; do not repair it yourself.
