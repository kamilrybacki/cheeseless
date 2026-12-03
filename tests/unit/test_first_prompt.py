"""The host-built first prompts of the view-only roles: what they say and never say."""

from __future__ import annotations

from cheeseless.app.first_prompt import coder_prompt, reference_prompt
from cheeseless.domain.contract import Contract
from cheeseless.domain.task import Criterion, Example

SPEC = "# Spec\nThe tool prints the sum of two integers."
RUN_CANARY = "SECRET-RUN-COMMAND-CANARY"


def _contract() -> Contract:
    return Contract(
        lineage_id="lin-demo",
        criteria=(
            Criterion(
                id="add-two",
                description="Adds two integers",
                examples=(Example(input="1 2", expected_output="3"),),
            ),
            Criterion(id="reject-text", description="Rejects non-numbers"),
        ),
        run=(RUN_CANARY, "--go"),
        env=(("TOKEN_CANARY", "SECRET-ENV-CANARY"),),
        spec=SPEC,
    )


def test_reference_prompt_has_spec_criteria_and_done_instruction() -> None:
    text = reference_prompt(_contract())
    assert SPEC in text
    assert "add-two" in text and "Adds two integers" in text
    assert "1 2" in text and "3" in text
    assert "reject-text" in text
    assert "reference_done" in text
    assert "working tree" in text


def test_headless_reference_prompt_says_exit_and_never_names_the_missing_tool() -> None:
    text = reference_prompt(_contract(), headless=True)
    assert SPEC in text and "add-two" in text
    assert "reference_done" not in text
    assert "exit" in text
    assert reference_prompt(_contract(), headless=False) == reference_prompt(_contract())


def test_reference_prompt_never_carries_run_env_or_tests() -> None:
    text = reference_prompt(_contract())
    for forbidden in (RUN_CANARY, "SECRET-ENV-CANARY", "acceptance/tests", "pytest", "transcript"):
        assert forbidden not in text


def test_reference_prompt_without_a_spec_still_names_the_task() -> None:
    contract = Contract(
        lineage_id="lin-demo", criteria=(Criterion(id="a", description="d"),), run=("x",)
    )
    text = reference_prompt(contract)
    assert "reference_done" in text and "d" in text


def test_coder_prompt_points_at_public_files_and_gate_tools() -> None:
    text = coder_prompt()
    assert "acceptance/contract/spec.md" in text
    assert "gate_run" in text and "gate_status" in text
    assert "reference_done" not in text


def test_prompts_are_deterministic() -> None:
    assert reference_prompt(_contract()) == reference_prompt(_contract())
    assert coder_prompt() == coder_prompt()
