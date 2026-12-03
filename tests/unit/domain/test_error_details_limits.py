"""ADR 0021: description bound dropped, structured contract details, truncation."""

import pytest

from cheeseless.adapters.inbound.mapping import gate_error_to_dict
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
