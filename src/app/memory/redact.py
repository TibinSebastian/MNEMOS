"""Secret redaction for captured text.

Terminal commands and ingested text frequently contain credentials (tokens,
passwords, API keys). We redact before persisting or embedding so secrets never
reach SQLite, Chroma, or the LLM.
"""
from __future__ import annotations

import re

_SECRET_KEY = (
    r"[A-Za-z0-9_.\-]*"
    r"(?:password|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|"
    r"private[_-]?key|client[_-]?secret|auth)"
    r"[A-Za-z0-9_.\-]*"
)

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # URL credentials: scheme://user:pass@host
    (re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.\-]*://)([^/\s:@]+):([^/\s@]+)@"), r"\1\2:[REDACTED]@"),
    # Well-known token formats
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"), "[REDACTED_OPENAI_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"), "[REDACTED_JWT]"),
    # key=value / key: value / key="value"
    (re.compile(r"(?i)(\b" + _SECRET_KEY + r"\b\s*[:=]\s*)(['\"]?)([^\s,'\";]{3,})\2"), r"\1\2[REDACTED]\2"),
    # --flag=value / --flag value
    (
        re.compile(
            r"(?i)(--(?:password|passwd|token|secret|api[_-]?key|access[_-]?key|private[_-]?key)[= ])"
            r"(['\"]?)([^\s'\"]{3,})\2"
        ),
        r"\1\2[REDACTED]\2",
    ),
]


def redact(text: str) -> str:
    """Return `text` with detected secrets replaced by placeholders."""
    if not text:
        return text
    out = text
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out


def contains_secret(text: str) -> bool:
    """True if `redact` would change `text`."""
    return redact(text) != text
