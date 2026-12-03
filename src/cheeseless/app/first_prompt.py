"""First prompts the host builds for agents that nobody can type to (pure, no I/O).

A reference or coder agent runs behind a view-only pane, so it must start from an
instruction the host supplies. Only public material goes in: the spec and the criteria
(id, description, examples). Never the run command, the environment, hidden tests or the
author's transcript.
"""

from __future__ import annotations

from cheeseless.domain.contract import Contract
from cheeseless.domain.task import Criterion

_REFERENCE_TASK = (
    "You are the reference implementer for a cheeseless dev session. Implement the spec "
    "below in the working tree (the current directory). {finish} "
    "Do not ask questions: nobody can answer."
)
_FINISH_TUI = "When the implementation is finished, call the `reference_done` MCP tool."
_FINISH_HEADLESS = "When the implementation is finished, exit; this run has no MCP tools."
_CODER_TASK = (
    "You are the implementer for a cheeseless dev session. Read the public spec and "
    "criteria in acceptance/contract/spec.md and acceptance/contract/criteria.yaml, then "
    "implement the spec in the working tree (the current directory). Use the `gate_run` MCP "
    "tool to check your work and `gate_status` to see the result. Stop when the gate "
    "passes. Do not ask questions: nobody can answer."
)


def _criterion(criterion: Criterion) -> str:
    lines = [f"- {criterion.id}: {criterion.description}"]
    for example in criterion.examples or ():
        lines.append(f"  example: input {example.input!r} -> expected {example.expected_output!r}")
    return "\n".join(lines)


def reference_prompt(contract: Contract, *, headless: bool = False) -> str:
    """The reference's task: the spec snapshot plus the public criteria.

    A TUI reference ends by calling ``reference_done``; a headless one has no such tool and
    ends by exiting (exit 0), so the closing instruction depends on the mode.
    """
    finish = _FINISH_HEADLESS if headless else _FINISH_TUI
    parts = [_REFERENCE_TASK.format(finish=finish)]
    if contract.spec:
        parts.append(f"## Spec\n\n{contract.spec.strip()}")
    parts.append("## Criteria\n\n" + "\n".join(_criterion(c) for c in contract.criteria))
    return "\n\n".join(parts) + "\n"


def coder_prompt() -> str:
    """The implementer's task: the public files to read and the gate tools to use."""
    return _CODER_TASK
