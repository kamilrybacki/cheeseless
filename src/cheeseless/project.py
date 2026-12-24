"""Where a task lives on disk.

One directory per repository, one inside it per task. Nothing in it is ever mounted into a
box as a whole, and nothing in it is needed once the task is published.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from cheeseless import barrier
from cheeseless import contract as contracts
from cheeseless.contract import Contract, ContractError
from cheeseless.journal import Journal
from cheeseless.sandbox import SandboxError, clear, seen_by_all
from cheeseless.state import OPERATOR, Event, State, fold
from cheeseless.trees import ACCEPTANCE, CONTRACT, GitError, Trees, find_repository

_EDITORS = ("*.sw[op]", "*~", ".#*")  # what editors leave next to an open file


def state_home() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", ""))
    # A relative one means nothing: it would be another place for every directory we start in.
    return (base if base.is_absolute() else Path.home() / ".local" / "state") / "cheeseless"


def private(place: Path) -> None:
    """Make ``place`` a directory of ours that nobody else can enter.

    Who can write there reads the hidden tests, and decides what we run for the next turn.
    """
    for missing in reversed([p for p in (place, *place.parents) if not p.exists()]):
        missing.mkdir(mode=0o700, exist_ok=True)
    info = place.stat()
    if info.st_uid != os.geteuid():
        raise SandboxError(
            f"{place} belongs to another user of this machine, who could read the hidden tests "
            "there. Point XDG_STATE_HOME to a directory of your own"
        )
    if stat.S_IMODE(info.st_mode) & 0o077:
        place.chmod(0o700)


def holds(outer: Path, inner: Path) -> bool:
    """Is ``inner`` somewhere in ``outer``, or the same? A directory can have more than one name (a
    link, a bind mount), so this compares the directories themselves."""
    outer, inner = outer.expanduser().resolve(), inner.expanduser().resolve()
    above = (place for place in (inner, *inner.parents) if place.exists())
    return inner.is_relative_to(outer) or (outer.exists() and any(map(outer.samefile, above)))


def exposes_tasks(path: Path, project: Sequence[str] = ()) -> bool:
    """Would a box that mounts ``path`` see hidden tests, of whatever task?

    ``project`` are places in the operator's repository that hold the tests of earlier tasks. Those
    are hidden tests of the next one as well.
    """
    places = (state_home(), *map(Path, project))
    return any(holds(path, place) or holds(place, path) for place in places)


@dataclass(frozen=True)
class Project:
    """The operator's repository."""

    repo: Path

    @classmethod
    def find(cls, start: Path) -> Project:
        repo = find_repository(start)
        for what, place in (
            ("the repository", repo),
            ("your home directory", Path.home()),
            ("the state directory", state_home()),
        ):
            if seen_by_all(place):  # old tests in the history, keys, the hidden tests
                raise SandboxError(
                    f"{what} is {place}, in a part of the system that every box can see. "
                    "cheeseless works only when it is somewhere else"
                )
        project = cls(repo)
        for place in (state_home(), project.root):
            if place.exists():
                private(place)
        above = next(place for place in state_home().parents if place.exists())
        if above.stat().st_mode & (stat.S_IWOTH | stat.S_ISVTX) == stat.S_IWOTH:
            raise SandboxError(
                f"everybody may replace what is in {above}, and the hidden tests would be there. "
                "Point XDG_STATE_HOME to a directory of your own"
            )
        return project

    @property
    def contract_dir(self) -> Path:
        return self.repo / ACCEPTANCE / CONTRACT

    def misplaced(self) -> str:
        """Why nothing is read or written at the place of the contract, or "".

        A cloned repository can have a link there. What it leads to (keys, ``.git``) would become
        part of the contract: shown to every agent, and published with the tests.
        """
        for place in (self.repo / ACCEPTANCE, self.contract_dir):
            if place.is_symlink():
                name = place.relative_to(self.repo)
                return (
                    f"{name} is a link, and cheeseless follows none: put a directory in its place"
                )
        return ""

    @cached_property
    def root(self) -> Path:
        digest = hashlib.sha256(str(self.repo.resolve()).encode()).hexdigest()[:8]
        return state_home() / f"{self.repo.name}-{digest}"

    def contract(self) -> Contract:
        """The contract in the operator's checkout; raises :class:`ContractError`."""
        if why := self.misplaced():
            raise ContractError([why])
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

    def named(self) -> str:
        """The task that the contract in the checkout is about, or "" if it does not say."""
        file = self.contract_dir / contracts.CRITERIA_FILE
        try:
            if any(place.is_symlink() for place in (file, *file.parents[:2])):
                return ""
            return contracts.named(file.read_bytes().decode(errors="replace"))
        except OSError:
            return ""

    def task(self, name: str = "", *, latest: bool = False) -> Task | None:
        """The named task, or the one that the checkout's contract is about.

        If that says nothing, ``latest`` gives the task that moved last. This is for looking only:
        a message or an approval must not land in another task because a file is half-edited.
        """
        if name := name or self.named():
            found = Task(self, self.root / name)
            if not found.journal.path.exists():
                return None
            if found.foreign():
                raise SandboxError(
                    f"task {name} belongs to another repository that was here before: this one has "
                    f"no commit of it. Take another `task` name, or delete {found.root} if nobody "
                    "needs that task any more"
                )
            return found
        return next((task for task in self.tasks() if latest and not task.foreign()), None)

    def open(self, *, reference: bool) -> Task:
        """Start the task the checkout's contract describes, from the current commit."""
        contract = self.contract()
        private(state_home())
        private(self.root)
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
                "roots": task.trees.roots(baseline),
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
        private(self.root)
        return Trees(self.project.repo, self.root)

    def foreign(self) -> bool:
        """Was the task opened in another repository, one that was at this path before?"""
        opened = next(iter(self.journal.events()), {})
        first = opened.get("roots", [])  # an older version of cheeseless did not write them down
        return bool(first) and not self.trees.known([opened["baseline"], *first])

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
        if self.project.misplaced() or not source.is_dir():
            return self.trees.empty
        return self.trees.snapshot(source, ignore=_EDITORS)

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
        try:
            contract = self.contract(acceptance)
            named = contract.ids if contract.tests else ()
        except ContractError:
            named = ()  # its author is about to correct it
        # An input that a test puts together while it runs is in no file.
        hidden = {**self.hidden_files(acceptance), "": self.trees.kept(f"inputs/{acceptance}")}
        found = barrier.quoted(text, hidden, known, named=named)
        old = self.trees.mentioned(self.projection(baseline), found)
        return [value for value in found if value not in old][:most]

    def repeats(self, text: str, state: State) -> bool:
        """Would ``text`` tell the operator something about the hidden tests? In doubt it would.

        What the operator knows can reach a coder. So it hears only where the user can read this.
        """
        if not text:
            return False
        try:
            # What the test writer has in its directory can be newer than what is on record.
            versions = {state.acceptance, self.trees.snapshot(self.acceptance)}
            return any(
                # Public is the contract as the operator has seen it, not as it was just written.
                self.gives_away(text, version, state.baseline, public=state.shown, most=1)
                for version in versions
            )
        except (GitError, OSError):
            return True


def summary(names: Sequence[str], limit: int = 5) -> str:
    """The first few names of a long list."""
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more
