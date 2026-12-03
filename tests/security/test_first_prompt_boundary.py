"""The first prompts handed to view-only agents never carry hidden material (AGENTS.md)."""

from __future__ import annotations

from cheeseless.app.first_prompt import coder_prompt, reference_prompt
from cheeseless.domain.contract import Contract
from cheeseless.domain.task import Criterion, Example

HIDDEN = ("HIDDEN-TEST-CANARY", "RUN-CMD-CANARY", "ENV-VALUE-CANARY", "TRANSCRIPT-CANARY")


def _contract() -> Contract:
    return Contract(
        lineage_id="lin",
        criteria=(Criterion(id="c1", description="d", examples=(Example("1", "2"),)),),
        run=("RUN-CMD-CANARY",),
        env=(("K", "ENV-VALUE-CANARY"),),
        spec="public spec",
    )


def test_neither_prompt_contains_hidden_material() -> None:
    for text in (
        reference_prompt(_contract()),
        reference_prompt(_contract(), headless=True),
        coder_prompt(),
    ):
        for canary in HIDDEN:
            assert canary not in text
        assert "hidden" not in text.lower() or "never" in text.lower()
