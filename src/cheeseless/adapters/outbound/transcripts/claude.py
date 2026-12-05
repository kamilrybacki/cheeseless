"""Claude Code session jsonl -> role-event drafts. Thinking blocks are never forwarded."""

from __future__ import annotations

import json
from typing import Any

from cheeseless.adapters.outbound.transcripts.common import (
    TranscriptFormat,
    decode,
    find_claude,
    stamp,
    text_of,
    unknown,
)
from cheeseless.domain import role_events as ev

_SPEAKERS = ("user", "assistant")


def parse(record: str) -> list[ev.Draft]:
    doc = decode(record)
    if doc is None:
        return unknown(record, "invalid")
    kind = doc.get("type")
    if kind not in _SPEAKERS:
        return unknown(record, kind if kind is not None else "untyped")
    message = doc.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    ts = stamp(doc)
    speaker = str(kind)
    if isinstance(content, str):
        return [ev.message(speaker, content, ts)]
    if not isinstance(content, list):
        return unknown(record, kind)
    drafts: list[ev.Draft] = []
    for block in content:
        made = _block(speaker, block, ts)
        if made is None:
            return unknown(record, block.get("type") if isinstance(block, dict) else "block")
        drafts.extend(made)
    return drafts


def _block(speaker: str, block: Any, ts: str | None) -> list[ev.Draft] | None:
    if not isinstance(block, dict):
        return None
    kind = block.get("type")
    if kind == "thinking" or kind == "redacted_thinking":
        return []
    if kind == "text":
        return [ev.message(speaker, text_of(block.get("text")), ts)]
    if kind == "tool_use":
        raw = json.dumps(block.get("input", {}), ensure_ascii=False, default=str)
        return [ev.tool_call(text_of(block.get("id")), text_of(block.get("name")), raw, ts)]
    if kind == "tool_result":
        return [
            ev.tool_result(
                text_of(block.get("tool_use_id")),
                _result_text(block.get("content")),
                block.get("is_error") is True,
                ts,
            )
        ]
    return None


def _result_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = [
        text_of(item.get("text"))
        for item in content
        if isinstance(item, dict) and item.get("type") == "text"
    ]
    return "\n".join(parts)


FORMAT = TranscriptFormat("claude-jsonl", parse, find_claude)
