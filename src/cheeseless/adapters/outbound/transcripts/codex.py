"""Codex rollout jsonl -> role-event drafts. Reasoning items are never forwarded."""

from __future__ import annotations

from typing import Any

from cheeseless.adapters.outbound.transcripts.common import (
    TranscriptFormat,
    decode,
    find_codex,
    stamp,
    text_of,
    unknown,
)
from cheeseless.domain import role_events as ev

_SILENT = frozenset({"event_msg", "turn_context"})
_SPEAKERS = ("user", "assistant")


def parse(record: str) -> list[ev.Draft]:
    doc = decode(record)
    if doc is None:
        return unknown(record, "invalid")
    kind = doc.get("type")
    ts = stamp(doc)
    if kind == "session_meta":
        return [ev.status("started", "", ts)]
    if kind in _SILENT:
        return []
    payload = doc.get("payload")
    if kind != "response_item" or not isinstance(payload, dict):
        return unknown(record, kind if kind is not None else "untyped")
    made = _item(payload, ts)
    return made if made is not None else unknown(record, payload.get("type", "item"))


def _item(payload: dict[str, Any], ts: str | None) -> list[ev.Draft] | None:
    kind = payload.get("type")
    if kind == "reasoning":
        return []
    if kind == "message":
        role = payload.get("role")
        if role not in _SPEAKERS:
            return None
        return [ev.message(str(role), _joined(payload.get("content")), ts)]
    if kind == "function_call":
        call = ev.tool_call(
            text_of(payload.get("call_id")),
            text_of(payload.get("name")),
            text_of(payload.get("arguments")),
            ts,
        )
        return [call]
    if kind == "function_call_output":
        output = ev.tool_result(
            text_of(payload.get("call_id")), text_of(payload.get("output")), False, ts
        )
        return [output]
    return None


def _joined(content: object) -> str:
    if not isinstance(content, list):
        return ""
    return "\n".join(text_of(i.get("text")) for i in content if isinstance(i, dict))


FORMAT = TranscriptFormat("codex-rollout", parse, find_codex)
