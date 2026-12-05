"""Allowlisted location labels for DLP hits (ADR 0007).

A location says *where* in a message a fingerprint matched: message index, role and
block type. It is built only from fixed allowlists and integers, never from the
matched bytes or from provider-supplied free text, so it is safe to log.
"""

from __future__ import annotations

OTHER = "other"
# A hit found only by the raw-byte pass over the whole request body.
RAW = "raw"
# A hit in an object key of a decoded request body.
KEY = "key"

_TOP_KEYS = frozenset({"system", "tools", "tool_choice", "metadata", "model", "thinking"})

_ROLES = frozenset({"user", "assistant", "system", "tool"})
_BLOCKS = frozenset({"text", "thinking", "tool_use", "tool_result", "image", "document"})


def _role(role: object) -> str:
    return role if isinstance(role, str) and role in _ROLES else OTHER


def _block(block: object) -> str:
    return block if isinstance(block, str) and block in _BLOCKS else OTHER


def request_location(message: int, role: object, block: object) -> str:
    """Location of a request-side match, e.g. ``message=0 role=user block=text``."""
    return f"message={message} role={_role(role)} block={_block(block)}"


def response_location(block: object) -> str:
    """Location of a response-side match, e.g. ``block=text``."""
    return f"block={_block(block)}"


def relay_location(count: int) -> str:
    """Location of a request blocked for its count of newly tolerated relay k-grams."""
    return f"relay kgrams={count}"


def top_location(key: object) -> str:
    """Location of a match in a top-level request field other than ``messages``."""
    return f"top={key}" if isinstance(key, str) and key in _TOP_KEYS else OTHER
