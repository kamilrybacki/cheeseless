"""Byte spans of the content blocks in a Messages API request body.

The raw-byte DLP pass hashes the body as it travels, escapes and separators included.
A tolerated tool_result must cover its own bytes there, and only those: searching the
body for the block's text would also match the same bytes in another block and let
a short tool_result tolerate a leak elsewhere. This walks the JSON once and records
where each ``messages[i].content[j]`` object starts and ends.

The body is decoded as latin-1, which maps every byte to one character, so string
offsets are byte offsets. JSON structure is ASCII, so non-ASCII bytes can only sit
inside strings, which the stdlib scanner skips whole. Anything unexpected yields no
spans, so a tool_result without a span gets no raw tolerance (fails closed).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from json.scanner import make_scanner

Span = tuple[int, int]

_WHITESPACE = " \t\n\r"
# typeshed types make_scanner as a class taking itself; it takes a JSONDecoder.
_SCAN: Callable[[str, int], tuple[object, int]] = make_scanner(
    json.JSONDecoder(strict=False)  # type: ignore[arg-type]
)


class _Malformed(Exception):
    pass


def _skip_ws(text: str, at: int) -> int:
    while at < len(text) and text[at] in _WHITESPACE:
        at += 1
    return at


def _expect(text: str, at: int, char: str) -> int:
    at = _skip_ws(text, at)
    if at >= len(text) or text[at] != char:
        raise _Malformed
    return at + 1


def _scan(text: str, at: int) -> tuple[object, int]:
    try:
        value, end = _SCAN(text, _skip_ws(text, at))
    except (StopIteration, ValueError, RecursionError) as error:
        raise _Malformed from error
    return value, int(end)


def _members(text: str, at: int) -> list[tuple[str, int]]:
    """(key, value start) of each member of the object opening at ``at``.

    The last entry is ``("", end)``, the offset just past the closing brace.
    """
    at = _skip_ws(text, _expect(text, at, "{"))
    if at < len(text) and text[at] == "}":
        return [("", at + 1)]
    members: list[tuple[str, int]] = []
    while True:
        key, at = _scan(text, at)
        if not isinstance(key, str):
            raise _Malformed
        at = _skip_ws(text, _expect(text, at, ":"))
        members.append((key, at))
        _value, at = _scan(text, at)
        at = _skip_ws(text, at)
        if at < len(text) and text[at] == ",":
            at += 1
            continue
        members.append(("", _expect(text, at, "}")))
        return members


def _elements(text: str, at: int) -> list[Span]:
    """The span of each element of the array opening at ``at``."""
    at = _skip_ws(text, _expect(text, at, "["))
    if at < len(text) and text[at] == "]":
        return []
    spans: list[Span] = []
    while True:
        start = _skip_ws(text, at)
        _value, end = _scan(text, start)
        spans.append((start, end))
        at = _skip_ws(text, end)
        if at < len(text) and text[at] == ",":
            at += 1
            continue
        _expect(text, at, "]")
        return spans


def _value_of(members: list[tuple[str, int]], name: str) -> int | None:
    found = [at for key, at in members[:-1] if key == name]
    return found[0] if len(found) == 1 else None


def block_spans(body: bytes) -> dict[tuple[int, int], Span]:
    """``(message, block) -> (start, end)`` byte span of each content block object."""
    text = body.decode("latin-1")
    spans: dict[tuple[int, int], Span] = {}
    try:
        members = _members(text, 0)
        if _skip_ws(text, members[-1][1]) != len(text):
            return {}
        messages = _value_of(members, "messages")
        if messages is None or text[messages] != "[":
            return {}
        for index, (start, _end) in enumerate(_elements(text, messages)):
            if text[start] != "{":
                continue
            content = _value_of(_members(text, start), "content")
            if content is None or text[content] != "[":
                continue
            for block, span in enumerate(_elements(text, content)):
                spans[(index, block)] = span
    except _Malformed:
        return {}
    return spans
