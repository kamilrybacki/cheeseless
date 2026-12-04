"""Event-gated decoding of provider SSE response streams (ADR 0007).

Raw-byte scanning cannot see a fingerprint that the provider splits across
``content_block_delta`` events: each delta is its own JSON-escaped ``data:`` line.
This gate decodes every complete SSE event, scans the decoded text per content
block, and only then releases the event's bytes. A decoded literal hit withholds
the event that completes it, so a match never reaches the agent.

Events that arrive while a ``tool_use`` block is open are held, not released, until
that block's decoded input has been scanned at ``content_block_stop``. Memory is
bounded: one event (``SSE_EVENT_LIMIT`` bytes), one tool-input buffer per block
(``SSE_TOOL_INPUT_LIMIT`` characters, overflow is fatal), held bytes
(``SSE_HOLD_LIMIT``, overflow is fatal) and ``SSE_BLOCK_LIMIT`` live block indices.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Any

from cheeseless.domain.dlp import DlpScanner, ScanHit
from cheeseless.domain.hit_location import OTHER, response_location

SSE_EVENT_LIMIT = 4 * 1024 * 1024
SSE_TOOL_INPUT_LIMIT = 1024 * 1024
SSE_BLOCK_LIMIT = 64
SSE_HOLD_LIMIT = 8 * 1024 * 1024

_BLANK_LINE = re.compile(rb"\r?\n\r?\n")
_LINE_END = re.compile(rb"\r?\n")
_DECODED_FIELDS = {"text_delta": "text", "thinking_delta": "thinking"}
_TOOL_DELTA = "input_json_delta"
_TOOL_BLOCK = "tool_use"
_BLOCK_KINDS = {"text": "text", "thinking": "thinking", _TOOL_BLOCK: "tool_use"}
_PARTIAL_STOP = "sse-tool-json-partial"
_PARTIAL_EOF = "sse-tool-json-partial-eof"
_SIMPLE_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_HEX = frozenset("0123456789abcdefABCDEF")


def iter_leaves(value: Any, location: str) -> Iterator[tuple[str, str]]:
    """Every string leaf of a decoded JSON value, with its dotted location."""
    if isinstance(value, str):
        yield location, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from iter_leaves(item, f"{location}.{key}")
    elif isinstance(value, list):
        for position, item in enumerate(value):
            yield from iter_leaves(item, f"{location}[{position}]")


def _decode_literal(body: str) -> str:
    """Decode the inside of one JSON string literal, one escape at a time.

    Never fails open to the raw form: a malformed escape (``\\q``) keeps its character
    and drops the backslash, as a lenient parser downstream would; a cut final escape is
    dropped. Every valid escape around it is still decoded, and surrogate pairs are joined.
    """
    out: list[str] = []
    position = 0
    while position < len(body):
        char = body[position]
        if char != "\\" or position + 1 >= len(body):
            if char != "\\":
                out.append(char)
            position += 1
            continue
        code = body[position + 1]
        digits = body[position + 2 : position + 6]
        if code == "u" and len(digits) == 4 and set(digits) <= _HEX:
            out.append(chr(int(digits, 16)))
            position += 6
        elif code == "u" and set(digits) <= _HEX and position + 2 + len(digits) == len(body):
            position = len(body)  # an escape cut off by the end of the input
        else:
            out.append(_SIMPLE_ESCAPES.get(code, code))
            position += 2
    text = "".join(out)
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


def partial_string_literals(document: str) -> Iterator[str]:
    """Every string literal of a JSON text that may be cut off, decoded.

    Outside a string a double quote always opens one, so the literals are found
    without parsing the structure. A trailing unterminated literal is included.
    """
    start: int | None = None
    escaped = False
    for position, char in enumerate(document):
        if start is None:
            if char == '"':
                start = position + 1
        elif escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"':
            yield _decode_literal(document[start:position])
            start = None
    if start is not None and start < len(document):
        yield _decode_literal(document[start:])


def _text_bytes(text: str) -> bytes:
    return text.encode("utf-8", "surrogatepass")


def _data_of(event: bytes) -> bytes | None:
    """The joined ``data:`` payload of one SSE event, or None when it has none."""
    parts: list[bytes] = []
    for line in _LINE_END.split(event):
        if line.startswith(b"data:"):
            value = line[5:]
            parts.append(value[1:] if value.startswith(b" ") else value)
    if not parts:
        return None
    return b"\n".join(parts)


@dataclass
class _Block:
    tail: bytes = b""
    kind: str = OTHER
    tool: bool = False
    tool_json: list[str] = field(default_factory=list)
    tool_size: int = 0


class SseGate:
    """Holds each SSE event until its decoded content has been scanned."""

    def __init__(self, scanner: DlpScanner) -> None:
        self._scanner = scanner
        self._pending = bytearray()
        self._blocks: dict[int, _Block] = {}
        self._warnings: list[ScanHit] = []
        self._hit: ScanHit | None = None
        self._closed = False
        self._echo: set[int] = set()
        self._held = bytearray()

    @property
    def hit(self) -> ScanHit | None:
        """The fatal hit, if any. Once set, nothing further is released."""
        return self._hit

    @property
    def warnings(self) -> tuple[ScanHit, ...]:
        """Distinct k-gram warnings (first occurrence per fingerprint)."""
        return tuple(self._warnings)

    @property
    def echo_hashes(self) -> frozenset[int]:
        """Fingerprint k-gram hashes seen in the response, only if it ended clean.

        A literal hit or a protocol cap makes the response untrustworthy, so nothing
        is learned from it (ADR 0007).
        """
        if self._hit is not None:
            return frozenset()
        return frozenset(self._echo)

    def feed(self, chunk: bytes) -> bytes:
        """Consume raw bytes and return the complete events that are clean."""
        if self._closed or self._hit is not None:
            return b""
        self._pending.extend(chunk)
        released = bytearray()
        while True:
            match = _BLANK_LINE.search(self._pending)
            if match is None:
                break
            if match.end() > SSE_EVENT_LIMIT:
                # Checked before the event is copied or processed (finding 4).
                self._fatal("sse-event-cap")
                return b""
            event = bytes(self._pending[: match.end()])
            del self._pending[: match.end()]
            self._process(event)
            if self._hit is not None:
                return b""
            if self._tool_open():
                self._held.extend(event)
                if len(self._held) > SSE_HOLD_LIMIT:
                    # Checked before any release, so a stop event in this same
                    # feed cannot drain an over-limit hold (finding 4).
                    self._fatal("sse-hold-cap")
                    return b""
            else:
                released.extend(self._held)
                self._held.clear()
                released.extend(event)
        if len(self._pending) > SSE_EVENT_LIMIT:
            self._fatal("sse-event-cap")
            return b""
        return bytes(released)

    def close(self) -> bytes:
        """End of body: decode the trailing event and flush unterminated tool input."""
        if self._closed:
            return b""
        self._closed = True
        if self._hit is not None:
            return b""
        released = bytes(self._pending)
        self._pending.clear()
        if released:
            self._process(released)
        for index in list(self._blocks):
            self._finish(self._blocks.pop(index), at_eof=True)
        if self._hit is not None:
            return b""
        held = bytes(self._held)
        self._held.clear()
        return held + released

    # -- event dispatch -------------------------------------------------------

    def _process(self, event: bytes) -> None:
        data = _data_of(event)
        if data is None:
            return
        try:
            obj = json.loads(data)
        except ValueError:
            return  # malformed JSON: the raw path has already scanned these bytes
        if not isinstance(obj, dict):
            return
        index = obj.get("index")
        if not isinstance(index, int) or isinstance(index, bool):
            return
        kind = obj.get("type")
        if kind == "content_block_start":
            self._start(index, obj.get("content_block"))
        elif kind == "content_block_delta":
            self._delta(index, obj.get("delta"))
        elif kind == "content_block_stop":
            state = self._blocks.pop(index, None)
            if state is not None:
                self._finish(state)

    def _start(self, index: int, block: object) -> None:
        if not isinstance(block, dict):
            return
        if index in self._blocks:
            # Fail closed: replacing an open block would drop its unscanned input.
            self._fatal("sse-block-restart")
            return
        state = self._open(index)
        if state is None:
            return
        state.tool = block.get("type") == _TOOL_BLOCK
        state.kind = _BLOCK_KINDS.get(str(block.get("type")), OTHER)
        body = {key: value for key, value in block.items() if key != "type"}
        for _location, text in iter_leaves(body, "content_block"):
            self._feed_tail(state, _text_bytes(text))

    def _delta(self, index: int, delta: object) -> None:
        if not isinstance(delta, dict):
            return
        kind = delta.get("type")
        if kind in _DECODED_FIELDS:
            value = delta.get(_DECODED_FIELDS[kind])
            state = self._open(index)
            if state is not None and isinstance(value, str):
                state.kind = _BLOCK_KINDS[_DECODED_FIELDS[kind]]
                self._feed_tail(state, _text_bytes(value))
        elif kind == _TOOL_DELTA:
            partial = delta.get("partial_json")
            state = self._open(index)
            if state is not None and isinstance(partial, str):
                state.tool = True
                state.kind = _BLOCK_KINDS[_TOOL_BLOCK]
                self._feed_tail(state, _text_bytes(partial))
                self._buffer_tool(state, partial)

    # -- scanning -------------------------------------------------------------

    def _open(self, index: int) -> _Block | None:
        state = self._blocks.get(index)
        if state is not None:
            return state
        if len(self._blocks) >= SSE_BLOCK_LIMIT:
            self._fatal("sse-block-cap")
            return None
        state = _Block()
        self._blocks[index] = state
        return state

    def _feed_tail(self, state: _Block, data: bytes) -> None:
        """Scan ``data`` with the block's rolling tail so windows may span events."""
        window = state.tail + data
        self._scan(window, state.kind)
        keep = self._scanner.holdback
        state.tail = window[-keep:] if keep > 0 else b""

    def _tool_open(self) -> bool:
        return any(state.tool for state in self._blocks.values())

    def _buffer_tool(self, state: _Block, partial: str) -> None:
        size = state.tool_size + len(partial)
        if size > SSE_TOOL_INPUT_LIMIT:
            # Fail closed: an undecodable tool input is never released unscanned.
            self._fatal("sse-tool-input-cap")
            return
        state.tool_size = size
        state.tool_json.append(partial)

    def _finish(self, state: _Block, *, at_eof: bool = False) -> None:
        """Decode a completed tool input and scan each of its string leaves."""
        if not state.tool or not state.tool_json:
            return
        document = "".join(state.tool_json)
        state.tool_json = []
        if not document.strip():
            return  # a tool call without arguments streams an empty input: it is {}
        try:
            value = json.loads(document)
        except ValueError:
            # A truncated input (max_tokens, an aborted stream) does not decode. Its
            # raw bytes were already scanned as they arrived; now scan every string
            # literal it holds, decoded, so nothing is released unscanned.
            self._scan_partial(document, state.kind, at_eof=at_eof)
            return
        for _location, text in iter_leaves(value, "tool_input"):
            self._scan(_text_bytes(text), state.kind)

    def _scan_partial(self, document: str, kind: str, *, at_eof: bool) -> None:
        for text in partial_string_literals(document):
            self._scan(_text_bytes(text), kind)
        if self._hit is not None:
            return
        notice = ScanHit("protocol", _PARTIAL_EOF if at_eof else _PARTIAL_STOP)
        if all(seen.fingerprint_id != notice.fingerprint_id for seen in self._warnings):
            self._warnings.append(notice)

    def _scan(self, data: bytes, kind: str) -> None:
        if self._hit is not None or not data:
            return
        self._echo.update(self._scanner.kgram_hits(data))
        hit = self._scanner.scan(data)
        if hit is None:
            return
        located = replace(hit, location=response_location(kind))
        if located.rule == "kgram":
            if all(seen.fingerprint_id != located.fingerprint_id for seen in self._warnings):
                self._warnings.append(located)
            return
        self._hit = located
        self._pending.clear()

    def _fatal(self, fingerprint_id: str) -> None:
        self._hit = ScanHit("protocol", fingerprint_id)
        self._pending.clear()


__all__ = [
    "SSE_BLOCK_LIMIT",
    "SSE_EVENT_LIMIT",
    "SSE_HOLD_LIMIT",
    "SSE_TOOL_INPUT_LIMIT",
    "SseGate",
    "iter_leaves",
    "partial_string_literals",
]
