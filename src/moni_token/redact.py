"""Deterministic secret masking for the prompt log (issue #23, ADR-0015). Regular expressions only, no LLM.

`redact(text)` returns the masked text and how many of each kind were masked. A match becomes `[REDACTED:<kind>]`;
for `key = value` and URL credentials only the secret part is replaced, so the sentence stays readable. The patterns
lean towards masking too much: a false positive costs a few characters of a prompt, a miss stores a secret.
"""
import re

# (kind, pattern, group to mask or 0 for the whole match). Order matters: specific before generic.
PATTERNS: list[tuple[str, re.Pattern, int]] = [
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----.*?"
                               r"(?:-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S), 0),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}"), 0),
    ("openai_key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}"), 0),
    ("stripe_key", re.compile(r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}"), 0),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA|AGPA|AIDA|AROA|ANPA|ANVA|AIPA)[0-9A-Z]{16}\b"), 0),
    ("aws_secret_key", re.compile(r"(?i)(aws_?secret_?(?:access_?)?key(?:_id)?[\"']?\s*[:=]\s*[\"']?)"
                                  r"([A-Za-z0-9/+=]{40})(?![A-Za-z0-9/+=])"), 2),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,})"), 0),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}"), 0),
    ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), 0),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}"), 0),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9]{30,}"), 0),
    ("runpod_key", re.compile(r"\brpa_[A-Za-z0-9]{20,}"), 0),
    ("npm_token", re.compile(r"\bnpm_[A-Za-z0-9]{30,}"), 0),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), 0),
    ("bearer_token", re.compile(r"(?i)(\b(?:bearer|authorization:\s*(?:token|basic))\s+)([A-Za-z0-9._~+/=-]{16,})"),
     2),
    ("url_password", re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.-]{1,20}://[^\s/:@]{1,256}:)([^\s/@]{1,256})(@)"), 2),
    ("secret_assignment", re.compile(
        r"(?i)(\b(?:password|passwd|pwd|secret|client_secret|api[_-]?key|apikey|access[_-]?token|auth[_-]?token"
        r"|private[_-]?key|token)[\"']?\s*[:=]\s*[\"']?)([^\s\"'`,;]{6,})"), 2),
]
MARK = "[REDACTED:{}]"


def redact(text: str) -> tuple[str, dict[str, int]]:
    """Mask every known secret shape in `text`. Returns (masked text, {kind: count})."""
    counts: dict[str, int] = {}
    if not text:
        return text, counts
    for kind, rx, grp in PATTERNS:
        def sub(m, kind=kind, grp=grp):
            if grp == 0:
                whole = m.group(0)
                if whole.startswith("[REDACTED:"):
                    return whole
                counts[kind] = counts.get(kind, 0) + 1
                return MARK.format(kind)
            val = m.group(grp)
            if val.startswith("[REDACTED:"):   # already masked by an earlier, more specific pattern
                return m.group(0)
            counts[kind] = counts.get(kind, 0) + 1
            s, e = m.span(grp)
            return m.group(0)[:s - m.start()] + MARK.format(kind) + m.group(0)[e - m.start():]
        text = rx.sub(sub, text)
    return text, counts
