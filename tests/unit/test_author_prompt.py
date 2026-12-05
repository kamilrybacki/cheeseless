"""The tests-phase author instruction states the hidden-test conventions the gate enforces."""

from __future__ import annotations

from cheeseless.domain.dlp import ARTIFACT_CLASSES, MIN_SENTINELS_PER_CLASS, SENTINEL_SHAPE
from cheeseless.domain.evaluation import CANDIDATE_FIXTURE, CRITERION_MARKER, HIDDEN_SUITE_DIR
from cheeseless.domain.holdout import MIN_TESTS_PER_CRITERION
from cheeseless.domain.session_role import SessionRole, dev_home_entries


def _author_text() -> str:
    ((_, content),) = dev_home_entries(SessionRole.AUTHOR, dev=True)
    return content.decode()


def test_prompt_names_the_hidden_directory_and_marker_and_fixture() -> None:
    text = _author_text()
    assert f"{HIDDEN_SUITE_DIR}/" in text
    assert f"@pytest.mark.{CRITERION_MARKER}(" in text
    assert f"`{CANDIDATE_FIXTURE}`" in text


def test_the_constants_are_the_ones_the_gate_uses() -> None:
    assert (HIDDEN_SUITE_DIR, CRITERION_MARKER, CANDIDATE_FIXTURE) == (
        "acceptance/hidden",
        "criterion",
        "candidate",
    )


def test_prompt_states_the_sentinel_format_and_minimum() -> None:
    text = _author_text()
    assert SENTINEL_SHAPE in text
    assert "CANARY" in text
    assert f"at least {MIN_SENTINELS_PER_CLASS}" in text
    for cls in ARTIFACT_CLASSES:
        assert cls in text


def test_prompt_states_the_per_criterion_test_minimum() -> None:
    assert f"at least {MIN_TESTS_PER_CRITERION} tests" in _author_text()
