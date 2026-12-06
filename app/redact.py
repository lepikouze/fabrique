"""Known tokens removed from the texts the dashboard receives from a runner (agent's opinion, notes, questions, study
report, activity). The agent of a job with a Claude subscription can read that token: if it copies it into a text,
the text is stored and shown without it. Same list as runner/security_check.py (a test checks that both are equal)."""
import re

TOKENS = [
    ("anthropic-token", r"sk-ant-(?:oat|ort|api|admin|sid)\d{2}-[A-Za-z0-9_\-]{20,}"),
    ("openai-key", r"sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}T3BlbkFJ[A-Za-z0-9_\-]{20,}"),
    ("github-token", r"(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})"),
    ("gitlab-token", r"glpat-[A-Za-z0-9_\-]{20,}"),
    ("aws-access-key", r"(?:AKIA|ASIA)[A-Z0-9]{16}"),
    ("slack-token", r"xox[baprs]-[A-Za-z0-9\-]{10,}"),
    ("private-key", r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
]
_RES = [re.compile(rx) for _, rx in TOKENS]
REDACTED = "[secret removed]"


def redact(text):
    """The text without any known token."""
    t = str(text)
    for rx in _RES:
        t = rx.sub(REDACTED, t)
    return t
