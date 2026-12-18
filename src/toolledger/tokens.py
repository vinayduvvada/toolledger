"""Token cost estimation as honest ranges, plus the client deferral model.

Estimates come from serialized character counts divided by a
chars-per-token range. This is a heuristic, not a tokenizer count:
providers do not publish a tokenizer for every current model, and the
exact count depends on the model and on how each client frames tools.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

# Low estimate divides by more chars per token; high estimate by fewer.
CHARS_PER_TOKEN_LOW = 4.5
CHARS_PER_TOKEN_HIGH = 3.5

# A deferred tool still costs its name plus a small framing overhead.
STUB_OVERHEAD_CHARS_LOW = 4
STUB_OVERHEAD_CHARS_HIGH = 16

DEFERRAL_MODEL_AS_OF = "2026-12-17"

# How each client is modeled at turn zero, before the first prompt.
# Clients change this behavior; treat the model as dated assumptions.
DEFERRAL_MODEL = {
    "Claude Code": (
        "deferred",
        "Tool search defers full definitions; only name stubs load at turn zero.",
    ),
    "Cursor": (
        "deferred",
        "Tools load on demand; only name stubs are modeled at turn zero.",
    ),
    "VS Code": (
        "deferred",
        "Copilot virtual tools defer full definitions behind name stubs.",
    ),
    "Claude Desktop": (
        "full",
        "Full tool definitions are modeled as loaded at turn zero.",
    ),
    "Windsurf": (
        "full",
        "Full tool definitions are modeled as loaded at turn zero.",
    ),
    "Codex": (
        "unknown",
        "Turn-zero loading is not documented well enough to model; "
        "effective cost is reported from stub to full.",
    ),
}

DEFAULT_DEFERRAL = (
    "unknown",
    "Client turn-zero loading is unknown; effective cost is reported "
    "from stub to full.",
)


@dataclass(frozen=True)
class TokenRange:
    low: int
    high: int

    def __add__(self, other: "TokenRange") -> "TokenRange":
        return TokenRange(self.low + other.low, self.high + other.high)

    def to_dict(self) -> dict:
        return {"low": self.low, "high": self.high}


ZERO = TokenRange(0, 0)


def range_for_chars(chars: int) -> TokenRange:
    if chars <= 0:
        return ZERO
    return TokenRange(
        low=max(1, math.ceil(chars / CHARS_PER_TOKEN_LOW)),
        high=max(1, math.ceil(chars / CHARS_PER_TOKEN_HIGH)),
    )


def serialize_tool(tool: dict) -> str:
    # Only the parts a client puts in context are serialized.
    payload = {
        "name": tool.get("name", ""),
        "description": tool.get("description", "") or "",
        "inputSchema": tool.get("inputSchema") or tool.get("input_schema") or {},
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def estimate_tool(tool: dict) -> tuple[int, TokenRange]:
    chars = len(serialize_tool(tool))
    return chars, range_for_chars(chars)


def stub_range(tool_name: str) -> TokenRange:
    name_chars = len(tool_name)
    return TokenRange(
        low=max(1, math.ceil((name_chars + STUB_OVERHEAD_CHARS_LOW) / CHARS_PER_TOKEN_LOW)),
        high=max(
            1, math.ceil((name_chars + STUB_OVERHEAD_CHARS_HIGH) / CHARS_PER_TOKEN_HIGH)
        ),
    )


def deferral_for(client: str) -> tuple[str, str]:
    return DEFERRAL_MODEL.get(client, DEFAULT_DEFERRAL)


def effective_range(
    client: str, catalogue: TokenRange, stubs: TokenRange
) -> tuple[TokenRange, str]:
    # Returns the turn-zero range and the basis label for the report.
    mode, _note = deferral_for(client)
    if mode == "deferred":
        return stubs, "deferred_stubs"
    if mode == "full":
        return catalogue, "full_definitions"
    return TokenRange(stubs.low, catalogue.high), "unknown_stub_to_full"


def method_dict() -> dict:
    return {
        "estimation": {
            "kind": "chars_per_token_heuristic",
            "serialization": "compact JSON of name, description, and inputSchema",
            "chars_per_token_for_low_estimate": CHARS_PER_TOKEN_LOW,
            "chars_per_token_for_high_estimate": CHARS_PER_TOKEN_HIGH,
            "note": (
                "Ranges are estimates, not tokenizer counts. Exact counts "
                "depend on the model and client framing."
            ),
        },
        "deferral_model": {
            "as_of": DEFERRAL_MODEL_AS_OF,
            "caveat": "Clients change turn-zero tool loading; assumptions are dated.",
            "stub_overhead_chars": {
                "low": STUB_OVERHEAD_CHARS_LOW,
                "high": STUB_OVERHEAD_CHARS_HIGH,
            },
            "clients": {
                client: {"mode": mode, "note": note}
                for client, (mode, note) in DEFERRAL_MODEL.items()
            },
            "default": {"mode": DEFAULT_DEFERRAL[0], "note": DEFAULT_DEFERRAL[1]},
        },
    }
