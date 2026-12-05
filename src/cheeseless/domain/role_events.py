"""The role-event-v1 wire format: a closed, bounded, redacted view of one role transcript.

Pure domain: no I/O. Parsers (outbound adapters) produce a ``Draft`` per transcript
record; ``encode_event`` redacts, truncates and serialises it as exactly one JSON line of
at most ``MAX_LINE_BYTES``. Raw records never reach the wire: unknown records become a
``status`` draft with a fixed, short detail.
"""

import json
import re
from dataclasses import dataclass
from enum import StrEnum

from cheeseless.domain.redact import redact_text

SCHEMA = "role-event-v1"
MAX_LINE_BYTES = 12 * 1024
# DEL, C1 controls, bidi marks/overrides/isolates, line/paragraph separators: JSON leaves
# them raw, but a terminal acts on them. They only occur inside strings, so escaping is safe.
_UNSAFE_CHARS = re.compile("[\u007f-\u009f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]")
MAX_INPUT_CHARS = 4000
MAX_OUTPUT_CHARS = 8000
MAX_TEXT_CHARS = 8000
MAX_DETAIL_CHARS = 200
MAX_NAME_CHARS = 200

_TS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")
_SPEAKERS = ("assistant", "user")
_STATUSES = ("started", "idle", "exited", "unknown_record", "no_transcript")


class Role(StrEnum):
    TEST_WRITER = "test-writer"
    CODER = "coder"


class Kind(StrEnum):
    MESSAGE = "message"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    STATUS = "status"


@dataclass(frozen=True, slots=True)
class Draft:
    """One normalised transcript record, before redaction, bounds, seq and ts."""

    kind: Kind
    text: str = ""
    speaker: str = ""
    tool_call_id: str = ""
    tool: str = ""
    is_error: bool = False
    status: str = ""
    ts: str | None = None


def message(speaker: str, text: str, ts: str | None = None) -> Draft:
    if speaker not in _SPEAKERS:
        raise ValueError("speaker must be assistant or user")
    return Draft(Kind.MESSAGE, text=_coerce(text), speaker=speaker, ts=ts)


def tool_call(tool_call_id: str, tool: str, input_text: str, ts: str | None = None) -> Draft:
    return Draft(
        Kind.TOOL_CALL,
        text=_coerce(input_text),
        tool_call_id=_coerce(tool_call_id),
        tool=_coerce(tool),
        ts=ts,
    )


def tool_result(tool_call_id: str, output: str, is_error: bool, ts: str | None = None) -> Draft:
    return Draft(
        Kind.TOOL_RESULT,
        text=_coerce(output),
        tool_call_id=_coerce(tool_call_id),
        is_error=bool(is_error),
        ts=ts,
    )


def status(name: str, detail: str, ts: str | None = None) -> Draft:
    if name not in _STATUSES:
        raise ValueError("unknown status name")
    return Draft(Kind.STATUS, text=_coerce(detail), status=name, ts=ts)


def valid_ts(value: object) -> bool:
    return isinstance(value, str) and _TS.fullmatch(value) is not None


def encode_event(draft: Draft, *, seq: int, ts: str, role: Role) -> str:
    """Serialise ``draft`` as one role-event-v1 line (no trailing newline)."""
    if seq < 1:
        raise ValueError("seq must be a positive integer")
    if not valid_ts(ts):
        raise ValueError("ts must be an ISO 8601 timestamp")
    cuts: list[bool] = []
    body = _body(draft, cuts)
    event: dict[str, object] = {
        "schema": SCHEMA,
        "seq": seq,
        "ts": ts,
        "role": role.value,
        "kind": draft.kind.value,
        **body,
    }
    truncated = any(cuts)
    line = _dumps(event, truncated)
    while len(line.encode("utf-8")) > MAX_LINE_BYTES:
        excess = len(line.encode("utf-8")) - MAX_LINE_BYTES
        field = _largest_text_field(event)
        value = str(event[field])
        event[field] = value[: max(0, len(value) - max(excess, 1))]
        truncated = True
        line = _dumps(event, truncated)
    return line


def _body(draft: Draft, cuts: list[bool]) -> dict[str, object]:
    if draft.kind is Kind.MESSAGE:
        return {"speaker": draft.speaker, "text": _clean(draft.text, MAX_TEXT_CHARS, cuts)}
    if draft.kind is Kind.TOOL_CALL:
        return {
            "tool_call_id": _clean(draft.tool_call_id, MAX_NAME_CHARS, cuts),
            "tool": _clean(draft.tool, MAX_NAME_CHARS, cuts),
            "input": _clean(draft.text, MAX_INPUT_CHARS, cuts),
        }
    if draft.kind is Kind.TOOL_RESULT:
        return {
            "tool_call_id": _clean(draft.tool_call_id, MAX_NAME_CHARS, cuts),
            "output": _clean(draft.text, MAX_OUTPUT_CHARS, cuts),
            "is_error": draft.is_error,
        }
    return {"status": draft.status, "detail": _clean(draft.text, MAX_DETAIL_CHARS, cuts)}


_SCAN_FACTOR = 4  # redaction sees at most this many field limits of input
_EDGE_MARGIN = 256  # a cut input is pulled back to whitespace within this margin


def _bound_input(text: str, limit: int) -> tuple[str, bool]:
    """Cap what the redactor sees; cut back to whitespace so a secret is never split at the edge."""
    cap = limit * _SCAN_FACTOR + _EDGE_MARGIN
    if len(text) <= cap:
        return text, False
    head = text[:cap]
    edge = max(head.rfind(" ", cap - _EDGE_MARGIN), head.rfind("\n", cap - _EDGE_MARGIN))
    return (head[:edge] if edge > 0 else head), True


def _clean(text: str, limit: int, cuts: list[bool]) -> str:
    """Bound, redact, then truncate, so a secret cannot survive as a cut prefix."""
    bounded, capped = _bound_input(text, limit)
    out = redact_text(_scrub(bounded))
    if capped:
        cuts.append(True)
    if len(out) > limit:
        cuts.append(True)
        return out[:limit]
    return out


def _scrub(text: str) -> str:
    return text.encode("utf-8", "replace").decode("utf-8")


def _coerce(value: object) -> str:
    return value if isinstance(value, str) else ""


def _dumps(event: dict[str, object], truncated: bool) -> str:
    payload = {**event, "truncated": True} if truncated else event
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return _UNSAFE_CHARS.sub(lambda m: f"\\u{ord(m.group(0)):04x}", encoded)


def _largest_text_field(event: dict[str, object]) -> str:
    candidates = ("text", "input", "output", "detail", "tool", "tool_call_id")
    present = [name for name in candidates if isinstance(event.get(name), str)]
    return max(present, key=lambda name: len(str(event[name])))
