"""A mid-conversation system message relays the agent's own output (ADR 0026).

Agent harnesses inject ``role=system`` messages mid-conversation that carry file and
tool output the agent produced, the same bytes a ``tool_result`` carries. Such a text
block gets the tool_result budget: a few convergent k-grams only warn; a literal
sentinel or ``TOOL_RESULT_KGRAM_THRESHOLD`` distinct hidden k-grams still block.
Every other system block, and the top-level ``system`` field, stays strict.

All fingerprints here are SYNTHETIC.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping

import pytest

from cheeseless.domain.dlp import KGRAM_SIZE, DlpScanner, build_fingerprints, inspect_archive
from cheeseless.domain.request_scan import TOOL_RESULT_KGRAM_THRESHOLD, scan_request

WINDOW = b'emit("zulu-yankee-tang")'
SENTINEL = b"CHEESELESS-SENTINEL-abc123XYZ"
LEAK = bytes(range(32, 127)) * 3
ESCAPED_SOURCE = b'expected = "alpha-row\\nbravo-row\\ncharlie-row\\n"\n'
CORRECT_OUTPUT = "alpha-row\nbravo-row\ncharlie-row\n"
ARRAY_SOURCE = b'ROWS = ["alpha","beta","gamma","delta","epsilon"]'
assert len(WINDOW) == KGRAM_SIZE

COMPACT = (",", ":")
Shape = Callable[[str], Mapping[str, object]]


def _scanner(*hidden: bytes) -> DlpScanner:
    artifacts = [(f"acceptance/hidden/{index}.py", data) for index, data in enumerate(hidden)]
    return DlpScanner(build_fingerprints("a" * 64, artifacts, [b"public"]))


def _encode(messages: list[Mapping[str, object]], separators: tuple[str, str] = COMPACT) -> bytes:
    return json.dumps({"messages": messages}, separators=separators).encode()


def _system_list(text: str) -> Mapping[str, object]:
    return {"role": "system", "content": [{"type": "text", "text": text}]}


def _system_str(text: str) -> Mapping[str, object]:
    return {"role": "system", "content": text}


SHAPES = pytest.mark.parametrize("shape", [_system_list, _system_str], ids=["list", "str"])


def _raw_pass(body: bytes, scanner: DlpScanner) -> bool:
    """True when the raw-byte pass, skipping what the decoded pass tolerated, is clean."""
    tolerated = scan_request(body, scanner).tolerated
    return inspect_archive(body, scanner.with_echo(tolerated)).clean


@SHAPES
def test_a_convergent_window_in_a_system_relay_only_warns(shape: Shape) -> None:
    result = scan_request(_encode([shape("x = 1\n" + WINDOW.decode())]), _scanner(WINDOW))
    assert result.hit is None
    assert [w.location for w in result.warnings] == ["message=0 role=system block=text kgrams=1"]
    assert len(result.tolerated) == 1


@SHAPES
def test_a_leaked_file_in_a_system_relay_blocks(shape: Shape) -> None:
    result = scan_request(_encode([shape(LEAK.decode())]), _scanner(LEAK))
    assert result.hit is not None and result.hit.rule == "kgram"
    assert result.hit.location == "message=0 role=system block=text"


@SHAPES
def test_the_threshold_applies_to_a_system_relay(shape: Shape) -> None:
    scanner = _scanner(LEAK)
    below = LEAK[: KGRAM_SIZE + TOOL_RESULT_KGRAM_THRESHOLD - 2].decode()
    at = LEAK[: KGRAM_SIZE + TOOL_RESULT_KGRAM_THRESHOLD - 1].decode()
    assert scan_request(_encode([shape(below)]), scanner).hit is None
    assert scan_request(_encode([shape(at)]), scanner).hit is not None


@SHAPES
def test_a_sentinel_in_a_system_relay_always_blocks(shape: Shape) -> None:
    result = scan_request(_encode([shape(SENTINEL.decode())]), _scanner(SENTINEL))
    assert result.hit is not None and result.hit.rule == "literal"


@SHAPES
def test_system_relay_warnings_carry_no_content(shape: Shape) -> None:
    result = scan_request(_encode([shape(WINDOW.decode())]), _scanner(WINDOW))
    assert result.warnings
    for warning in result.warnings:
        assert WINDOW.decode() not in repr(warning)


@SHAPES
@pytest.mark.parametrize("separators", [COMPACT, (", ", ": ")])
def test_correct_output_in_a_system_relay_survives_the_raw_pass(
    shape: Shape, separators: tuple[str, str]
) -> None:
    scanner = _scanner(ESCAPED_SOURCE)
    body = _encode([shape(CORRECT_OUTPUT)], separators)
    assert scan_request(body, scanner).hit is None
    assert _raw_pass(body, scanner)


@SHAPES
def test_a_system_relay_cannot_tolerate_a_leak_in_another_block(shape: Shape) -> None:
    scanner = _scanner(ARRAY_SOURCE)
    rows = json.loads(ARRAY_SOURCE[7:])
    leak = {"type": "tool_use", "id": "u1", "name": "w", "input": {"x": rows}}
    for text in ("", "alpha", '"', "gamma"):
        body = _encode([{"role": "assistant", "content": [leak]}, shape(text)])
        assert not _raw_pass(body, scanner), text


@SHAPES
def test_duplicate_keys_make_a_system_relay_strict(shape: Shape) -> None:
    clean = _encode([shape("x")])[1:-1].decode()
    leaky = _encode([shape(WINDOW.decode())])[1:-1].decode()
    body = ("{" + clean + "," + leaky + "}").encode()
    result = scan_request(body, _scanner(WINDOW))
    assert result.hit is not None and result.hit.rule == "kgram"
    assert result.tolerated == frozenset()


@pytest.mark.parametrize("block", ["tool_use", "tool_result", "thinking", "document", None])
def test_other_system_blocks_stay_strict(block: str | None) -> None:
    item: dict[str, object] = {"text": WINDOW.decode()}
    if block is not None:
        item["type"] = block
    body = _encode([{"role": "system", "content": [item]}])
    result = scan_request(body, _scanner(WINDOW))
    assert result.hit is not None and result.hit.rule == "kgram"


@pytest.mark.parametrize("role", ["user", "assistant", "tool", None, ["system"]])
def test_text_from_any_other_role_stays_strict(role: object) -> None:
    for content in ([{"type": "text", "text": WINDOW.decode()}], WINDOW.decode()):
        body = _encode([{"role": role, "content": content}])
        result = scan_request(body, _scanner(WINDOW))
        assert result.hit is not None and result.hit.rule == "kgram", (role, content)


def test_the_top_level_system_field_stays_strict() -> None:
    body = json.dumps({"messages": [], "system": WINDOW.decode()}).encode()
    hit = scan_request(body, _scanner(WINDOW)).hit
    assert hit is not None and hit.location == "top=system"


@SHAPES
@pytest.mark.parametrize(
    "carrier",
    [
        {"role": "user", "content": "hi", "name": WINDOW.decode()},
        {"role": "user", "content": {"text": WINDOW.decode()}},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"arguments": WINDOW.decode()}}],
        },
        {"role": WINDOW.decode(), "content": "hi"},
    ],
    ids=["name", "dict-content", "tool-calls", "role"],
)
def test_a_tolerated_hash_cannot_pass_in_another_message_field(
    shape: Shape, carrier: Mapping[str, object]
) -> None:
    body = _encode([shape("x = 1\n" + WINDOW.decode()), carrier])
    result = scan_request(body, _scanner(WINDOW))
    assert result.hit is not None and result.hit.rule == "kgram"
    assert result.hit.location.startswith("message=1 ")


def test_a_bare_string_message_is_scanned_strictly() -> None:
    body = json.dumps({"messages": [WINDOW.decode()]}).encode()
    hit = scan_request(body, _scanner(WINDOW)).hit
    assert hit is not None and hit.location.startswith("message=0 ")
