"""Allowlisted location labels for DLP hits (ADR 0007).

A location says *where* in a message a fingerprint matched: message index, role and
block type. It is built only from fixed allowlists and integers, never from the
matched bytes or from provider-supplied free text, so it is safe to log.
"""

from __future__ import annotations

OTHER = "other"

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
