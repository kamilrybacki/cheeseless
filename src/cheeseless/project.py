"""Where a task lives on disk.

One directory per repository, one inside it per task. Nothing in it is ever mounted into a
box as a whole, and nothing in it is needed once the task is published.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from cheeseless import barrier
from cheeseless import contract as contracts
from cheeseless.contract import Contract, ContractError
from cheeseless.journal import Journal
from cheeseless.state import OPERATOR, Event, State, fold
from cheeseless.trees import ACCEPTANCE, CONTRACT, Trees, find_repository

_EDITORS = ("*.sw[op]", "*~", ".#*")  # what editors leave next to an open file


def state_home() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(base) / "cheeseless"


def exposes_tasks(path: Path) -> bool:
    """Would a box that mounts ``path`` see hidden tests, of whatever task?"""
    home, path = state_home().resolve(), path.expanduser().resolve()
    return home.is_relative_to(path) or path.is_relative_to(home)


def clear(path: Path) -> None:
    """Remove whatever is at ``path``. An agent may have been there: links are not followed, and
    directories may be locked, or nested deeper than Python can go."""
    if path.is_dir() and not path.is_symlink():
        subprocess.run(["chmod", "-R", "u+rwx", "--", path], capture_output=True)
    done = subprocess.run(["rm", "-rf", "--", path], capture_output=True)
    if done.returncode != 0:
        raise OSError(f"cannot remove {path}: {done.stderr.decode(errors='replace').strip()}")


@dataclass(frozen=True)
class Project:
    """The operator's repository."""

    repo: Path

    @classmethod
    def find(cls, start: Path) -> Project:
        return cls(find_repository(start))

    @property
    def contract_dir(self) -> Path:
        return self.repo / ACCEPTANCE / CONTRACT

    @cached_property
    def root(self) -> Path:
        digest = hashlib.sha256(str(self.repo.resolve()).encode()).hexdigest()[:8]
        return state_home() / f"{self.repo.name}-{digest}"

    def contract(self) -> Contract:
        """The contract in the operator's checkout; raises :class:`ContractError`."""
        paths = [
            self.contract_dir / name for name in (contracts.CRITERIA_FILE, contracts.SPEC_FILE)
        ]
        if links := [path.name for path in paths if path.is_symlink()]:
            raise ContractError([f"{name} is a link: put the text itself there" for name in links])
        texts = [p.read_bytes().decode(errors="replace") if p.is_file() else "" for p in paths]
        return contracts.parse(texts[0], texts[1])

    def tasks(self) -> list[Task]:
        """Known tasks, the one that moved last first."""
        journals = sorted(
            self.root.glob("*/journal.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True
        )
        return [Task(self, path.parent) for path in journals]

    def task(self, name: str = "") -> Task | None:
        """The named task, or the one the checkout's contract names, or the latest one."""
        if not name:
            try:
                name = self.contract().task
            except (ContractError, OSError):
                known = self.tasks()
                return known[0] if known else None
        found = Task(self, self.root / name)
        return found if found.journal.path.exists() else None

    def open(self, *, reference: bool) -> Task:
        """Start the task the checkout's contract describes, from the current commit."""
        contract = self.contract()
        task = Task(self, self.root / contract.task)
        baseline = task.trees.head()
        tree = task.trees.subtree(baseline, ACCEPTANCE)
        clear(task.acceptance)
        task.trees.export(tree, task.acceptance)
        task.take_contract()
        events: list[Event] = [
            {
                "type": "opened",
                "task": contract.task,
                "baseline": baseline,
                "reference": reference,
            },
            task.acceptance_event(OPERATOR),
        ]
        task.journal.append("open", events)
        return task


@dataclass(frozen=True)
class Task:
    project: Project
    root: Path

    @property
    def name(self) -> str:
        return self.root.name

    @cached_property
    def journal(self) -> Journal:
        return Journal(self.root / "journal.jsonl")

    @cached_property
    def trees(self) -> Trees:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        return Trees(self.project.repo, self.root)

    @property
    def acceptance(self) -> Path:
        return self.root / ACCEPTANCE

    @property
    def lock(self) -> Path:
        return self.root / "lock"

    @property
    def notes(self) -> Path:
        """Messages dropped here while a run is active; the loop picks them up."""
        return self.root / "notes"

    def role_dir(self, kind: str, role: str) -> Path:
        path = self.root / kind / role
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        return path

    def turn_dir(self, number: int, role: str) -> Path:
        return self.root / "turns" / f"{number:04d}-{role}"

    def state(self) -> State:
        return fold(self.journal.events())

    # -- the acceptance directory ----------------------------------------------------------

    def digests(self) -> tuple[str, str]:
        """(spec, acceptance): the public contract, and everything."""
        whole = self.trees.snapshot(self.acceptance)
        return self.trees.subtree(whole, CONTRACT), whole

    def acceptance_event(self, by: str) -> Event:
        spec, whole = self.digests()
        return {"type": "acceptance", "by": by, "spec": spec, "acceptance": whole}

    def checkout_spec(self) -> str:
        """The digest of the contract as it is now in the operator's checkout."""
        source = self.project.contract_dir
        return self.trees.snapshot(source, ignore=_EDITORS) if source.is_dir() else self.trees.empty

    def take_contract(self) -> None:
        """Copy the contract from the operator's checkout."""
        spec = self.checkout_spec()
        target = self.acceptance / CONTRACT
        clear(target)
        self.trees.export(spec, target)

    def give_contract(self, spec: str) -> None:
        """Show the operator a contract the test writer changed, in the operator's checkout.

        Files that git ignores there are the operator's own, and stay.
        """
        target = self.project.contract_dir
        for name in self.trees.files(self.checkout_spec()).keys() - self.trees.files(spec).keys():
            (target / name).unlink(missing_ok=True)
        self.trees.export(spec, target)

    def contract(self, acceptance: str) -> Contract:
        """The contract inside a snapshot of the acceptance tree."""
        return self.contract_of(self.trees.subtree(acceptance, CONTRACT))

    def contract_of(self, spec: str) -> Contract:
        files = self.trees.files(spec)
        yaml, text = (
            files.get(name, b"").decode(errors="replace")
            for name in (contracts.CRITERIA_FILE, contracts.SPEC_FILE)
        )
        return contracts.parse(yaml, text)

    def public_text(self, spec: str) -> str:
        """Everything a coder can read about the task in one contract version."""
        return "\n".join(c.decode(errors="replace") for c in self.trees.files(spec).values())

    def hidden_files(self, acceptance: str) -> dict[str, bytes]:
        files = self.trees.files(acceptance)
        return {p: c for p, c in files.items() if not p.startswith(f"{CONTRACT}/")}

    def projection(self, baseline: str) -> str:
        """The project at its starting point, without anything about the acceptance tests."""
        return self.trees.without(self.trees.subtree(baseline, ""), ACCEPTANCE)

    def gives_away(
        self, text: str, acceptance: str, baseline: str, *, public: str = "", most: int = 5
    ) -> list[str]:
        """What ``text`` would tell a coder about the hidden tests: values that are neither in the
        contract (``public``, or the one in ``acceptance``) nor in the project it starts from.

        Whatever goes from the hidden to the public side passes here.
        """
        known = self.public_text(public or self.trees.subtree(acceptance, CONTRACT))
        found = barrier.quoted(text, self.hidden_files(acceptance), known, most=most)
        old = self.trees.mentioned(self.projection(baseline), found)
        return [value for value in found if value not in old]


def summary(names: Sequence[str], limit: int = 5) -> str:
    """The first few names of a long list."""
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more
