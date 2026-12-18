"""Shared fixture builders for toolledger tests."""

from __future__ import annotations

import json
from pathlib import Path

PLANTED_SECRET = "sk-plantedsecretvalue1234567890abcdef"
PLANTED_TOKEN = "ghp_plantedtokenvalue1234567890abcdef"
PLANTED_URL_PASSWORD = "planted-url-password-123"


def write_json(path: Path, data: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
