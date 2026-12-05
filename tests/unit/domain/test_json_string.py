"""Raw offsets of a JSON string token's characters (ADR 0030)."""

from __future__ import annotations

import json

import pytest

from cheeseless.domain.json_string import char_offsets


@pytest.mark.parametrize(
    "value",
    ["", "plain", 'a\nb\t"q"\\', "żółw", "😀 smile", " ", "\x00\x1f", "a/b"],
)
@pytest.mark.parametrize("ascii_only", [True, False])
def test_offsets_map_every_character_of_a_dumped_string(value: str, ascii_only: bool) -> None:
    token = json.dumps(value, ensure_ascii=ascii_only).encode()
    offsets = char_offsets(token, value)
    assert offsets is not None
    assert len(offsets) == len(value) + 1
    assert offsets[-1] == len(token) - 1
    for index, char in enumerate(value):
        piece = b'"' + token[offsets[index] : offsets[index + 1]] + b'"'
        assert json.loads(piece) == char


@pytest.mark.parametrize(
    ("token", "value"),
    [
        (b'"\\u000a\\/"', "\n/"),
        (b'"\\ud83d\\ude00"', "\U0001f600"),
        (b'"\\ud83d"', "\ud83d"),
        (b'"\\ud83dx"', "\ud83dx"),
    ],
)
def test_non_canonical_escapes_decode_like_json(token: bytes, value: str) -> None:
    assert json.loads(token) == value
    assert char_offsets(token, value) is not None


@pytest.mark.parametrize(
    ("token", "value"),
    [
        (b'"abc"', "abd"),
        (b"abc", "abc"),
        (b'"a', "a"),
        (b'"\\x"', "x"),
        (b'"\\u12"', "\u0012"),
        (b'"\\"', '"'),
        (b'"\xff"', "\xff"),
        (b'"\xc3"', "\xc3"),
        (b'"\x80"', "\x80"),
    ],
)
def test_a_token_that_is_not_the_string_maps_nothing(token: bytes, value: str) -> None:
    assert char_offsets(token, value) is None
