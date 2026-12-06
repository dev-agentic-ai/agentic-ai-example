"""Secret redaction applied to Jenkins logs before any LLM sees them."""

import re

REDACTED = "[REDACTED]"

# Whole-match secrets: the entire match is replaced.
_TOKEN_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),  # AWS access key id
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),  # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),  # GitHub fine-grained PAT
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"),  # OpenAI / Anthropic style keys
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),  # Google API key
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),  # Slack tokens
]

# "Authorization: Bearer abc" -> keep the prefix, hide the credential.
_AUTH_HEADER = re.compile(r"(?i)(authorization\s*:\s*(?:bearer|basic)\s+)\S+")

# "https://user:pass@host" -> hide the password.
_URL_CREDENTIALS = re.compile(r"(?i)(https?://[^/\s:@]+:)[^/\s@]+(@)")

# "db_password=hunter2", "api-key: abc" -> keep the name, hide the value.
_KEY_VALUE = re.compile(
    r"(?i)(\b[\w.\-]*(?:password|passwd|pwd|secret|token|api[_\-]?key|access[_\-]?key)[\w.\-]*"
    r"\s*[=:]\s*)([\"']?)[^\s\"']+\2"
)


def redact_secrets(text: str) -> str:
    """Mask common credentials in ``text``.

    This is a best-effort baseline, not a guarantee: it reduces what leaves
    your network, but you should still keep secrets out of build logs.
    """
    if not text:
        return text
    for pattern in _TOKEN_PATTERNS:
        text = pattern.sub(REDACTED, text)
    text = _AUTH_HEADER.sub(rf"\1{REDACTED}", text)
    text = _URL_CREDENTIALS.sub(rf"\1{REDACTED}\2", text)
    text = _KEY_VALUE.sub(rf"\1{REDACTED}", text)
    return text
