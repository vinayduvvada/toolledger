"""Plaintext secret detection that reports metadata only, never values."""

from __future__ import annotations

import re

# Key names that suggest the value is a credential.
SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|access[_-]?token|auth[_-]?token|refresh[_-]?token|"
    r"client[_-]?secret|private[_-]?key|password|passwd|credential|"
    r"secret|token|authorization)",
    re.IGNORECASE,
)

# Well known credential shapes, checked against values in memory only.
VALUE_PATTERNS = [
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer_token", re.compile(r"^Bearer\s+\S+", re.IGNORECASE)),
    ("api_key", re.compile(r"^sk-(ant-)?[A-Za-z0-9_-]{8,}")),
    ("api_key", re.compile(r"^AIza[A-Za-z0-9_-]{10,}")),
    ("token", re.compile(r"^gh[pousr]_[A-Za-z0-9]{8,}")),
    ("token", re.compile(r"^github_pat_[A-Za-z0-9_]{8,}")),
    ("token", re.compile(r"^glpat-[A-Za-z0-9_-]{8,}")),
    ("token", re.compile(r"^xox[baprs]-[A-Za-z0-9-]{8,}")),
    ("credential", re.compile(r"^AKIA[A-Z0-9]{16}$")),
]

PLACEHOLDER_VALUES = {
    "",
    "changeme",
    "change-me",
    "example",
    "placeholder",
    "replace-me",
    "todo",
    "xxx",
    "xxxx",
    "your-api-key",
    "your_api_key",
    "your-token",
    "your_token",
}


def length_class(value: str) -> str:
    if len(value) < 8:
        return "short"
    if len(value) < 32:
        return "medium"
    return "long"


def is_placeholder(value: str) -> bool:
    text = value.strip()
    lowered = text.lower()
    if lowered in PLACEHOLDER_VALUES:
        return True
    if text.startswith(("${", "$", "<", "{{", "env:", "op://")):
        return True
    if "your-" in lowered or "your_" in lowered or "replace" in lowered:
        return True
    return False


def _type_from_key(key: str) -> str:
    lowered = key.lower()
    if "password" in lowered or "passwd" in lowered:
        return "password"
    if "api" in lowered and "key" in lowered:
        return "api_key"
    if "private" in lowered and "key" in lowered:
        return "private_key"
    if "token" in lowered:
        return "token"
    if "authorization" in lowered:
        return "bearer_token"
    return "credential"


def classify_secret(key: str, value: object) -> tuple[str, str] | None:
    # Returns (secret_type, length_class) or None. The value is never returned.
    if value is None or isinstance(value, bool):
        return None
    text = value if isinstance(value, str) else str(value)
    stripped = text.strip()
    if stripped.lower().startswith("bearer "):
        stripped = stripped[7:].strip()
    if not stripped or is_placeholder(stripped):
        return None
    for secret_type, pattern in VALUE_PATTERNS:
        if pattern.search(text.strip()):
            return secret_type, length_class(text.strip())
    if SECRET_KEY_RE.search(key):
        return _type_from_key(key), length_class(text.strip())
    return None
