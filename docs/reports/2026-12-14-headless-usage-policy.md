# How `claude -p` and Agent SDK usage is charged (checked 2026-12-14)

Requested by the commander session (fund_agent) for issue #26.

Source grades:
- [원문]: official page
- [보도]: press report
- [모름]: not stated anywhere I read

## 1. `claude -p` while signed in with a Pro/Max plan
**[원문]** It comes out of the plan's normal usage limits, the same as interactive use.
- "when you're signed in with your Claude plan, the Claude Agent SDK and `claude -p` still draw from your subscription limits"
- "Nothing changes for your plan."
- Source: https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan (header 2026-10-30)

**[원문]** In `--bare` mode the claude.ai login is not used, so an API key is needed and the run is billed to the API.
- Source: https://code.claude.com/docs/en/headless

## 2. Agent SDK (Python)
**[원문]** Third-party products must not offer claude.ai login. For products, use API key authentication.
- Sources:
  - https://code.claude.com/docs/en/agent-sdk/
  - https://code.claude.com/docs/en/legal-and-compliance
- The legal page also says an end user may sign in to the unmodified Claude Code binary with their own plan.

**[원문]** When the SDK runs signed in with a plan, the plan's limits are used, the same as `claude -p` (support article above).

**[모름]** The Python SDK's own sign-in steps. I didn't read the Quickstart.

For a personal pipeline run on the owner's own PC, calling the official `claude` binary is the case the legal page allows. Packaging it as a product for others is not.

## 3. The May 2026 change and the June 15 date
**[보도]** In May 2026, outlets reported that Agent SDK and programmatic use would move to a separate monthly credit pool from June 15.
- Source: The Register, 2026-05-14

**[원문]** That change is **paused**:
- "We've paused the previously-announced changes to Claude Agent SDK usage. For now, nothing has changed."
- The credits FAQ says the June credit "isn't available."

**[모름]** The exact wording and date of the original May announcement are not on these pages.

## 4. Monthly API credits (introduced 2026-10-07, separate from the plan)
**[원문]** Source: https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-ultra-and-team-plans

**Amounts:**
- Max: $100
- Ultra: $200
- Team: $20 per Standard seat or $100 per Premium seat, pooled and capped at $500 a month
- Pro: not eligible

**What they cover:** the Claude API, Managed Agents, and the Agent SDK or `claude -p` **only when run with an API key** from the linked Console organization. With the plan login, these credits are not used.

**Claiming:** claude.ai Settings > Billing > "Link organization".
- Available after 7 days on the plan.
- Only one organization can be linked, and it can't be changed.

**Expiry:** no rollover. Unused credits expire each billing cycle.

**When they run out:** "API requests stop until your next monthly credits arrive. Usage is never charged to your Claude plan." This applies unless the organization has other credits or auto-reload. Invoiced organizations are billed as usual.

**Balance:** the Console billing page (platform.claude.com/settings/billing).

**Not covered:** interactive Claude Code (terminal, IDE, desktop, web), extra usage, and runs started by the GitHub Action, an IDE extension or the desktop app. These "count as Claude Code usage … even with `-p`."

## 5. Subagents and background tasks inside an interactive session
**[모름]** Not addressed directly.

The credits page counts interactive Claude Code and runs started from the IDE or desktop as Claude Code usage. That suggests they come out of the plan's limits, but this is an inference.

## 6. Cost numbers
**[원문]** `total_cost_usd` in `--output-format json` is a client-side estimate and can differ from the bill.
- With `--continue` or `--resume`, it includes earlier runs.
- Source: https://code.claude.com/docs/en/headless

## Relevance to moni_token
- With plan login, headless runs use the same 5-hour and weekly limits, so moni_token's limit estimates should include them. They already do, if the runs write normal transcripts.
- If fund_agent switches to an API key, those runs leave the plan's limits. moni_token would then need to label them separately, e.g. by entrypoint or auth type, so they aren't counted against the plan.

## Correction
On 2026-12-13 and 12-14 I told the owner and the commander that headless use "may come out of a separate credit". That was based on the May reports and is out of date. The change is paused.
