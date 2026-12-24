"""What the operator can do with a task.

No command waits for an agent. ``step`` hands the task's lock to a detached worker, and the
commands that wait only watch that lock: nothing is lost when a caller goes away. A second
caller, on a command line or through MCP, sees the same task because everything is read from
its directory each time.
"""

from __future__ import annotations

import fcntl
import json
import math
import os
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from functools import cached_property, wraps
from pathlib import Path
from typing import TextIO

from cheeseless import engines
from cheeseless import turn as turns
from cheeseless.config import Config, ConfigError, load, user_file
from cheeseless.contract import CRITERIA_FILE, SPEC_FILE, Contract, ContractError
from cheeseless.drivers import clean, short
from cheeseless.engines import Engine, EngineError
from cheeseless.journal import JournalError, exclusive
from cheeseless.loop import Loop
from cheeseless.project import Project, Task, holds, private, state_home, summary
from cheeseless.replies import (
    FOLDER,
    NAMES,
    Reply,
    Story,
    View,
    bullets,
    called,
    no_task,
    reply,
    said,
)
from cheeseless.sandbox import SandboxError
from cheeseless.state import AGENTS, REFERENCE, WRITER, State, next_step
from cheeseless.suite import tools
from cheeseless.trees import GitError

__all__ = ["Operator", "OperatorError", "Reply", "advance"]

_POLL_SECONDS = 0.2
_LOCK_PATIENCE = 0.5
_STOP_SECONDS = 10.0
_LOG = "worker.log"
_HEARD = "heard"
_KNOWN = (
    *(ConfigError, ContractError, EngineError, GitError),
    *(JournalError, SandboxError, OSError),
)


class OperatorError(RuntimeError):
    """A request that makes no sense now; the message says what to do instead."""


class _Busy(OperatorError):
    """A worker holds the task."""


def _plainly[**P, R](command: Callable[P, R]) -> Callable[P, R]:
    """Whatever the modules below complain about, as the one kind of error that callers show."""

    @wraps(command)
    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return command(*args, **kwargs)
        except _KNOWN as exc:
            raise OperatorError(clean(str(exc))) from exc

    return call


class Operator:
    """The commands, for the repository that ``start`` is in."""

    def __init__(self, start: Path) -> None:
        try:
            self.project = Project.find(start)
        except GitError as exc:
            raise OperatorError(
                f"{start} is not in a git repository that can be used. cheeseless works on one "
                "with at least one commit: go to the project, or create one with `git init`.\n"
                f"{exc}"
            ) from exc
        except SandboxError as exc:
            raise OperatorError(str(exc)) from exc

    @cached_property
    def config(self) -> Config:
        return load(self.project.repo)

    @cached_property
    def engine(self) -> Engine:
        return engines.load(self.config.engine)

    # -- looking ---------------------------------------------------------------------------

    @_plainly
    def status(self) -> Reply:
        """Where things stand, and what happened since the operator's last decision."""
        return self._status()

    @_plainly
    def wait(self, seconds: float) -> Reply:
        """Watch the work for at most ``seconds``; back at once when nothing is running."""
        return self._watch(self._task(latest=True), seconds)

    @_plainly
    def log(self, *, last: int = 20, turn: int = 0, hidden: bool = False) -> Reply:
        """The last events, or one turn in full. ``hidden`` includes the test writer's side."""
        view = self._view(self._task(latest=True))
        told = list(Story(hidden=hidden).tell(view.lines))
        data = view.data(len(view.lines))
        if turn:
            data |= self._turn(view, turn, last, hidden)
            told = [t for t in told if t.event["type"] == "turn"][turn - 1 : turn]
        data["happened"] = [*(t.text for t in told[-last:]), *self._guess()]
        return reply(data)

    def follow(self) -> Iterator[str]:
        """What happens, line by line as it happens, until the worker stops."""
        task = self._task(latest=True)
        heard, shown = self._heard(task), ("", "")
        while True:
            view = self._view(task)
            yield from (told.text for told in view.told if told.line > heard)
            heard = len(view.lines)
            self._mark(task, heard)
            now = view.activity()
            if now[0] and now[0] != shown[0]:
                yield f"      {now[0]} ..."
                if view.by_hand:
                    yield view.data(heard)["next"]
            if now[1] and now != shown:
                yield f"        {now[1]}"
            shown = now
            if not view.running:
                return
            time.sleep(_POLL_SECONDS)

    # -- acting ----------------------------------------------------------------------------

    @_plainly
    def contract(self, spec: str = "", criteria: str = "") -> Reply:
        """Check the contract in the checkout, with the files replaced whose text is given."""
        if why := self.project.misplaced():
            raise OperatorError(why)
        folder = self.project.contract_dir
        for name, text in ((SPEC_FILE, spec), (CRITERIA_FILE, criteria)):
            if text.strip():
                folder.mkdir(parents=True, exist_ok=True)
                place = folder / name
                place.unlink(missing_ok=True)  # it may be a link, or have a second name elsewhere
                with place.open("x", encoding="utf-8", errors="replace") as file:
                    file.write(text.rstrip("\n") + "\n")
        found = self._contract()
        start = short(shlex.join(found.run)).replace("`", "'")  # it may have come with a clone
        notes = [
            f"{FOLDER} is valid: task {found.task}, started with `{start}`, "
            f"{len(found.ids)} criteria: {', '.join(found.ids)}"
        ]
        try:
            self._tools(found)
        except SandboxError as exc:
            notes.append(f"this machine is not ready for it: {exc}")
        return self._status(notes)

    @_plainly
    def step(
        self, *, wait: float, everything: bool = False, more: bool = False, approved: bool = False
    ) -> Reply:
        """Start what comes next and watch it for ``wait`` seconds.

        One step is one agent's turn with the host's checks around it. ``everything`` goes on
        until the operator is needed, ``more`` allows turns beyond a limit that was reached, and
        ``approved`` locks tests that pass every check without asking.
        """
        if self.project.contract_dir.is_dir():
            # An edit that cannot be used must not go unnoticed, and no turn is paid for in vain.
            self._tools(self._contract())
        notes: list[str] = []
        task = self.project.task()
        if task is None:
            self._which()
            task = self._open()
            notes += self._left_out(task)
        if approved and not task.state().with_reference:
            raise OperatorError(
                "Tests can be approved in advance only when a reference tries them, and this task "
                "has none. Run it without `--yes` and approve them yourself."
            )
        crash = self._crash(task)
        with suppress(_Busy), _hold(task) as lock:  # when busy: watch what runs already
            if crash:
                task.journal.append("crash", [{"type": "crash", "text": crash}])
                (task.root / _LOG).unlink()
            if self._unblock(task, more=more, approved=approved):
                flags = [*(["--all"] if everything else []), *(["--yes"] if approved else [])]
                self._start(task, lock, flags)
        return self._watch(task, wait, notes)

    @_plainly
    def tell(self, role: str, text: str, *, force: bool = False) -> Reply:
        """Send a message to a role. It is read at the start of the role's next turn."""
        task = self._task(ongoing=True)
        state = task.state()
        self._check_role(role, state)
        if not text.strip():
            raise OperatorError("The message is empty, so nothing was sent.")
        known = role == WRITER  # who knows the tests anyway
        values = [] if known else task.gives_away(text, state.acceptance, state.baseline)
        if values and not force:
            raise OperatorError(
                f"Nothing was sent: the message holds {len(values)} name(s) or value(s) that "
                f"occur only in the hidden tests, and the {NAMES[role]} must not learn them. "
                "Explain the rule from the spec, or make up an example of your own. If it is "
                f'a coincidence, run `cheeseless tell {role} "..." --force`: the test writer is '
                "asked then whether its tests need other values."
            )
        task.notes.mkdir(exist_ok=True)
        draft = task.notes / f"{time.time_ns()}.part"
        note = {"to": role, "text": text, "after": state.letters, "forced": bool(values)}
        draft.write_text(json.dumps(note))
        draft.rename(draft.with_suffix(".json"))
        notes = [f"the {NAMES[role]} reads it at the start of its next turn"]
        try:
            with _hold(task):
                self._loop(task).absorb()
        except _Busy:
            notes = [f"your message waits for the current step to end; {notes[0]}"]
        return self._answer(task, notes)

    @_plainly
    def approve(self, tests: str = "", *, by: str) -> Reply:
        """Lock the tests that the user has seen, so that the coder can start.

        ``tests`` is the id that a reply gave them. Without it, or when others wait by now, nothing
        is locked and the reply shows what there is to approve.
        """
        task = self._task(ongoing=True)
        if not by.strip():
            raise OperatorError("Nothing was approved: say who did it, with the user's name.")
        with _hold(task):
            loop = self._loop(task)
            loop.absorb()
            ready = next_step(loop.state, self.config.limits).kind == "lock"
            if meant := ready and tests == loop.state.version:
                loop.approve(by)
        if not ready:
            raise self._instead("There is nothing to approve now.")
        if meant:
            return self._answer(task)
        why = "an approval has to give the id of the tests that the user has seen"
        if tests:
            why = "that id belongs to other tests than the ones that wait now"
        return self._answer(task, [f"nothing was approved: {why}. Show the user what follows"])

    @_plainly
    def assign(self, role: str, agent: str) -> Reply:
        """Let another agent play a role from its next turn on."""
        task = self._task(ongoing=True)
        state = task.state()
        self._check_role(role, state)
        if agent not in self.config.agents:
            raise OperatorError(
                f"There is no agent {agent!r}. You have: {', '.join(self.config.agents)}. "
                f"Others are described in {user_file()}."
            )
        events = [{"type": "assigned", "role": role, "agent": agent}]
        events += [{"type": "retry"}] if state.trouble else []  # this may have been the cure
        with _hold(task):
            task.journal.append("assign", events)
        return self._answer(task)

    @_plainly
    def stop(self) -> Reply:
        """End what is running. The task stays, and ``step`` goes on from there."""
        task, ended = self._task(), False
        try:
            with _hold(task):
                stopped = self._stop_turn(task)
        except _Busy:
            ended = self._end_worker(task)
            try:
                with _hold(task):  # nobody can start the next turn before this one is recorded
                    stopped = self._stop_turn(task)
            except _Busy:
                raise OperatorError(
                    f"The work on {task.name} could not be stopped, or it was started again. "
                    f"`fuser {task.lock}` names the process: show that to the user."
                ) from None
        return self._answer(
            task, ["the work was stopped" if ended or stopped else "nothing was running"]
        )

    # -- behind the commands ---------------------------------------------------------------

    def _task(self, *, ongoing: bool = False, latest: bool = False) -> Task:
        """The task that a command is about. ``latest`` is for commands that only look."""
        task = self.project.task(latest=latest)
        if task is None:
            self._which()
            raise self._instead("There is no task yet.")
        if ongoing and task.state().published:
            raise self._instead(f"Task {task.name} is done.")
        return task

    def _which(self) -> None:
        """Raise if there are tasks and the checkout does not say which one is meant."""
        known = self.project.task(latest=True)
        if known and not self.project.named():
            raise OperatorError(
                f"Nothing was done: {FOLDER}/{CRITERIA_FILE} names no task now, so it is not "
                f"clear which one you mean. The latest is {known.name}, and `cheeseless status` "
                "shows it. Put the contract of your task back, or go back to its branch, and run "
                "this again."
            )

    def _instead(self, why: str) -> OperatorError:
        return OperatorError(f"{why}\n\nNext: {self._status().data['next']}")

    def _view(self, task: Task) -> View:
        running = _busy(task)  # asked first: the journal then has all that a worker did
        crash = "" if running else self._crash(task)
        return View(task, self.config, self.engine, running=running, crash=crash)

    def _loop(self, task: Task) -> Loop:
        return Loop(task, self.config, self.engine)

    def _contract(self) -> Contract:
        try:
            return self.project.contract()
        except ContractError as exc:
            raise OperatorError(
                f"The contract in {self.project.contract_dir} cannot be used yet:\n"
                f"{bullets(exc.problems)}\nCorrect that, then check it with `cheeseless "
                "contract`. `cheeseless guide` shows what belongs in it."
            ) from exc

    def _tools(self, contract: Contract) -> None:
        tools(contract, self.config.sandbox, contract.commands)

    def _open(self) -> Task:
        task = Task(self.project, self.project.root / self._contract().task)
        if holds(self.project.repo, state_home()):
            raise OperatorError(
                f"Nothing was started: {state_home()}, where hidden tests are kept, is inside this "
                "repository, and one `git add` would hand them to the next coder. Point "
                "XDG_STATE_HOME somewhere else."
            )
        for place in (state_home(), self.project.root, task.root):
            private(place)
        with _hold(task):  # somebody else may be opening it as well
            return self.project.task() or self.project.open(reference=self.config.reference)

    def _left_out(self, task: Task) -> list[str]:
        """What the project has and no agent will see: a task starts from the files of a commit."""
        notes = []
        if modules := task.trees.nested(task.projection(task.state().baseline)):
            names = summary([*map(called, modules)])
            notes.append(f"submodules are empty directories for every agent: {names}")
        try:
            paths = task.trees.dirty()
        except GitError as exc:
            return [*notes, f"cheeseless cannot tell whether something is not committed: {exc}"]
        if paths:
            notes.append(
                f"not committed, so no agent will see it: {summary([*map(called, paths)])}. If it "
                "matters, run "
                f"`cheeseless stop`, commit it, and start over with another `task` name in {FOLDER}"
            )
        return notes

    def _elsewhere(self, name: str) -> list[str]:
        """To switch branches can switch tasks, too, and what was running keeps running."""
        others = [task.name for task in self.project.tasks() if task.name != name and _busy(task)]
        return [
            f"task {other} is running as well. Commands are about the task that {FOLDER} names "
            f"now: to follow {other} or to stop it, go back to the branch where you started it"
            for other in others
        ]

    def _turn(self, view: View, number: int, last: int, hidden: bool) -> dict[str, str]:
        """What a turn did and said, for the log."""
        roles = [t.event["role"] for t in view.told if t.event["type"] == "turn"]
        if view.state.running:
            roles.append(view.state.running)
        if not 0 < number <= len(roles):
            raise OperatorError(f"There is no turn {number}: there were {len(roles)} so far.")
        role = roles[number - 1]
        if role == WRITER and not hidden:
            raise OperatorError(
                f"Turn {number} was the test writer's, so it is about the hidden tests. If the "
                f"user wants you to look, run `cheeseless log --turn {number} --hidden`."
            )
        directory = view.task.turn_dir(number, role)
        transcript, end = directory / turns.TRANSCRIPT, turns.result(directory)
        there = transcript.exists()
        lines = transcript.read_text("utf-8", "replace").splitlines() if there else []
        more = [f"[... {len(lines) - last} lines before this: use -n]"] if len(lines) > last else []
        return {"transcript": "\n".join([*more, *lines[-last:]]), "said": end.text if end else ""}

    def _end_worker(self, task: Task) -> bool:
        """Was there a worker to end? Another command holds the task as well, for a moment."""
        told = False
        for number in (signal.SIGTERM, signal.SIGKILL):
            deadline, sent = time.monotonic() + _STOP_SECONDS, False
            while _busy(task) and time.monotonic() < deadline:
                pid = task.lock.read_text().strip()  # of a worker; other commands write none
                if pid and not sent:
                    with suppress(ProcessLookupError):
                        os.kill(int(pid), number)
                    told = sent = True
                time.sleep(0.05)
        if told:
            (task.root / _LOG).unlink(missing_ok=True)  # it did not crash
        return told

    def _stop_turn(self, task: Task) -> bool:
        """End the turn that runs, if one does. The caller holds the task.

        A turn that has ended well in the meantime is left for the next step to take in.
        """
        view = self._view(task)
        if not view.state.running:
            return False
        turns.stop(view.turn_dir)
        end, role = turns.result(view.turn_dir), view.state.running
        if end is None or end.ok:
            return True
        agent = view.state.agent.get(role) or self.config.roles[role].name
        event = {"type": "turn", "role": role, "agent": agent, "ok": False, "session": end.session}
        event |= {"seconds": round(end.seconds), "cost": end.cost, "refused": list(end.refused)}
        event |= {"reason": "the operator stopped it", "stopped": True}
        task.journal.append("turn", [event])
        return True

    def _check_role(self, role: str, state: State) -> None:
        roles = [r for r in AGENTS if r != REFERENCE or state.with_reference]
        if role not in roles:
            raise OperatorError(f"There is no role {role!r} in this task. Use {', '.join(roles)}.")

    def _status(self, notes: Sequence[str] = ()) -> Reply:
        task = self.project.task(latest=True)
        if task is not None:
            view = self._view(task)
            return reply(view.data(view.decided() - 1, [*notes, *self._aside(task, view.state)]))
        try:
            name = self.project.contract().task
        except ContractError as exc:
            name = ""
            if self.project.contract_dir.is_dir():
                notes = [*notes, f"{FOLDER} cannot be used yet: {exc}"]
        return reply(no_task(name, [*notes, *self._elsewhere(name)]))

    def _aside(self, task: Task, state: State) -> list[str]:
        """What is no event of this task, but may be news to the operator."""
        return [*self._guess(), *self._edited(task, state), *self._elsewhere(task.name)]

    def _guess(self) -> list[str]:
        """Say so when a reply is about a task that nobody named."""
        why = f"{FOLDER} names no task now, so this is about the latest one"
        return [] if self.project.named() else [why]

    def _edited(self, task: Task, state: State) -> list[str]:
        """What becomes of a contract in the checkout that is not the one the task has."""
        known = (state.spec, state.shown)
        if not self.project.contract_dir.is_dir() or task.checkout_spec() in known:
            return []
        try:
            self.project.contract()
        except ContractError as exc:
            return [f"{FOLDER} cannot be used as it is: {exc}. The task keeps the version it has"]
        return [f"{FOLDER} was changed; the next step takes that in and tells every role"]

    def _unblock(self, task: Task, *, more: bool, approved: bool) -> bool:
        """Take in what the operator changed, and say whether there is something to start."""
        loop = self._loop(task)
        loop.absorb()
        step = next_step(loop.state, self.config.limits)
        if step.needs in ("agent", "machine", "stalled"):
            task.journal.append("retry", [{"type": "retry", "recheck": step.needs == "stalled"}])
        elif step.needs == "limit" and more:
            task.journal.append("granted", [{"type": "granted"}])
        else:
            return step.kind not in ("wait", "done") and (step.kind != "lock" or approved)
        return True

    def _start(self, task: Task, lock: TextIO, flags: Sequence[str]) -> None:
        """Start a detached worker that holds the lock from its first moment."""
        fd = str(lock.fileno())
        worker = [sys.executable, "-P", "-m", "cheeseless", "advance"]
        worker += ["--task", task.name, "--lock", fd, *flags]
        with (task.root / _LOG).open("wb") as log:
            subprocess.run(
                [sys.executable, "-I", "-c", _DETACH, fd, *worker],
                cwd=self.project.repo,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                pass_fds=(lock.fileno(),),
            )

    def _crash(self, task: Task) -> str:
        """How the last worker died, if it did: one that ends well removes its log."""
        log = task.root / _LOG
        if _busy(task) or not log.exists():
            return ""
        lines = log.read_text(errors="replace").strip().splitlines()
        if not lines:
            return "something ended it from outside, such as a restart or a lack of memory"
        if task.repeats(lines[-1], task.state()):
            return f"a fault in cheeseless that has to do with hidden tests; for the user: {log}"
        return f"{said(lines[-1], 400)} (this is a fault in cheeseless; all of it: {log})"

    def _watch(self, task: Task, seconds: float, notes: Sequence[str] = ()) -> Reply:
        deadline = time.monotonic() + seconds
        by_hand = self.engine.patience == math.inf
        while _busy(task) and time.monotonic() < deadline:
            if by_hand and self._view(task).by_hand:
                break
            time.sleep(_POLL_SECONDS)
        return self._answer(task, notes)

    def _answer(self, task: Task, notes: Sequence[str] = ()) -> Reply:
        """Everything the operator has not heard yet."""
        view, heard = self._view(task), self._heard(task)
        self._mark(task, len(view.lines))
        return reply(view.data(heard, [*notes, *self._aside(task, view.state)]))

    @staticmethod
    def _heard(task: Task) -> int:
        """How many journal lines the operator knows. When in doubt it hears them again."""
        mark = task.root / _HEARD
        return int(mark.read_text() or 0) if mark.exists() else 0

    @staticmethod
    def _mark(task: Task, lines: int) -> None:
        (task.root / _HEARD).write_text(str(lines))


# -- the worker --------------------------------------------------------------------------------

# The worker is a child of this short-lived helper, not of the caller: a shell tool that gives up
# on a command kills everything the command has started.
_DETACH = (
    "import subprocess, sys;"
    "fd, *argv = sys.argv[1:];"
    "subprocess.Popen(argv, start_new_session=True, pass_fds=[int(fd)])"
)


def _busy(task: Task) -> bool:
    """Is a worker running? It holds the lock for as long as it lives."""
    try:
        with task.lock.open() as handle:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


@contextmanager
def _hold(task: Task) -> Iterator[TextIO]:
    """The task's lock. ``_busy`` holds it for an instant too, so one refusal proves nothing."""
    deadline = time.monotonic() + _LOCK_PATIENCE
    with ExitStack() as stack:
        while True:
            try:
                handle = stack.enter_context(exclusive(task.lock))
                break
            except JournalError as exc:
                if time.monotonic() > deadline:
                    raise _Busy(
                        "Work on this task is going on right now. Let it finish (`cheeseless "
                        "wait`), or end it (`cheeseless stop`)."
                    ) from exc
                time.sleep(0.02)
        yield handle


def advance(start: Path, name: str, lock: int, *, everything: bool, approved: bool) -> None:
    """What the worker does, with the lock that ``step`` handed to it."""
    os.set_inheritable(lock, False)
    os.pwrite(lock, str(os.getpid()).encode(), 0)  # so that ``stop`` can find it
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # cleans up boxes and temporary files
    operator = Operator(start)
    task = operator.project.task(name)
    if task is None:
        raise OperatorError(f"there is no task {name!r}")
    loop = Loop(task, operator.config, operator.engine, auto_approve=approved)
    step = loop.run(one=not everything)
    if step.kind in ("wait", "done"):
        operator.engine.attention(task.name, operator._view(task).notice())
    (task.root / _LOG).unlink()
