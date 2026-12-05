"""A user text block relays the agent's own output inside system-reminder spans (ADR 0027).

Only the text between a well-formed ``<system-reminder>`` pair gets the tool_result
budget. Everything else in a user block stays strict, and raw-byte tolerance reaches
only the reminder's own bytes. All fingerprints here are SYNTHETIC.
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


def _user_list(text: str) -> Mapping[str, object]:
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def _user_str(text: str) -> Mapping[str, object]:
    return {"role": "user", "content": text}


def _wrap(text: str) -> str:
    return f"<system-reminder>{text}</system-reminder>"


SHAPES = pytest.mark.parametrize("shape", [_user_list, _user_str], ids=["list", "str"])
LOCATION = "message=0 role=user block=text"


def _raw_pass(body: bytes, scanner: DlpScanner) -> bool:
    result = scan_request(body, scanner)
    view = scanner.with_relay(frozenset(), result.tolerated, result.ranges)
    return inspect_archive(body, view).clean


@SHAPES
def test_a_convergent_window_inside_a_reminder_only_warns(shape: Shape) -> None:
    text = "please continue " + _wrap("x = 1\n" + WINDOW.decode()) + " thanks"
    result = scan_request(_encode([shape(text)]), _scanner(WINDOW))
    assert result.hit is None
    assert [w.location for w in result.warnings] == [f"{LOCATION} kgrams=1"]
    assert len(result.tolerated) == 1


@SHAPES
def test_the_same_window_outside_a_reminder_blocks(shape: Shape) -> None:
    for text in (WINDOW.decode() + _wrap("x"), _wrap("x") + WINDOW.decode()):
        result = scan_request(_encode([shape(text)]), _scanner(WINDOW))
        assert result.hit is not None and result.hit.rule == "kgram"
        assert result.hit.location == LOCATION


@SHAPES
def test_a_leak_at_the_threshold_inside_a_reminder_blocks(shape: Shape) -> None:
    scanner = _scanner(LEAK)
    below = LEAK[: KGRAM_SIZE + TOOL_RESULT_KGRAM_THRESHOLD - 2].decode()
    at = LEAK[: KGRAM_SIZE + TOOL_RESULT_KGRAM_THRESHOLD - 1].decode()
    assert scan_request(_encode([shape(_wrap(below))]), scanner).hit is None
    result = scan_request(_encode([shape(_wrap(at))]), scanner)
    assert result.hit is not None and result.hit.location == LOCATION


@SHAPES
def test_the_threshold_counts_across_the_reminders_of_one_block(shape: Shape) -> None:
    half = KGRAM_SIZE + TOOL_RESULT_KGRAM_THRESHOLD // 2
    text = _wrap(LEAK[:half].decode()) + " and " + _wrap(LEAK[half:][: half + 8].decode())
    result = scan_request(_encode([shape(text)]), _scanner(LEAK))
    assert result.hit is not None and result.hit.rule == "kgram"


@SHAPES
def test_a_sentinel_inside_a_reminder_blocks(shape: Shape) -> None:
    result = scan_request(_encode([shape(_wrap(SENTINEL.decode()))]), _scanner(SENTINEL))
    assert result.hit is not None and result.hit.rule == "literal"


@SHAPES
def test_reminder_warnings_carry_no_content(shape: Shape) -> None:
    result = scan_request(_encode([shape(_wrap(WINDOW.decode()))]), _scanner(WINDOW))
    assert result.warnings
    for warning in result.warnings:
        assert WINDOW.decode() not in repr(warning)


@SHAPES
@pytest.mark.parametrize(
    "text",
    [
        "<system-reminder>" + WINDOW.decode(),
        WINDOW.decode() + "</system-reminder>",
        "<system-reminder>a<system-reminder>" + WINDOW.decode() + "</system-reminder>",
        "<system-reminder >" + WINDOW.decode() + "</system-reminder>",
        "<System-Reminder>" + WINDOW.decode() + "</System-Reminder>",
        "<system-reminder>" + WINDOW.decode() + "</system-reminder",
    ],
    ids=["unterminated", "stray-close", "nested", "space", "case", "no-bracket"],
)
def test_malformed_reminder_tags_stay_strict(shape: Shape, text: str) -> None:
    result = scan_request(_encode([shape(text)]), _scanner(WINDOW))
    assert result.hit is not None and result.hit.rule == "kgram"


def test_another_text_field_of_the_block_stays_strict() -> None:
    block = {"type": "text", "text": _wrap("x"), "note": WINDOW.decode()}
    result = scan_request(_encode([{"role": "user", "content": [block]}]), _scanner(WINDOW))
    assert result.hit is not None and result.hit.rule == "kgram"


@SHAPES
def test_a_reminder_cannot_tolerate_a_leak_in_another_block(shape: Shape) -> None:
    scanner = _scanner(ARRAY_SOURCE)
    rows = json.loads(ARRAY_SOURCE[7:])
    leak = {"type": "tool_use", "id": "u1", "name": "w", "input": {"x": rows}}
    for text in ("", "alpha", '"', "gamma"):
        body = _encode([{"role": "assistant", "content": [leak]}, shape(_wrap(text))])
        assert not _raw_pass(body, scanner), text


@SHAPES
def test_a_reminder_cannot_tolerate_a_leak_outside_its_span_in_the_raw_pass(
    shape: Shape,
) -> None:
    scanner = _scanner(ESCAPED_SOURCE)
    # the escaped-source bytes sit in the same block, but outside the reminder
    body = _encode([shape(CORRECT_OUTPUT + _wrap("alpha-row"))])
    assert scan_request(body, scanner).hit is None
    assert not _raw_pass(body, scanner)


@SHAPES
@pytest.mark.parametrize("separators", [COMPACT, (", ", ": ")])
def test_correct_output_in_a_reminder_survives_the_raw_pass(
    shape: Shape, separators: tuple[str, str]
) -> None:
    scanner = _scanner(ESCAPED_SOURCE)
    body = _encode([shape("ok " + _wrap(CORRECT_OUTPUT))], separators)
    assert scan_request(body, scanner).hit is None
    assert _raw_pass(body, scanner)


@SHAPES
def test_correct_output_outside_a_reminder_still_fails_the_raw_pass(shape: Shape) -> None:
    scanner = _scanner(ESCAPED_SOURCE)
    body = _encode([shape(CORRECT_OUTPUT)])
    assert not _raw_pass(body, scanner)


@SHAPES
def test_a_repeated_reminder_is_located_exactly_and_survives(shape: Shape) -> None:
    scanner = _scanner(ESCAPED_SOURCE)
    body = _encode([shape(_wrap(CORRECT_OUTPUT) + _wrap(CORRECT_OUTPUT))])
    assert len(scan_request(body, scanner).ranges) == 2
    assert _raw_pass(body, scanner)


@SHAPES
def test_duplicate_keys_make_a_reminder_strict(shape: Shape) -> None:
    clean = _encode([shape("x")])[1:-1].decode()
    leaky = _encode([shape(_wrap(WINDOW.decode()))])[1:-1].decode()
    body = ("{" + clean + "," + leaky + "}").encode()
    result = scan_request(body, _scanner(WINDOW))
    assert result.hit is not None and result.hit.rule == "kgram"
    assert result.tolerated == frozenset()


@SHAPES
def test_a_tolerated_hash_cannot_pass_in_another_message(shape: Shape) -> None:
    body = _encode([shape(_wrap(WINDOW.decode())), {"role": "user", "content": WINDOW.decode()}])
    result = scan_request(body, _scanner(WINDOW))
    assert result.hit is not None and result.hit.location.startswith("message=1 ")


def test_plain_user_text_without_a_reminder_stays_strict() -> None:
    for content in ([{"type": "text", "text": WINDOW.decode()}], WINDOW.decode()):
        result = scan_request(_encode([{"role": "user", "content": content}]), _scanner(WINDOW))
        assert result.hit is not None and result.hit.rule == "kgram"


@SHAPES
def test_a_stray_closing_tag_after_a_pair_leaves_the_pair_tolerant(shape: Shape) -> None:
    text = _wrap(WINDOW.decode()) + "</system-reminder>"
    result = scan_request(_encode([shape(text)]), _scanner(WINDOW))
    assert result.hit is None and len(result.warnings) == 1


EDGE = "q" * (KGRAM_SIZE - 1)


@SHAPES
@pytest.mark.parametrize(
    "hidden", [b">" + EDGE.encode(), EDGE.encode() + b"<"], ids=["open", "close"]
)
def test_a_window_straddling_a_tag_edge_is_counted(shape: Shape, hidden: bytes) -> None:
    result = scan_request(_encode([shape("go " + _wrap(EDGE) + " on")]), _scanner(hidden))
    assert result.hit is None
    assert [w.location for w in result.warnings] == [f"{LOCATION} kgrams=1"]
    assert len(result.tolerated) == 1


@SHAPES
def test_tag_edge_windows_count_toward_the_threshold(shape: Shape) -> None:
    # The bare inner text holds THRESHOLD - 1 windows; the opening-edge window makes it THRESHOLD.
    inner = LEAK[: KGRAM_SIZE + TOOL_RESULT_KGRAM_THRESHOLD - 2].decode()
    assert scan_request(_encode([shape(_wrap(inner))]), _scanner(LEAK)).hit is None
    scanner = _scanner(b">" + LEAK)
    assert scan_request(_encode([shape(_wrap(inner))]), scanner).hit is not None


@SHAPES
def test_a_json_escaped_tag_still_marks_a_reminder(shape: Shape) -> None:
    body = _encode([shape(_wrap("x = 1\n" + WINDOW.decode()))])
    body = body.replace(b"<system-reminder>", b"\\u003csystem-reminder>", 1)
    result = scan_request(body, _scanner(WINDOW))
    assert result.hit is None
    assert len(result.tolerated) == 1


@SHAPES
def test_non_ascii_reminder_text_keeps_its_raw_tolerance(shape: Shape) -> None:
    scanner = _scanner(ESCAPED_SOURCE)
    body = _encode([shape(_wrap("zażółć\n" + CORRECT_OUTPUT))])
    assert scan_request(body, scanner).hit is None
    assert _raw_pass(body, scanner)


@SHAPES
def test_an_empty_reminder_tolerates_nothing(shape: Shape) -> None:
    result = scan_request(_encode([shape(_wrap("") + " " + WINDOW.decode())]), _scanner(WINDOW))
    assert result.hit is not None and result.hit.rule == "kgram"
    assert result.tolerated == frozenset()


@SHAPES
def test_adjacent_reminders_are_each_relays(shape: Shape) -> None:
    text = _wrap("x = 1\n" + WINDOW.decode()) + _wrap("y = 2\n")
    result = scan_request(_encode([shape(text)]), _scanner(WINDOW))
    assert result.hit is None
    assert len(result.tolerated) == 1
