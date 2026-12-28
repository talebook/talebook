"""Sensitive-data redaction helpers for MCP logs."""

import re


_TOKEN_RE = re.compile(r"tbmcp_[A-Za-z0-9_-]+")
_BEARER_RE = re.compile(r"(?i)(bearer\s+)[^\s\"',}]+")
_SECRET_FIELD_RE = re.compile(
    r"(?i)(\"?(?:password|token|captcha_code|authorization)\"?\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,}]+)"
)


def redact_text(value):
    text = str(value or "")
    text = _TOKEN_RE.sub("tbmcp_<redacted>", text)
    text = _BEARER_RE.sub(r"\1<redacted>", text)
    text = _SECRET_FIELD_RE.sub(r"\1<redacted>", text)
    return text
