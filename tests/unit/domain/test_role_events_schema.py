"""Every encoded role-event-v1 line satisfies the published schema, and the schema is closed."""

import json
from pathlib import Path
from typing import Any

import pytest

from cheeseless.domain import role_events as re_
from cheeseless.domain.role_events import Draft, Role, encode_event
from tests.schema_check import violations

SCHEMA: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parents[3] / "docs" / "schemas" / "role-event-v1.json").read_text()
)
TS = "2026-12-05T10:00:00Z"
SECRET = "gh" + "p_" + "A" * 36

DRAFTS: dict[str, Draft] = {
    "message": re_.message("assistant", "hello"),
    "user-message": re_.message("user", "do it"),
    "tool_call": re_.tool_call("tc1", "Bash", '{"command":"ls"}'),
    "tool_result": re_.tool_result("tc1", "ok", False),
    "tool_result-error": re_.tool_result("tc1", "boom", True),
    "status-started": re_.status("started", ""),
    "status-unknown": re_.status("unknown_record", "kind=x size=10"),
    "truncated-input": re_.tool_call("tc2", "Bash", "x" * 9000),
    "truncated-output": re_.tool_result("tc2", "y" * 20000, False),
    "secret": re_.message("assistant", f"token {SECRET}"),
}


@pytest.mark.parametrize("name", sorted(DRAFTS))
@pytest.mark.parametrize("role", list(Role))
def test_every_encoded_event_satisfies_the_schema(name: str, role: Role) -> None:
    line = encode_event(DRAFTS[name], seq=7, ts=TS, role=role)
    assert not violations(SCHEMA, json.loads(line))


def test_truncated_events_carry_the_flag() -> None:
    body = json.loads(encode_event(DRAFTS["truncated-input"], seq=1, ts=TS, role=Role.CODER))
    assert body["truncated"] is True
    assert len(body["input"]) == re_.MAX_INPUT_CHARS


def test_untruncated_events_omit_the_flag() -> None:
    body = json.loads(encode_event(DRAFTS["message"], seq=1, ts=TS, role=Role.CODER))
    assert "truncated" not in body


def test_secret_never_reaches_the_wire() -> None:
    assert SECRET not in encode_event(DRAFTS["secret"], seq=1, ts=TS, role=Role.CODER)


@pytest.mark.parametrize(
    "mutation",
    [
        {"extra": "x"},
        {"role": "operator"},
        {"seq": 0},
        {"schema": "role-event-v2"},
        {"kind": "reasoning"},
    ],
)
def test_the_schema_rejects_drifted_events(mutation: dict[str, object]) -> None:
    body = json.loads(encode_event(DRAFTS["message"], seq=1, ts=TS, role=Role.CODER))
    assert violations(SCHEMA, {**body, **mutation})
