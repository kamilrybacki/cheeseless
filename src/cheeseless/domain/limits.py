"""Operator-tunable contract size limits and their content-free diagnostics (ADR 0021).

The limits bound how much public text a contract may carry. They are pure values;
the operator's ``limits.toml`` is read by an outbound adapter. A non-default set is
bound into the contract's identity, so a digest always names the limits it was
checked under.
"""

from dataclasses import dataclass, fields
from enum import StrEnum

from cheeseless.domain import ids


class ContractRule(StrEnum):
    """Which contract rule a diagnostic names. Closed set: never free text."""

    DESCRIPTION_CHARS = "description_chars"
    EXAMPLE_CHARS = "example_chars"
    SPEC_CHARS = "spec_chars"
    EXAMPLES_PER_CRITERION = "examples_per_criterion"
    CRITERION_ID = "criterion_id"
    DESCRIPTION_EMPTY = "description_empty"
    NODE_ID_IN_TEXT = "node_id_in_text"


@dataclass(frozen=True, slots=True)
class ContractLimits:
    description_chars: int = 500
    example_chars: int = 2000
    spec_chars: int = 64 * 1024
    examples_per_criterion: int = 20

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{f.name} must be a positive integer")

    @property
    def is_default(self) -> bool:
        return self == DEFAULT

    def non_default(self) -> dict[str, int]:
        """The keys that differ from the defaults: what enters the canonical bytes."""
        return {
            f.name: getattr(self, f.name)
            for f in fields(self)
            if getattr(self, f.name) != getattr(DEFAULT, f.name)
        }

    @classmethod
    def from_data(cls, data: object) -> "ContractLimits":
        """Strict inverse of ``non_default``: absent keys are defaults, junk is an error."""
        if not isinstance(data, dict):
            raise ValueError("limits must be a mapping")
        names = {f.name for f in fields(cls)}
        unknown = set(data) - names
        if unknown:
            raise ValueError("unknown contract limit keys")
        return cls(**data)


DEFAULT = ContractLimits()


class ContractValidationError(ValueError):
    """A contract broke a rule. Carries a diagnostic that never echoes contract text."""

    def __init__(
        self,
        rule: ContractRule,
        *,
        criterion_id: str | None = None,
        limit: int | None = None,
        actual: int | None = None,
    ) -> None:
        self.rule = rule
        self.criterion_id = _valid_id(criterion_id)
        self.limit = limit
        self.actual = actual
        parts = [f"contract rule {rule.value} violated"]
        if self.criterion_id is not None:
            parts.append(f"criterion {self.criterion_id}")
        if limit is not None and actual is not None:
            parts.append(f"limit {limit}, actual {actual}")
        super().__init__(", ".join(parts))


def _valid_id(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return ids.criterion_id(value)
    except ValueError:
        return None
