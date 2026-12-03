"""A frozen task: its freeze digest, budget lineage and public criteria (Q27, I5)."""

import re
from dataclasses import dataclass

from cheeseless.domain import ids
from cheeseless.domain.limits import DEFAULT

# Aliases of the default limits; the operator's effective limits live in ContractLimits.
DESCRIPTION_LIMIT = DEFAULT.description_chars
SPEC_LIMIT = DEFAULT.spec_chars
EXAMPLE_TEXT_LIMIT = DEFAULT.example_chars
EXAMPLES_PER_CRITERION = DEFAULT.examples_per_criterion
NODE_ID = re.compile(r"\.py::")


@dataclass(frozen=True, slots=True)
class Example:
    """Public text input and expected output; never an executable test."""

    input: str
    expected_output: str

    def __post_init__(self) -> None:
        if not isinstance(self.input, str) or not isinstance(self.expected_output, str):
            raise ValueError("examples input and expected_output must be strings")


@dataclass(frozen=True, slots=True)
class Criterion:
    """A public acceptance criterion. The description is shown to the agent."""

    id: str
    description: str
    examples: tuple[Example, ...] | None = None

    def __post_init__(self) -> None:
        if self.examples is not None and (
            not isinstance(self.examples, tuple)
            or not all(isinstance(e, Example) for e in self.examples)
        ):
            raise ValueError("examples must be a tuple of Example values")
        ids.criterion_id(self.id)
        d = self.description
        if not isinstance(d, str) or not d.strip():
            raise ValueError("criterion description must not be empty")


@dataclass(frozen=True, slots=True)
class Task:
    """``task_id`` is the freeze digest; ``lineage_id`` keys the run budget (I5)."""

    task_id: str
    lineage_id: str
    criteria: tuple[Criterion, ...]

    def __post_init__(self) -> None:
        ids.sha256_hex(self.task_id, "task id")
        ids.lineage_id(self.lineage_id)
        if not isinstance(self.criteria, tuple) or not self.criteria:
            raise ValueError("a task needs at least one criterion")
        if not all(isinstance(c, Criterion) for c in self.criteria):
            raise ValueError("criteria must be Criterion values")
        if len({c.id for c in self.criteria}) != len(self.criteria):
            raise ValueError("duplicate criterion id")

    def criterion(self, criterion_id: str) -> Criterion:
        for c in self.criteria:
            if c.id == criterion_id:
                return c
        raise KeyError(criterion_id)

    @property
    def criterion_ids(self) -> tuple[str, ...]:
        return tuple(c.id for c in self.criteria)
