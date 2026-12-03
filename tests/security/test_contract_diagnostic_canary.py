"""Contract diagnostics never echo contract text (ADR 0021).

The rule, criterion id (only when valid), limit and actual length are the whole
diagnostic. A canary planted in a description or an id must not reach the exception
text, the structured details, the UDS proto or the MCP JSON.
"""

import json

import pytest

from cheeseless.adapters.inbound.mapping import gate_error_to_dict
from cheeseless.adapters.inbound.uds.mapping import error_details_to_proto
from cheeseless.app import author_gate
from cheeseless.domain.contract import parse_contract
from cheeseless.domain.errors import ErrorCode
from cheeseless.domain.limits import ContractRule, ContractValidationError

CANARY = "CANARY-HIDDEN-SECRET-9f3a"


class _Repo:
    def snapshot(self, worktree):
        return "a" * 40


def _doc(criterion_id: str, description: str) -> dict[str, object]:
    return {
        "task": "demo",
        "run": ["pytest"],
        "criteria": [{"id": criterion_id, "description": description}],
    }


def _violation(criterion_id: str, description: str) -> ContractValidationError:
    with pytest.raises(ContractValidationError) as caught:
        parse_contract(_doc(criterion_id, description))
    return caught.value


def _surfaces(exc: ContractValidationError, monkeypatch) -> list[str]:
    def raiser(*a, **k):
        raise exc

    monkeypatch.setattr(author_gate, "freeze_propose", raiser)
    error = author_gate.gate_freeze_propose(_Repo(), object(), "wt")
    assert error.code is ErrorCode.AUTHOR_REFUSED
    return [
        str(exc),
        repr(exc),
        repr(error),
        json.dumps(gate_error_to_dict(error)),
        str(error_details_to_proto(error.details)),
    ]


def test_overlong_description_diagnostic_is_content_free(monkeypatch):
    exc = _violation("c1", CANARY + "x" * 600)
    assert exc.rule is ContractRule.DESCRIPTION_CHARS
    assert (exc.criterion_id, exc.limit, exc.actual) == ("c1", 500, len(CANARY) + 600)
    for surface in _surfaces(exc, monkeypatch):
        assert CANARY not in surface


def test_invalid_criterion_id_is_not_echoed(monkeypatch):
    exc = _violation(f"{CANARY} bad id!", "fine")
    assert exc.rule is ContractRule.CRITERION_ID
    assert exc.criterion_id is None
    for surface in _surfaces(exc, monkeypatch):
        assert CANARY not in surface


def test_invalid_id_passed_directly_is_dropped():
    exc = ContractValidationError(ContractRule.DESCRIPTION_EMPTY, criterion_id=CANARY + " !")
    assert exc.criterion_id is None
    assert CANARY not in str(exc)


def test_node_id_in_text_does_not_echo_the_text(monkeypatch):
    exc = _violation("c1", f"see {CANARY}/test_x.py::test_secret")
    assert exc.rule is ContractRule.NODE_ID_IN_TEXT
    for surface in _surfaces(exc, monkeypatch):
        assert CANARY not in surface and "test_secret" not in surface


def test_overlong_example_is_content_free(monkeypatch):
    doc = _doc("c1", "fine")
    doc["criteria"][0]["examples"] = [  # type: ignore[index]
        {"input": CANARY + "y" * 3000, "expected_output": "ok"}
    ]
    with pytest.raises(ContractValidationError) as caught:
        parse_contract(doc)
    assert caught.value.rule is ContractRule.EXAMPLE_CHARS
    for surface in _surfaces(caught.value, monkeypatch):
        assert CANARY not in surface
