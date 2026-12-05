"""The tests-phase author instruction states the hidden-test conventions the gate enforces."""

from __future__ import annotations

from cheeseless.domain.dlp import (
    _SENTINEL,
    ARTIFACT_CLASSES,
    MIN_SENTINELS_PER_CLASS,
    SENTINEL_SHAPES,
)
from cheeseless.domain.evaluation import (
    CANDIDATE_FIXTURE,
    CRITERION_MARKER,
    HIDDEN_SUITE_DIR,
    HIDDEN_SUITE_SUBDIR,
)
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
    for shape in SENTINEL_SHAPES:
        assert shape in text
    assert "CANARY" in text
    assert f"at least {MIN_SENTINELS_PER_CLASS}" in text
    for cls in ARTIFACT_CLASSES:
        assert cls in text


def test_prompt_states_the_per_criterion_test_minimum() -> None:
    assert f"at least {MIN_TESTS_PER_CRITERION} tests" in _author_text()


def test_both_sentinel_forms_are_shown_in_full() -> None:
    assert SENTINEL_SHAPES == (
        "CHEESELESS-SENTINEL-<6-64 chars of [A-Za-z0-9_-]>",
        "CHEESELESS-CANARY-<6-64 chars of [A-Za-z0-9_-]>",
    )


def test_the_compiled_sentinel_pattern_is_pinned() -> None:
    assert _SENTINEL.pattern == rb"CHEESELESS-(?:SENTINEL|CANARY)-[A-Za-z0-9_-]{6,64}"


def test_the_prompt_says_the_fixture_rule_is_not_enforced_and_names_run() -> None:
    text = _author_text()
    assert "not something the runner enforces" in text
    assert "candidate.run(" in text


def test_the_author_driver_is_rendered_from_the_shared_constants() -> None:
    from cheeseless.app.author_driver import DRIVER

    assert "@@" not in DRIVER
    assert f'iter_markers("{CRITERION_MARKER}")' in DRIVER
    assert f'pytest.fixture(name="{CANDIDATE_FIXTURE}")' in DRIVER
    assert f'args = ["{HIDDEN_SUITE_SUBDIR}",' in DRIVER


def test_the_prompt_says_whitespace_is_stripped_for_all_forms() -> None:
    text = _author_text()
    assert "For all four forms" in text
    assert "both as-is and with ASCII whitespace removed" in text
