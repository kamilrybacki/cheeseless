"""Tool results tolerate a few convergent k-grams; a real leak still blocks (ADR 0007).

An implementer writes code that names what the spec names, so a short window of its
own file can equal a window of a hidden test. Reading that file back arrives in a
``tool_result`` block. Below ``TOOL_RESULT_KGRAM_THRESHOLD`` distinct hidden k-grams
such a block only warns; at or above it, and for any literal sentinel, it blocks.

All fingerprints here are SYNTHETIC.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from cheeseless.domain.dlp import KGRAM_SIZE, DlpScanner, build_fingerprints, inspect_archive
from cheeseless.domain.request_scan import (
    TOOL_RESULT_KGRAM_THRESHOLD,
    scan_request,
    scan_request_json,
)

WINDOW = b'emit("zulu-yankee-tang")'
SENTINEL = b"CHEESELESS-SENTINEL-abc123XYZ"
# A long hidden file: every 24-byte window of it is a distinct fingerprint.
LEAK = bytes(range(32, 127)) * 3
assert len(WINDOW) == KGRAM_SIZE


def _scanner(*hidden: bytes) -> DlpScanner:
    artifacts = [(f"acceptance/hidden/{index}.py", data) for index, data in enumerate(hidden)]
    return DlpScanner(build_fingerprints("a" * 64, artifacts, [b"public"]))


def _body(block: Mapping[str, object], role: str = "user") -> bytes:
    return json.dumps({"messages": [{"role": role, "content": [block]}]}).encode()


def _tool_result(text: str) -> bytes:
    return _body(
        {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": text}]}
    )


def test_a_single_convergent_window_in_a_tool_result_only_warns() -> None:
    scanner = _scanner(WINDOW)
    result = scan_request(_tool_result("x = 1\n" + WINDOW.decode() + "\n"), scanner)
    assert result.hit is None
    assert len(result.warnings) == 1
    warning = result.warnings[0]
    assert warning.rule == "kgram"
    assert warning.location == "message=0 role=user block=tool_result kgrams=1"
    assert scan_request_json(_tool_result(WINDOW.decode()), scanner) is None


def test_a_leaked_file_in_a_tool_result_still_blocks() -> None:
    scanner = _scanner(LEAK)
    assert len(scanner.kgram_hits(LEAK)) >= TOOL_RESULT_KGRAM_THRESHOLD
    result = scan_request(_tool_result(LEAK.decode()), scanner)
    assert result.hit is not None
    assert result.hit.rule == "kgram"
    assert result.hit.location == "message=0 role=user block=tool_result"


def test_windows_are_counted_across_the_leaves_of_one_tool_result() -> None:
    scanner = _scanner(LEAK)
    half = len(LEAK) // 2
    block = {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": [
            {"type": "text", "text": LEAK[:half].decode()},
            {"type": "text", "text": LEAK[half:].decode()},
        ],
    }
    assert scan_request(_body(block), scanner).hit is not None


def test_a_literal_sentinel_in_a_tool_result_always_blocks() -> None:
    result = scan_request(_tool_result(SENTINEL.decode()), _scanner(SENTINEL))
    assert result.hit is not None
    assert result.hit.rule == "literal"


def test_a_single_window_outside_a_tool_result_still_blocks() -> None:
    body = _body({"type": "text", "text": WINDOW.decode()})
    result = scan_request(body, _scanner(WINDOW))
    assert result.hit is not None
    assert result.hit.rule == "kgram"


def test_echoed_windows_do_not_count_toward_the_threshold() -> None:
    base = _scanner(LEAK)
    scanner = base.with_echo(base.kgram_hits(LEAK))
    result = scan_request(_tool_result(LEAK.decode()), scanner)
    assert result.hit is None
    assert result.warnings == ()
    assert scanner.echoed


def test_warnings_carry_no_content() -> None:
    result = scan_request(_tool_result(WINDOW.decode()), _scanner(WINDOW))
    for warning in result.warnings:
        assert WINDOW.decode() not in repr(warning)


def _windows(count: int) -> str:
    """Text with exactly ``count`` distinct hidden windows of LEAK."""
    return LEAK[: KGRAM_SIZE + count - 1].decode()


def test_one_below_the_threshold_warns_and_the_threshold_blocks() -> None:
    scanner = _scanner(LEAK)
    below = _windows(TOOL_RESULT_KGRAM_THRESHOLD - 1)
    assert len(scanner.kgram_hits(below.encode())) == TOOL_RESULT_KGRAM_THRESHOLD - 1
    assert scan_request(_tool_result(below), scanner).hit is None
    assert scan_request(_tool_result(_windows(TOOL_RESULT_KGRAM_THRESHOLD)), scanner).hit


def test_a_sentinel_in_a_later_leaf_blocks_after_tolerated_windows() -> None:
    block = {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": [
            {"type": "text", "text": WINDOW.decode()},
            {"type": "text", "text": SENTINEL.decode()},
        ],
    }
    result = scan_request(_body(block), _scanner(WINDOW, SENTINEL))
    assert result.hit is not None and result.hit.rule == "literal"


def test_a_tool_result_outside_a_user_message_is_strict() -> None:
    block = {"type": "tool_result", "tool_use_id": "t1", "content": WINDOW.decode()}
    result = scan_request(_body(block, role="assistant"), _scanner(WINDOW))
    assert result.hit is not None and result.hit.rule == "kgram"


def test_a_window_in_an_object_key_blocks() -> None:
    body = json.dumps(
        {
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "x"}],
                }
            ],
            "metadata": {WINDOW.decode(): 1},
        }
    ).encode()
    result = scan_request(body, _scanner(WINDOW))
    assert result.hit is not None and result.hit.rule == "kgram"


def test_duplicate_keys_make_every_tool_result_strict() -> None:
    clean = _tool_result("x")[1:-1].decode()  # '"messages": [...]'
    leaky = _tool_result(WINDOW.decode())[1:-1].decode()
    body = ("{" + leaky + ", " + clean + "}").encode()
    result = scan_request(body, _scanner(WINDOW))
    assert result.hit is None  # the shadowed copy is invisible to the decoded scan
    assert result.tolerated == frozenset()  # so the raw pass stays strict for it
    shadowing = ("{" + clean + ", " + leaky + "}").encode()
    assert scan_request(shadowing, _scanner(WINDOW)).hit is not None


def test_tolerated_hashes_accumulate_across_blocks() -> None:
    scanner = _scanner(LEAK)
    first = {"type": "tool_result", "tool_use_id": "a", "content": _windows(3)}
    second = {"type": "tool_result", "tool_use_id": "b", "content": LEAK[40:64].decode()}
    body = json.dumps({"messages": [{"role": "user", "content": [first, second]}]}).encode()
    result = scan_request(body, scanner)
    assert result.hit is None
    assert len(result.warnings) == 2
    assert len(result.tolerated) == 4


# A hidden test source holding an escaped multi-line literal (SYNTHETIC).
ESCAPED_SOURCE = b'expected = "alpha-row\\nbravo-row\\ncharlie-row\\n"\n'
CORRECT_OUTPUT = "alpha-row\nbravo-row\ncharlie-row\n"


def _raw_pass(body: bytes, scanner: DlpScanner) -> bool:
    """True when the raw-byte pass, skipping what the decoded pass tolerated, is clean."""
    tolerated = scan_request(body, scanner).tolerated
    return inspect_archive(body, scanner.with_echo(tolerated)).clean


def test_correct_program_output_in_a_tool_result_survives_the_raw_pass() -> None:
    scanner = _scanner(ESCAPED_SOURCE)
    for body in (
        _tool_result(CORRECT_OUTPUT),
        json.dumps(
            {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "tool_result", "tool_use_id": "t1", "content": CORRECT_OUTPUT}
                        ],
                    }
                ]
            },
            separators=(",", ":"),
        ).encode(),
    ):
        assert scan_request(body, scanner).hit is None
        assert _raw_pass(body, scanner)


def test_the_same_output_outside_a_tool_result_still_blocks_on_the_raw_pass() -> None:
    scanner = _scanner(ESCAPED_SOURCE)
    body = _body({"type": "text", "text": CORRECT_OUTPUT}, role="assistant")
    assert scan_request(body, scanner).hit is None
    assert not _raw_pass(body, scanner)


def test_a_leak_visible_only_in_escaped_form_still_blocks() -> None:
    lines = [f"row-{index:03d}-{'q' * 8}" for index in range(40)]
    hidden = ("expected = " + json.dumps("\n".join(lines)) + "\n").encode()
    scanner = _scanner(hidden)
    result = scan_request(_tool_result("\n".join(lines)), scanner)
    assert result.hit is not None
    assert result.hit.location == "message=0 role=user block=tool_result"


def test_keys_and_top_level_fields_carry_their_own_location() -> None:
    scanner = _scanner(WINDOW)
    keyed = json.dumps({"messages": [], "metadata": {WINDOW.decode(): 1}}).encode()
    key_hit = scan_request(keyed, scanner).hit
    assert key_hit is not None and key_hit.location == "key"
    system = json.dumps({"messages": [], "system": WINDOW.decode()}).encode()
    top_hit = scan_request(system, scanner).hit
    assert top_hit is not None and top_hit.location == "top=system"
    odd = json.dumps({"messages": [], "zz_unlisted": WINDOW.decode()}).encode()
    odd_hit = scan_request(odd, scanner).hit
    assert odd_hit is not None and odd_hit.location == "other"


ARRAY_SOURCE = b'ROWS = ["alpha","beta","gamma","delta","epsilon"]'


def _array_leak_then(results: list[str]) -> bytes:
    """A hidden array literal in an assistant tool_use, then short tool results."""
    leak = {
        "type": "tool_use",
        "id": "u1",
        "name": "w",
        "input": {"x": json.loads(ARRAY_SOURCE[7:])},
    }
    blocks = [{"type": "tool_result", "tool_use_id": "u1", "content": text} for text in results]
    messages = [{"role": "assistant", "content": [leak]}, {"role": "user", "content": blocks}]
    return json.dumps({"messages": messages}, separators=(",", ":")).encode()


def test_a_short_tool_result_cannot_tolerate_a_leak_in_another_block() -> None:
    scanner = _scanner(ARRAY_SOURCE)
    for results in ([], ["alpha"], [""], ['"'], ["gamma"], ["gamma", "delta"]):
        body = _array_leak_then(results)
        assert not _raw_pass(body, scanner), results


def test_a_non_object_block_does_not_shift_the_tolerated_span() -> None:
    scanner = _scanner(ARRAY_SOURCE)
    body = _array_leak_then(["gamma"]).replace(
        b'"content":[{"type":"tool_result"', b'"content":[1,{"type":"tool_result"'
    )
    assert json.loads(body)["messages"][1]["content"][0] == 1
    assert not _raw_pass(body, scanner)
