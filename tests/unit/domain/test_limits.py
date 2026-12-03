"""Operator contract limits and their content-free diagnostics (ADR 0021)."""

import hashlib

import pytest

from cheeseless.domain.contract import (
    Contract,
    canonical_contract_bytes,
    contract_data,
    parse_contract,
)
from cheeseless.domain.limits import (
    DEFAULT,
    ContractLimits,
    ContractRule,
    ContractValidationError,
)
from cheeseless.domain.task import (
    DESCRIPTION_LIMIT,
    EXAMPLE_TEXT_LIMIT,
    EXAMPLES_PER_CRITERION,
    SPEC_LIMIT,
)

GOLDEN_DATA = {
    "task": "toy",
    "build": [["python", "-m", "compileall", "src"]],
    "run": ["python", "-m", "toy"],
    "env": {"PYTHONPATH": "src"},
    "criteria": [
        {
            "id": "normalize",
            "description": "CLI normalises input",
            "examples": [{"input": "a", "expected_output": "b"}],
        },
        {"id": "other", "description": "Second"},
    ],
}
GOLDEN_BYTES = (
    b'{"build":[["python","-m","compileall","src"]],"criteria":[{"description":'
    b'"CLI normalises input","examples":[{"expected_output":"b","input":"a"}],'
    b'"id":"normalize"},{"description":"Second","id":"other"}],"env":{"PYTHONPATH":"src"},'
    b'"run":["python","-m","toy"],"spec":"# Spec\\nbody","task":"toy"}'
)
GOLDEN_DIGEST = "baacb1d9eaf1400d54bcaab847cae1c0103bdb3cc6ca3c95c9df6e355fec9003"


def _data(
    description: str = "d", examples: list[dict[str, str]] | None = None
) -> dict[str, object]:
    criterion: dict[str, object] = {"id": "c1", "description": description}
    if examples is not None:
        criterion["examples"] = examples
    return {"task": "toy", "run": ["python", "-m", "toy"], "criteria": [criterion]}


def test_defaults_and_legacy_aliases() -> None:
    assert (DEFAULT.description_chars, DEFAULT.example_chars) == (500, 2000)
    assert (DEFAULT.spec_chars, DEFAULT.examples_per_criterion) == (65536, 20)
    assert DESCRIPTION_LIMIT == DEFAULT.description_chars
    assert EXAMPLE_TEXT_LIMIT == DEFAULT.example_chars
    assert SPEC_LIMIT == DEFAULT.spec_chars
    assert EXAMPLES_PER_CRITERION == DEFAULT.examples_per_criterion
    assert DEFAULT.is_default


@pytest.mark.parametrize("bad", [0, -1, True, 1.5, "5", None])
def test_limits_reject_non_positive_or_non_int(bad: object) -> None:
    with pytest.raises(ValueError):
        ContractLimits(description_chars=bad)  # type: ignore[arg-type]


def test_limits_have_no_upper_ceiling() -> None:
    assert ContractLimits(spec_chars=10**9).spec_chars == 10**9


def test_default_contract_identity_is_unchanged() -> None:
    contract = parse_contract(GOLDEN_DATA, spec="# Spec\nbody")
    assert canonical_contract_bytes(contract) == GOLDEN_BYTES
    assert hashlib.sha256(GOLDEN_BYTES).hexdigest() == GOLDEN_DIGEST
    assert "limits" not in contract_data(contract)


def test_explicit_default_limits_add_nothing() -> None:
    contract = parse_contract(GOLDEN_DATA, spec="# Spec\nbody", limits=ContractLimits())
    assert canonical_contract_bytes(contract) == GOLDEN_BYTES


def test_non_default_limits_enter_the_canonical_bytes() -> None:
    wide = ContractLimits(description_chars=900)
    plain = parse_contract(GOLDEN_DATA, spec="s")
    bound = parse_contract(GOLDEN_DATA, spec="s", limits=wide)
    assert canonical_contract_bytes(bound) != canonical_contract_bytes(plain)
    assert contract_data(bound)["limits"] == {"description_chars": 900}
    assert b'"limits":{"description_chars":900}' in canonical_contract_bytes(bound)


def test_two_different_limits_give_different_bytes() -> None:
    a = parse_contract(GOLDEN_DATA, limits=ContractLimits(description_chars=900))
    b = parse_contract(GOLDEN_DATA, limits=ContractLimits(description_chars=901))
    assert canonical_contract_bytes(a) != canonical_contract_bytes(b)


def test_raised_limit_accepts_what_the_default_refuses() -> None:
    long = "x" * 600
    with pytest.raises(ContractValidationError):
        parse_contract(_data(long))
    contract = parse_contract(_data(long), limits=ContractLimits(description_chars=600))
    assert contract.criteria[0].description == long


def _diag(
    data: object, spec: str | None = None, limits: ContractLimits = DEFAULT
) -> ContractValidationError:
    with pytest.raises(ContractValidationError) as info:
        parse_contract(data, spec=spec, limits=limits)
    return info.value


def test_description_too_long_names_rule_limit_actual() -> None:
    err = _diag(_data("x" * 501))
    assert (err.rule, err.criterion_id, err.limit, err.actual) == (
        ContractRule.DESCRIPTION_CHARS,
        "c1",
        500,
        501,
    )
    assert isinstance(err, ValueError)


def test_example_too_long() -> None:
    err = _diag(_data(examples=[{"input": "i" * 2001, "expected_output": "o"}]))
    assert (err.rule, err.criterion_id, err.limit, err.actual) == (
        ContractRule.EXAMPLE_CHARS,
        "c1",
        2000,
        2001,
    )
    err = _diag(_data(examples=[{"input": "i", "expected_output": "o" * 2001}]))
    assert err.rule is ContractRule.EXAMPLE_CHARS


def test_too_many_examples() -> None:
    examples = [{"input": "i", "expected_output": "o"}] * 21
    err = _diag(_data(examples=examples))
    assert (err.rule, err.limit, err.actual) == (ContractRule.EXAMPLES_PER_CRITERION, 20, 21)


def test_spec_too_long_has_no_criterion() -> None:
    err = _diag(_data(), spec="s" * 65537)
    assert (err.rule, err.criterion_id, err.limit, err.actual) == (
        ContractRule.SPEC_CHARS,
        None,
        65536,
        65537,
    )


def test_invalid_criterion_id_is_content_free() -> None:
    data = _data()
    data["criteria"] = [{"id": "BAD ID", "description": "d"}]  # type: ignore[list-item]
    err = _diag(data)
    assert err.rule is ContractRule.CRITERION_ID
    assert err.criterion_id is None
    assert "BAD" not in str(err)


def test_empty_description_and_node_id() -> None:
    assert _diag(_data("  ")).rule is ContractRule.DESCRIPTION_EMPTY
    assert _diag(_data("see t.py::x")).rule is ContractRule.NODE_ID_IN_TEXT
    err = _diag(_data(examples=[{"input": "a.py::b", "expected_output": "o"}]))
    assert err.rule is ContractRule.NODE_ID_IN_TEXT
    assert err.criterion_id == "c1"


def test_contract_enforces_its_own_limits_when_built_directly() -> None:
    from cheeseless.domain.task import Criterion

    with pytest.raises(ContractValidationError):
        Contract(
            "toy",
            (Criterion("c1", "x" * 10),),
            ("run",),
            limits=ContractLimits(description_chars=5),
        )
