"""ADR 0021: description bound dropped, structured contract details, truncation."""

import pytest

from cheeseless.adapters.inbound.mapping import gate_error_to_dict
from cheeseless.adapters.inbound.proto import error_pb2
from cheeseless.adapters.inbound.uds.mapping import (
    error_details_from_proto,
    error_details_to_proto,
    fit_view,
)
from cheeseless.domain.disclosure import AgentView
from cheeseless.domain.errors import (
    TRUNCATION_MARKER,
    ErrorCode,
    ErrorDetails,
    GateError,
    gate_error,
    truncate_description,
)
from cheeseless.domain.limits import ContractRule


def test_a_long_description_is_no_longer_refused_by_the_error_model() -> None:
    err = gate_error(ErrorCode.CRITERION_FAILED, public_description="d" * 5000)
    assert isinstance(err, GateError)


def test_an_empty_or_blank_description_is_still_refused() -> None:
    with pytest.raises(ValueError):
        GateError(
            ErrorCode.CRITERION_FAILED,
            gate_error(ErrorCode.CRITERION_FAILED).reason + " Criterion:  ",
            "",
            False,
        )


@pytest.mark.parametrize("rule", list(ContractRule))
def test_contract_details_round_trip_over_proto(rule: ContractRule) -> None:
    details = ErrorDetails(contract_rule=rule.value, limit=500, actual=700)
    assert error_details_from_proto(error_details_to_proto(details)) == details


def test_zero_is_distinct_from_unset_over_proto() -> None:
    details = ErrorDetails(contract_rule="spec_chars", limit=0, actual=0)
    assert error_details_from_proto(error_details_to_proto(details)) == details
    unset = ErrorDetails()
    assert error_details_from_proto(error_details_to_proto(unset)) == unset


@pytest.mark.parametrize(
    "bad",
    [
        {"contract_rule": "made_up"},
        {"limit": -1},
        {"actual": True},
    ],
)
def test_error_details_validate_the_new_fields(bad: dict) -> None:
    with pytest.raises(ValueError):
        ErrorDetails(**bad)


def test_the_json_mapping_carries_the_structured_fields() -> None:
    err = gate_error(
        ErrorCode.AUTHOR_REFUSED,
        details=ErrorDetails(contract_rule="description_chars", limit=500, actual=900),
    )
    details = gate_error_to_dict(err)["details"]
    assert details["contract_rule"] == "description_chars"  # type: ignore[index]
    assert details["limit"] == 500 and details["actual"] == 900  # type: ignore[index]


def test_truncation_cuts_on_a_utf8_boundary_and_marks_it() -> None:
    err = gate_error(ErrorCode.CRITERION_FAILED, public_description="é" * 5000)
    cut = truncate_description(err, 1000)
    description = cut.reason.split(" Criterion: ", 1)[1]
    assert description.endswith(TRUNCATION_MARKER)
    assert len(description.encode()) <= 1000
    assert "�" not in description


def test_a_description_that_fits_is_untouched() -> None:
    err = gate_error(ErrorCode.CRITERION_FAILED, public_description="short")
    assert truncate_description(err, 1000) is err


def test_other_codes_are_never_truncated() -> None:
    err = gate_error(ErrorCode.BUILD_FAILED)
    assert truncate_description(err, 1) is err


def test_fit_view_shares_the_budget_across_failures() -> None:
    failures = tuple(
        gate_error(
            ErrorCode.CRITERION_FAILED,
            details=ErrorDetails(criterion_id=f"c{i}"),
            public_description="x" * 400_000,
        )
        for i in range(6)
    )
    outcome = gate_error(ErrorCode.CRITERION_FAILED, public_description="y" * 400_000)
    fitted = fit_view(AgentView(outcome, failures))
    total = sum(len(e.reason.encode()) for e in (fitted.outcome, *fitted.failures))  # type: ignore[arg-type]
    assert total < (1 << 20)
    assert all(e.reason.endswith(TRUNCATION_MARKER) for e in fitted.failures)


def _wire(builder: str, resp: object) -> int:
    from cheeseless.adapters.inbound.uds import mapping

    ser = mapping.serialize_run_response if builder == "run" else mapping.serialize_status_response
    return len(ser(resp))  # type: ignore[arg-type]


def _many_failures(n: int, chars: int) -> tuple[AgentView, int]:
    from cheeseless.domain.result import CriterionResult, Result
    from cheeseless.domain.status import Status

    ids = [f"c{i}" for i in range(n)]
    result = Result(
        task_id="a" * 64,
        tree_hash="b" * 40,
        baseline_digest="c" * 64,
        profile="p",
        tool_version="1",
        status=Status.FAIL,
        criteria=tuple(CriterionResult(i, Status.FAIL) for i in ids),
        hmac_tag=b"x" * 32,
    )
    failures = tuple(
        gate_error(
            ErrorCode.CRITERION_FAILED,
            details=ErrorDetails(criterion_id=i),
            public_description="é" * chars,
        )
        for i in ids
    )
    return AgentView(result, failures), n


@pytest.mark.parametrize("builder", ["run", "status"])
def test_response_fits_the_wire_cap_with_many_multibyte_failures(builder: str) -> None:
    from cheeseless.adapters.inbound.uds import mapping

    view, _ = _many_failures(500, 5000)
    fn = (
        mapping.agent_view_to_run_response
        if builder == "run"
        else mapping.agent_view_to_status_response
    )
    resp = fn(view)
    assert _wire(builder, resp) <= mapping.RESPONSE_CAP_BYTES
    assert all(f.reason.endswith(TRUNCATION_MARKER) for f in resp.criterion_failures)
    assert len(resp.criterion_failures) == 500


@pytest.mark.parametrize("builder", ["run", "status"])
def test_metadata_alone_over_the_cap_falls_back_to_empty_marked_descriptions(
    builder: str,
) -> None:
    from cheeseless.adapters.inbound.uds import mapping

    view, _ = _many_failures(2000, 4000)
    fn = (
        mapping.agent_view_to_run_response
        if builder == "run"
        else mapping.agent_view_to_status_response
    )
    resp = fn(view)
    assert _wire(builder, resp) <= mapping.RESPONSE_CAP_BYTES
    assert len(resp.criterion_failures) == 2000
    assert all(len(f.reason.encode()) < 1000 for f in resp.criterion_failures)


def test_small_responses_are_unchanged() -> None:
    from cheeseless.adapters.inbound.uds import mapping

    view, _ = _many_failures(3, 10)
    resp = mapping.agent_view_to_run_response(view)
    assert not any(f.reason.endswith(TRUNCATION_MARKER) for f in resp.criterion_failures)


@pytest.mark.parametrize("builder", ["run", "status"])
def test_metadata_that_cannot_fit_yields_a_bounded_infra_error(builder: str) -> None:
    from cheeseless.adapters.inbound.uds import mapping

    view, _ = _many_failures(6000, 100)
    fn = (
        mapping.agent_view_to_run_response
        if builder == "run"
        else mapping.agent_view_to_status_response
    )
    resp = fn(view)
    assert _wire(builder, resp) <= mapping.RESPONSE_CAP_BYTES
    assert resp.WhichOneof("outcome") == "error"
    assert resp.error.code == error_pb2.ERROR_CODE_INFRA_ERROR
    assert len(resp.criterion_failures) == 0


@pytest.mark.parametrize("builder", ["run", "status"])
def test_oversized_result_without_failures_is_bounded(builder: str) -> None:
    from cheeseless.adapters.inbound.uds import mapping

    view, _ = _many_failures(120000, 1)
    view = AgentView(view.outcome, ())
    fn = (
        mapping.agent_view_to_run_response
        if builder == "run"
        else mapping.agent_view_to_status_response
    )
    resp = fn(view)
    assert _wire(builder, resp) <= mapping.RESPONSE_CAP_BYTES
    assert resp.WhichOneof("outcome") == "error"


@pytest.mark.parametrize("builder", ["run", "status"])
def test_escaped_text_is_budgeted_against_json_wire_bytes(builder: str) -> None:
    from cheeseless.adapters.inbound.uds import mapping

    view, _ = _many_failures(500, 5000)
    fn = (
        mapping.agent_view_to_run_response
        if builder == "run"
        else mapping.agent_view_to_status_response
    )
    resp = fn(view)
    wire = _wire(builder, resp)
    # protobuf size alone would have understated this by roughly 3x
    assert wire <= mapping.RESPONSE_CAP_BYTES
    assert wire > mapping.RESPONSE_CAP_BYTES // 2
    assert all(f.reason.endswith(TRUNCATION_MARKER) for f in resp.criterion_failures)


def test_smoke_test_failed_criterion_id_reaches_mcp_and_uds() -> None:
    from cheeseless.adapters.inbound.uds.mapping import gate_error_from_proto, gate_error_to_proto
    from cheeseless.domain.errors import ErrorCode, ErrorDetails, gate_error

    error = gate_error(ErrorCode.SMOKE_TEST_FAILED, details=ErrorDetails(criterion_id="normalize"))
    assert gate_error_to_dict(error)["details"]["criterion_id"] == "normalize"  # type: ignore[index]
    assert gate_error_from_proto(gate_error_to_proto(error)).details.criterion_id == "normalize"
