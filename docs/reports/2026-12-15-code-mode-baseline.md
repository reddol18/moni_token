# Code Mode benchmark: marker check and baseline (2026-12-15)

Issue: https://github.com/reddol18/moni_token/issues/24. Numbers only: no transcript content was read into this
report (rule 1, rule 5). Script: `scripts/code_mode_baseline.py`.

## Design change (owner, 2026-12-15)

The owner can't run a fixed set of A/B sessions. The comparison is now **one project, before and after**: docflow
(`E:\claude-dev\base\records_poc`, repo https://github.com/reddol18/docflow), **USD and tokens per merged issue**.
The work there runs in one long main session (10/14–12/08, 18,711 calls, 69% by subagents), so a session is not a
usable unit anyway. Past work is the "off" baseline; the main session restarted with Code Mode on 2026-12-15.

## 1. Is Code Mode visible in the JSONL? Yes

Counted entry types, key names and tool names only.

| session | Claude Code | `repl-mode` entries (`replMode`) | `REPL` tool calls | `Poll` tool calls |
|---|---|---|---:|---:|
| `a0f40cf5` docflow, launched with `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1` | 2.1.347 | 85, all `true` | 136 | 178 |
| `4fe61d3f` docflow main session, normal | — | 0 | 0 | 0 |
| `f8063495` moni_token, normal | — | 0 | 0 | 0 |

Labelling method: a session is Code Mode when it has a `repl-mode` entry with `replMode: true` (automatic, no hand
tagging). `REPL` is the code-execution tool and `Poll` seems to wait on it, so raw tool-call counts in Code Mode are
not comparable with normal sessions (one `REPL` call can stand for several tools; `Poll` adds calls).

## 2. Baseline (Code Mode off)

USD at list price from moni_token's price table (relative weights; see README "Limits"). Weeks are ISO weeks in local
time; PR merge times converted from UTC. The PDCA process (PRs per issue) started in W45, so W42–W44 have no PRs.

| week | calls | tokens (M) | output (k) | USD | merged PRs | USD per PR | M tokens per PR |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2026-W45 | 3,037 | 618.7 | 3,004 | 466.96 | 31 | 15.06 | 20.0 |
| 2026-W46 | 5,474 | 1,158.5 | 5,758 | 886.21 | 27 | 32.82 | 42.9 |
| 2026-W47 | 2,517 | 513.8 | 2,046 | 388.64 | 8 | 48.58 | 64.2 |
| 2026-W48 | 2,904 | 501.0 | 2,311 | 393.09 | 14 | 28.08 | 35.8 |
| 2026-W49 | 2,358 | 394.3 | 1,791 | 315.10 | 15 | 21.01 | 26.3 |
| 2026-W50 | 1,218 | 174.5 | 895 | 145.02 | 8 | 18.13 | 21.8 |

**USD per merged PR, weekly: median $24.54 (IQR $18.85–$31.64, n = 6 weeks, range $15.06–$48.58).**

Per-issue attribution by worktree (`wt/w<week>-<issue>`) covers only **2.0%** of the project's USD: most work is done
by the main session and its subagents from `records_poc` / `doc_platform`. The 7 attributable issues (median $4.25,
IQR $1.95–$10.56) are kept in the script output but are **not** used as the main metric.

## 3. Code Mode so far

`a0f40cf5`, 2026-12-15 07:35–10:15: 298 calls, 36.1 M tokens, $32.79. Two PRs merged in that window (W51). Too
early for a number.

## How to rerun

```powershell
gh pr list --repo reddol18/docflow --state merged --limit 300 --json number,headRefName,createdAt,mergedAt,additions,deletions > prs.json
uv run python scripts/code_mode_baseline.py --prs prs.json --code-mode-from 2026-12-14
```

`--code-mode-from 2026-12-14`: the weekly view splits by the week's Monday and W51 has no normal-mode calls, so W51
counts as Code Mode. If a normal session is used in docflow during the trial, pass it as `--exclude-session` or
compare by session label instead.

## Caveats

- Before/after on one project: issue mix, model and Claude Code version, and other setting changes all differ
  between periods. Weekly ratios swing 3x within the baseline, so a small difference will be inconclusive.
- Weeks with few merges give noisy ratios; report median and range, not one number.
- Raw tool-call counts and the agent map look smaller or different in Code Mode because of bundling (`REPL`) and
  `Poll`, not because less work was done.
