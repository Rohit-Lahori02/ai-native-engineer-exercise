"""Keep tool responses small enough for every client we support."""
from __future__ import annotations

import json

# Some clients cut off or refuse large tool results. Stay well under the smallest limit we have seen.
MAX_RESPONSE_CHARS = 15_000
DEFAULT_LIMIT = 20
MAX_LIMIT = 50


def clamp_limit(limit: int | None) -> int:
    if not limit or limit < 1:
        return DEFAULT_LIMIT
    return min(limit, MAX_LIMIT)


def sent_size(payload: dict) -> int:
    """Length of the text the client receives. The MCP SDK sends dict results as indented JSON,
    so measure that, not the compact form (which is roughly 15% smaller)."""
    return len(json.dumps(payload, ensure_ascii=False, indent=2))


def fit(payload: dict, key: str = "results") -> dict:
    """Trim the list under `key` until the serialized payload fits the size budget.

    Callers that page must advance by the number of items left after trimming, not by the limit
    they asked for, or the trimmed items are never returned.
    """
    items = payload.get(key) or []
    while items and sent_size(payload) > MAX_RESPONSE_CHARS:
        items.pop()
    return payload
