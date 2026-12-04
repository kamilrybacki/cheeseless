"""Byte spans of request content blocks bound the raw-pass tolerance (ADR 0007).

All bodies here are SYNTHETIC.
"""

from __future__ import annotations

import json

from cheeseless.domain.block_spans import block_spans


def _blocks(body: bytes) -> dict[tuple[int, int], bytes]:
    return {key: body[start:end] for key, (start, end) in block_spans(body).items()}


def test_each_block_maps_to_its_own_object_bytes() -> None:
    document = {
        "model": "m",
        "messages": [
            {"role": "user", "content": "plain"},
            {"role": "assistant", "content": [{"type": "text", "text": "a"}, {"type": "x"}]},
            {"role": "user", "content": [{"type": "tool_result", "content": 'b\n"c"'}]},
        ],
    }
    for separators in ((",", ":"), (", ", ": ")):
        body = json.dumps(document, separators=separators, indent=None).encode()
        found = _blocks(body)
        assert set(found) == {(1, 0), (1, 1), (2, 0)}
        for (message, block), raw in found.items():
            assert json.loads(raw) == document["messages"][message]["content"][block]  # type: ignore[index]


def test_whitespace_and_non_ascii_strings_keep_byte_offsets() -> None:
    body = '\n{ "messages" : [ { "content" : [ {"t": "zażółć ☃"} , {"t": 1} ] } ] }\n'.encode()
    found = _blocks(body)
    assert found[(0, 0)] == '{"t": "zażółć ☃"}'.encode()
    assert found[(0, 1)] == b'{"t": 1}'


def test_unexpected_input_yields_no_spans() -> None:
    for body in (
        b"",
        b"not json",
        b'{"messages": []} trailing',
        b'\xef\xbb\xbf{"messages": [{"content": [{}]}]}',
        b'{"messages": [{"content": [{}]}',
        b'{"messages": [{"content": [{}]}], "messages": []}',
        b"[1, 2]",
    ):
        assert block_spans(body) == {}, body


def test_messages_without_block_arrays_are_skipped() -> None:
    body = b'{"messages": [1, {"content": "s"}, {"content": [{"a": 1}]}]}'
    assert set(block_spans(body)) == {(2, 0)}
