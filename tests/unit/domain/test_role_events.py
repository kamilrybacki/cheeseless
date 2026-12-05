"""role-event-v1 construction: bounded, redacted, one JSON object per line."""

import json

import pytest

from cheeseless.domain import role_events as re_
from cheeseless.domain.role_events import (
    MAX_INPUT_CHARS,
    MAX_LINE_BYTES,
    MAX_OUTPUT_CHARS,
    Draft,
    Role,
    encode_event,
)

TS = "2026-12-05T10:00:00Z"
GH = "gh" + "p_" + "A" * 36


def _encode(draft: Draft, seq: int = 1, role: Role = Role.CODER) -> dict[str, object]:
    line = encode_event(draft, seq=seq, ts=TS, role=role)
    assert "\n" not in line
    assert len(line.encode("utf-8")) <= MAX_LINE_BYTES
    parsed = json.loads(line)
    assert isinstance(parsed, dict)
    return parsed


def test_message_shape() -> None:
    event = _encode(re_.message("assistant", "hello"), seq=7, role=Role.TEST_WRITER)
    assert event == {
        "schema": "role-event-v1",
        "seq": 7,
        "ts": TS,
        "role": "test-writer",
        "kind": "message",
        "speaker": "assistant",
        "text": "hello",
    }


def test_tool_call_shape() -> None:
    event = _encode(re_.tool_call("c1", "Bash", "ls -la"))
    assert event["kind"] == "tool_call"
    assert (event["tool_call_id"], event["tool"], event["input"]) == ("c1", "Bash", "ls -la")
    assert "truncated" not in event


def test_tool_result_shape() -> None:
    event = _encode(re_.tool_result("c1", "ok", is_error=True))
    assert event["kind"] == "tool_result"
    assert event["output"] == "ok"
    assert event["is_error"] is True


@pytest.mark.parametrize("name", ["started", "idle", "exited", "unknown_record", "no_transcript"])
def test_status_shape(name: str) -> None:
    event = _encode(re_.status(name, "short detail"))
    assert event["kind"] == "status"
    assert event["status"] == name
    assert event["detail"] == "short detail"


def test_unknown_status_name_is_refused() -> None:
    with pytest.raises(ValueError, match="status"):
        re_.status("bogus", "x")


def test_unknown_speaker_is_refused() -> None:
    with pytest.raises(ValueError, match="speaker"):
        re_.message("system", "x")


def test_tool_input_is_truncated_to_4000_chars() -> None:
    event = _encode(re_.tool_call("c", "Write", "x" * 9000))
    assert len(str(event["input"])) == MAX_INPUT_CHARS
    assert event["truncated"] is True


def test_tool_output_is_truncated_to_8000_chars() -> None:
    event = _encode(re_.tool_result("c", "y" * 20000, is_error=False))
    assert len(str(event["output"])) == MAX_OUTPUT_CHARS
    assert event["truncated"] is True


def test_secrets_are_redacted_in_every_text_field() -> None:
    for draft in (
        re_.message("user", "tok " + GH),
        re_.tool_call("c", "Bash", "curl -H 'Authorization: Bearer " + "z" * 30 + "'"),
        re_.tool_result("c", "out " + GH, is_error=False),
        re_.status("idle", "d " + GH),
    ):
        line = encode_event(draft, seq=1, ts=TS, role=Role.CODER)
        assert GH not in line
        assert "z" * 30 not in line


def test_redaction_happens_before_truncation() -> None:
    # A secret straddling the cut must not survive as a prefix.
    text = "a" * (MAX_OUTPUT_CHARS - 10) + GH
    line = encode_event(re_.tool_result("c", text, False), seq=1, ts=TS, role=Role.CODER)
    assert GH[:8] not in line.split("aaaa")[-1]


@pytest.mark.parametrize("char", ["é", "漢", "😀", "\x01", '"', "\\", "\n"])
def test_line_stays_under_cap_for_hostile_characters(char: str) -> None:
    event = _encode(re_.tool_result("c", char * 30000, is_error=False))
    assert event["truncated"] is True


def test_many_fields_large_still_bounded() -> None:
    event = _encode(re_.tool_call("i" * 5000, "t" * 5000, "\x01" * 4000))
    assert event["truncated"] is True


def test_lone_surrogate_does_not_crash() -> None:
    line = encode_event(re_.message("user", "a\ud800b"), seq=1, ts=TS, role=Role.CODER)
    json.loads(line)


def test_non_string_inputs_are_coerced_not_crashed() -> None:
    event = _encode(re_.message("user", None))  # type: ignore[arg-type]
    assert event["text"] == ""


def test_status_detail_is_short() -> None:
    event = _encode(re_.status("idle", "d" * 1000))
    assert len(str(event["detail"])) <= re_.MAX_DETAIL_CHARS


def test_role_values() -> None:
    assert {r.value for r in Role} == {"test-writer", "coder"}


def test_invalid_ts_is_refused() -> None:
    with pytest.raises(ValueError, match="ts"):
        encode_event(re_.message("user", "x"), seq=1, ts="yesterday", role=Role.CODER)


def test_negative_seq_is_refused() -> None:
    with pytest.raises(ValueError, match="seq"):
        encode_event(re_.message("user", "x"), seq=0, ts=TS, role=Role.CODER)


def test_huge_adversarial_text_is_encoded_fast_and_bounded() -> None:
    import time  # noqa: PLC0415

    started = time.perf_counter()
    parsed = _encode(re_.message("assistant", "a." * 524288))
    assert time.perf_counter() - started < 1.0
    assert parsed["truncated"] is True


def test_secret_at_the_input_cap_edge_is_not_left_as_a_partial_token() -> None:
    cap = MAX_INPUT_CHARS * 4 + 256
    text = "x " * ((cap - 20) // 2) + GH + " tail"
    out = str(_encode(re_.tool_call("i", "t", text))["input"])
    assert "A" * 8 not in out


@pytest.mark.parametrize(
    "char", ["\x7f", "\x85", "\x9b", "‮", "⁦", "⁩", " ", " "]
)
def test_terminal_active_characters_are_escaped_on_the_wire(char: str) -> None:
    line = encode_event(
        re_.message("assistant", f"a{char}b"),
        seq=1,
        ts=TS,
        role=Role.CODER,
    )
    assert char not in line
    assert json.loads(line)["text"] == f"a{char}b"
