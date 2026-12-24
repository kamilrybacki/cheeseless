"""Everything the operator is told.

The operator is usually an agent that has never seen cheeseless and knows only what these
replies say. So each one tells what happened, where things stand and what to do next. Its
``text`` is made from its ``data`` alone, because some MCP clients show their model only one of
the two. What concerns the hidden tests is left out unless the operator asks for it.

Commands are written the way a shell takes them; ``mcp`` puts them in its own terms.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import Any

from cheeseless import turn as turns
from cheeseless.config import Config, user_file
from cheeseless.contract import CRITERIA_FILE, SPEC_FILE, ContractError
from cheeseless.drivers import clean
from cheeseless.engines import Engine
from cheeseless.project import Task
from cheeseless.state import (
    AGENTS,
    CODER,
    HOST,
    OPERATOR,
    REFERENCE,
    UNTESTED,
    WRITER,
    Event,
    State,
    fold,
    next_step,
)
from cheeseless.trees import ACCEPTANCE, CONTRACT

FOLDER = f"{ACCEPTANCE}/{CONTRACT}"
_HINTS_SHOWN = 10
# In the place of a text that repeats something of the hidden tests, or that nobody could compare.
_WITHHELD = (
    "(this may repeat hidden tests, so only the user should read it: `cheeseless log --hidden`)"
)
NAMES = {WRITER: "test writer", REFERENCE: "reference", CODER: "coder"}


@dataclass(frozen=True, slots=True)
class Reply:
    """``data`` for programs and ``text`` for readers say the same."""

    data: Mapping[str, Any]
    text: str


# -- the journal in words ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Told:
    """One event in words."""

    line: int  # of the journal, counted from 1
    event: Event
    text: str

    @property
    def decision(self) -> bool:
        """Was it the operator who did this?"""
        by_nature = self.event["type"] in ("opened", "assigned", "retry", "granted", "locked")
        return by_nature or OPERATOR in (self.event.get("by"), self.event.get("from"))


class Story:
    """Tells the journal: one line for every event that means something to the operator.

    ``state`` is what was known just before the event that is being told. ``hidden`` adds what
    only the test writer may know.
    """

    def __init__(self, *, hidden: bool = False) -> None:
        self.hidden = hidden
        self.state = State()
        self.tests: Mapping[str, int] = {}  # tests per criterion, as last checked

    def tell(self, lines: Iterable[Mapping[str, Any]]) -> Iterator[Told]:
        for number, line in enumerate(lines, 1):
            # A turn comes before what it changed.
            for event in sorted(line["events"], key=lambda e: e["type"] == "acceptance"):
                method = getattr(self, f"_{event['type']}", None)
                if text := method(event) if method else "":
                    yield Told(number, event, f"{_clock(line['at'])} {text}")
                self.state.apply(event)

    def _opened(self, e: Event) -> str:
        alone = "" if e.get("reference", True) else ", without a reference"
        return f"the task was opened from commit {e['baseline'][:10]}{alone}"

    def _acceptance(self, e: Event) -> str:
        if not self.state.spec:
            return ""  # part of opening the task
        if e["by"] == OPERATOR:
            text = "your change to the contract was taken in; every role gets the difference"
            if e.get("withheld") and not self.hidden:
                text += f". It replaced a change that the test writer had just made {_WITHHELD}"
            elif e.get("replaced"):
                text += (
                    ". It replaced a change that the test writer had just made. If that was "
                    f"right, add it to {FOLDER} again:\n{indent(e['replaced'])}"
                )
            return text
        if e["spec"] != self.state.spec:
            return "the test writer changed the contract"
        return "the test writer wrote or changed tests"

    def _shown(self, _e: Event) -> str:
        return f"the test writer's version of the contract is in {FOLDER} now"

    def _mail(self, e: Event) -> str:
        sender, to, text = e["from"], e["to"], said(e["text"], 300)
        if sender == OPERATOR:
            forced = ", although it repeats hidden tests" if e.get("forced") else ""
            return f"you told the {NAMES[to]}{forced}: {text}"
        if to == OPERATOR:
            return f"the {NAMES[sender]} asks you: {text}"
        if sender != HOST:
            verb = "asked" if e["kind"] == "question" else "answered"
            return f"the {NAMES[sender]} {verb} the {NAMES[to]}: {text}"
        if e["kind"] == "answer":
            return f"the {NAMES[to]} was told: {text}"
        if self.hidden and to == WRITER:
            return f"the host wrote to the test writer:\n{indent(e['text'])}"
        if e["kind"] == "not delivered":
            what = e.get("letter", "answer")
            return f"the test writer's {what} gave hidden values away and went back to be reworded"
        return ""  # it belongs to an event that is told

    def _turn(self, e: Event) -> str:
        name, took = turn_name(self.state, e["role"]), _span(e["seconds"])
        took += f", ${e['cost']:.2f}" if e.get("cost") else ""
        text = f"{name}: finished in {took}"
        if e.get("stopped"):
            text = f"{name}: stopped by you after {took}"
        elif not e["ok"]:
            after = f" after {took}" if e["seconds"] else ""  # nobody may be left who knows
            text = f"{name}: failed{after}: {_failure(e, hidden=self.hidden)}"
        if e.get("refused") and (self.hidden or not e.get("withheld")):
            text += f"; it asked for hosts it may not reach: {said(', '.join(e['refused']), 300)}"
        return text

    def _assigned(self, e: Event) -> str:
        return f"{e['agent']} plays the {NAMES[e['role']]} from now on"

    def _checked(self, e: Event) -> str:
        self.tests = e.get("tests", {})
        count = f"{sum(self.tests.values())} tests for {len(self.tests)} criteria"
        text = f"the host checked the tests: {count}, no problems"
        if e["problems"]:
            found = f"the host found {len(e['problems'])} problem(s) in the tests"
            text = f"{found}{_late(e)}; the test writer gets the list"
        if fresh := {*e.get("told", ())} - self.state.told:
            known = f"{len(fresh)} value(s) in them that a coder can read"
            text += f". The test writer is asked about {known}"
        if e.get("log"):
            text += (
                ". The project as it is now does not build in a box. That is fine if the build "
                "needs what is still to be written. If not, no program can pass: correct `build`, "
                f"or add what is missing to [sandbox] in {user_file()}\n{indent(e['log'])}"
            )
        return text

    def _crosschecked(self, e: Event) -> str:
        if e.get("reason"):
            return f"the reference's program {UNTESTED[e['reason']]}; the reference is told"
        if not e["failed"]:
            return "the reference's program passes all tests, twice"
        where = f" of {', '.join(e['criteria'])}" if e.get("criteria") else ""
        found = f"the reference's program fails {len(e['failed'])} test(s){where}{_late(e)}"
        return f"{found}; the test writer compares them with the spec"

    def _locked(self, e: Event) -> str:
        return f"the tests were approved by {e['by']} and locked"

    def _judged(self, e: Event) -> str:
        head, total = f"round {self.state.rounds + 1}", len(self.tests)
        if e.get("reason"):
            return f"{head}: the coder's program {UNTESTED[e['reason']]}, so nothing was tested"
        if e["passed"]:
            return f"{head}: all {total} criteria pass, held-back tests included"
        failing = [c for c in e["failed"] if c not in e["held"]]
        text = f"{head}: {total - len(e['failed'])} of {total} criteria pass"
        text += f"; failing: {', '.join(failing)}" if failing else ""
        text += f"; failing only held-back tests: {', '.join(e['held'])}" if e["held"] else ""
        return f"{text}{_late(e)}" if e["failed"] else f"{text}, but a public test fails"

    def _review(self, e: Event) -> str:
        who = NAMES[e.get("role", CODER)]
        return f"the test writer is asked to look at the tests that the {who} fails"

    def _crash(self, e: Event) -> str:
        return f"cheeseless had stopped in the middle of its work: {_short(e['text'], 500)}"

    def _trouble(self, e: Event) -> str:
        return _trouble(e, 300, hidden=self.hidden)

    def _retry(self, _e: Event) -> str:
        return "what failed is tried again"

    def _granted(self, _e: Event) -> str:
        return "more turns were allowed"

    def _published(self, e: Event) -> str:
        return f"branch {e['branch']} was made; the coder changed {said(e['changed'], 300)}"


def turn_name(state: State, role: str) -> str:
    """The next turn of ``role``. The number after # counts all turns; ``log`` takes that one."""
    number = sum(state.turns.values()) + 1
    return f"{NAMES[role]}, turn {state.turns.get(role, 0) + 1} (#{number})"


def _clock(at: str) -> str:
    then = datetime.fromisoformat(at).astimezone()
    today = then.date() == datetime.now().astimezone().date()
    return then.strftime("%H:%M" if today else "%Y-%m-%d %H:%M")


def _span(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} s"
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 90 else f"{minutes // 60} h {minutes % 60} min"


def _late(e: Event) -> str:
    """Tests that did not finish were not run, and that may be the fault of a limit."""
    minutes = e.get("late")
    return f" (they did not finish in {minutes:g} minutes, `suite_minutes`)" if minutes else ""


def _short(text: str, limit: int) -> str:
    text = " ".join(clean(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _ends(text: str, limit: int) -> str:
    """The same with the end instead of the middle: that is where a log says what went wrong."""
    head, whole = _short(text, limit // 2), _short(text, len(text) + 1)
    return whole if len(whole) <= limit else f"{head} {whole[-(limit - len(head) - 1) :]}"


def _in_quotes(line: str) -> str:
    return '"' + line.replace('"', "'") + '"'


def said(text: str, limit: int) -> str:
    """An agent's own words on one line, in quotes that they cannot close."""
    return _in_quotes(_short(text, limit))


def called(name: str) -> str:
    """A name that an agent or somebody's repository chose. In quotes if it is more than a name."""
    return name if re.fullmatch(r"[\w./@+~-]{1,100}", name) else said(name, 100)


def indent(text: str) -> str:
    return "\n".join(f"    {line}" for line in clean(text).strip().splitlines())


def _quoted(text: str, limit: int = 4000) -> str:
    """An agent's own words. Each line is marked, so that none of them can pass for ours."""
    text = clean(text).strip()
    if len(text) > limit:
        text = f"{text[:limit].rstrip()}\n[... {len(text) - limit} more characters]"
    return "\n".join(f"> {line}".rstrip() for line in text.splitlines())


def _trouble(e: Event, limit: int, *, hidden: bool = False) -> str:
    """What the loop recorded is "kind of step: what went wrong". The second half can hold names
    of files, or what the tests printed, so it is quoted like anything that an agent wrote."""
    kind, _, why = e["text"].partition(": ")
    why = _WITHHELD if e.get("withheld") and not hidden else _in_quotes(_ends(why, limit))
    return f"trouble on this machine while {_HOST_WORK.get(kind, 'starting a turn')}: {why}"


def _failure(e: Event, limit: int = 300, *, hidden: bool = False) -> str:
    """Why a turn failed."""
    why = e.get("reason") or "no reason was reported"
    return _WITHHELD if e.get("withheld") and not hidden else said(why, limit)


def _sentence(text: str) -> str:
    text = text.strip().rstrip(".")
    return f"{text[:1].upper()}{text[1:]}."


def bullets(items: Iterable[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


# -- where things stand, and what to do next ---------------------------------------------------

_HOST_WORK = {
    "check": "checking the tests",
    "crosscheck": "running the tests on the reference's program, twice",
    "judge": "running the tests on the coder's program",
    "review": "asking the test writer to look at the tests that fail",
    "publish": "making the branch",
}
_WHY = {  # by the kind of the first letter in the role's inbox
    "problems": "to correct its tests",
    "giveaway": "to look at values of its tests that a coder can read",
    "crosscheck": "to settle the tests that the reference fails",
    "review": "to look at the tests that a program fails",
    "not delivered": "to reword what it wrote",
    "question": "to answer a question",
    "build": "to make its program build",
    "start": "to make its program work at all",
    "files": "to remove what cannot be handed over",
    "verdict": "to work on what failed",
    "answer": "with the answer to its question",
    "message": "with your message",
}
_FIRST = {
    WRITER: "to write the tests",
    REFERENCE: "to write a program from the spec alone",
    CODER: "to write the program",
}
_TELL = '`cheeseless tell {} "..."`'


@dataclass(frozen=True, slots=True)
class _Need:
    """What the loop waits for, and what the operator should do about it."""

    kind: str
    text: str
    next: str
    more: Mapping[str, Any] = field(default_factory=dict)  # for programs, in full


class View:
    """One task at one moment: everything a reply can say about it.

    ``running`` and ``crash`` are about the worker: whether there is one, and how the last one
    died, if it did.
    """

    def __init__(
        self, task: Task, config: Config, engine: Engine, *, running: bool, crash: str
    ) -> None:
        self.task, self.config, self.engine = task, config, engine
        self.running, self.crash = running, crash
        self.lines = list(task.journal.lines())
        self.state = fold(event for line in self.lines for event in line["events"])
        self.step = next_step(self.state, config.limits)
        self.story = Story()
        self.told = list(self.story.tell(self.lines))

    def data(self, since: int, notes: Sequence[str] = ()) -> dict[str, Any]:
        """The reply's content, with what happened after journal line ``since``.

        ``state`` is "no-task", "ready", "running", "needs-operator" or "done". ``stage`` says how
        far the task is: "tests", "reference", "approval", "code" or "done". ``needs`` has a
        ``kind``: "approval", "answer", "agent", "limit", "stalled" or "machine". An approval has
        the id of these ``tests``, and all ``hints``, the texts that a failing test may tell the
        coder. A criterion is "pass", "fail", "held" (only held-back tests fail) or "unknown".
        """
        need = None if self.running or self.state.published else self._need()
        state = "needs-operator" if need else "done" if self.state.published else "ready"
        return {
            "task": self.task.name,
            "state": "running" if self.running else state,
            "stage": self._stage(),
            "doing": self._doing(),
            "needs": {"kind": need.kind, "text": need.text, **need.more} if need else None,
            "happened": [*(t.text for t in self.told if t.line > since), *notes],
            "criteria": self._criteria(),
            "branch": self.state.published,
            "next": need.next if need else self._next(),
        }

    def decided(self) -> int:
        """The journal line of the operator's last decision."""
        return next((t.line for t in reversed(self.told) if t.decision), 1)

    def _last(self, kind: str, role: str = "") -> Told | None:
        found = (t for t in reversed(self.told) if t.event["type"] == kind)
        return next((t for t in found if not role or t.event["role"] == role), None)

    def _stage(self) -> str:
        s = self.state
        if s.published:
            return "done"
        if s.locked == s.acceptance:
            return "code"
        if s.mail(OPERATOR) or s.due(WRITER) or s.checked != s.acceptance or s.problems:
            return "tests"
        agreed = s.crossed == (s.acceptance, s.tree.get(REFERENCE, ""))
        agreed = agreed and not s.disagreements and not s.untested.get(REFERENCE)
        return "reference" if s.with_reference and (s.due(REFERENCE) or not agreed) else "approval"

    def notice(self) -> str:
        """The same in one line, for a notification. It says who speaks, as a reply does."""
        step, letters = self.step, self.state.mail(OPERATOR)
        if step.kind == "done":
            return f"done, see branch {step.reason}"
        if step.kind == "lock":
            return "the tests are ready to be locked"
        if step.needs == "answer":
            return f"the test writer asks: {said(letters[0].text, 300)}"
        last = self._last("trouble") if step.needs == "machine" else self._last("turn", step.role)
        if step.needs == "machine" and last:
            return _trouble(last.event, 300)
        if step.needs == "agent" and last:
            return f"the {NAMES[step.role]} failed again and again: {_failure(last.event)}"
        return step.reason

    # -- what is going on ------------------------------------------------------------------

    @cached_property
    def turn_dir(self) -> Path:
        """Where the turn that is due runs, once it was started."""
        return self.task.turn_dir(
            sum(self.state.turns.values()) + 1, self.state.running or self.step.role
        )

    @property
    def by_hand(self) -> bool:
        """Is a turn waiting for the operator to start it? Only some engines leave that to it."""
        return (
            self.engine.patience == math.inf
            and self.state.started
            and not turns.alive(self.turn_dir)
            and turns.result(self.turn_dir) is None
        )

    def activity(self) -> tuple[str, str]:
        """What is running, and the last thing it was seen doing."""
        if self.step.kind != "turn":
            work = _HOST_WORK.get(self.step.kind, "")
            return (f"the host is {work}" if self.running and work else "", "")
        role = self.step.role
        name = turn_name(self.state, role)
        if not turns.alive(self.turn_dir):
            return (f"{name}, not started yet" if self.by_hand else "", "")
        seen = turns.activity(self.turn_dir) if role != WRITER else ""
        return f"{name}, {self.state.place.get(role, '')}", said(seen, 120) if seen else ""

    def _doing(self) -> str:
        what, seen = self.activity()
        return f"{what}, {self._elapsed()}{': ' if seen else ''}{seen}" if what else ""

    def _elapsed(self) -> str:
        begun = datetime.fromisoformat(self.lines[-1]["at"])
        return _span(max(0, (datetime.now(UTC) - begun).total_seconds()))

    def _criteria(self) -> list[dict[str, str]]:
        """Each criterion as the last verdict on the current tests has it."""
        try:
            ids = self.task.contract(self.state.acceptance).ids
        except ContractError:
            return []  # the test writer has just broken it, and hears about that
        verdict = self._last("judged")
        known = verdict.event if verdict else {}
        if known.get("acceptance") != self.state.acceptance or known.get("reason"):
            return [{"id": cid, "status": "unknown"} for cid in ids]
        status = {**dict.fromkeys(known["failed"], "fail"), **dict.fromkeys(known["held"], "held")}
        return [{"id": cid, "status": status.get(cid, "pass")} for cid in ids]

    # -- what to do next -------------------------------------------------------------------

    def _next(self) -> str:
        role = self.step.role
        if self.running and self.by_hand:
            return (
                f"this turn waits for you to start it, {self.state.place[role]}\n"
                "Do that with whatever you use to run agents, then run `cheeseless wait`."
            )
        if self.running:
            return (
                "run `cheeseless wait`. An agent's turn often takes 5 to 30 minutes, and it goes "
                "on whether you wait or not."
            )
        if self.state.published:
            return self._report()
        if self.step.kind != "turn":
            return f"run `cheeseless step`. It goes on with {_HOST_WORK[self.step.kind]}."
        name, letters = turn_name(self.state, role), self.state.mail(role)
        if self.state.running:
            return f"run `cheeseless step`. It goes on with {name}."
        why = "with the change to the contract" if self.state.seen.get(role) else _FIRST[role]
        why = _WHY.get(letters[0].kind, why) if letters else why
        why = "once more" if self.state.failures.get(role) else why
        return f"run `cheeseless step`. It starts {name}, {why}."

    def _report(self) -> str:
        s, trees = self.state, self.task.trees
        price = f" and ${s.cost:.2f}" if s.cost else ""
        text = (
            f"tell the user about the local branch {s.published}: it has the program and its "
            f"tests, which are public now. It took {sum(s.turns.values())} turns{price}. "
            f"`git diff {s.baseline[:10]} {s.published}` shows everything. Merging and pushing are "
            "up to the user"
        )
        if self.task.checkout_spec() != trees.subtree(trees.head(), FOLDER):
            text += (
                f". Before that, `git stash push -u {FOLDER}` puts away the uncommitted copy of "
                "the contract here, or git refuses to overwrite it"
            )
        return f"{text}. `cheeseless guide` tells how to begin the next feature."

    def _need(self) -> _Need | None:
        if self.crash:
            return _Need(
                "machine",
                f"cheeseless stopped in the middle of its work: {_short(self.crash, 500)}",
                "run `cheeseless step` to go on; nothing was lost. If it stops again, show this to "
                "the user.",
            )
        if self.step.kind == "lock":
            return self._approval()
        if self.step.kind != "wait":
            return None
        handler: Callable[[], _Need] = getattr(self, f"_{self.step.needs}")
        return handler()

    def _approval(self) -> _Need:
        s, tests = self.state, self.story.tests
        contract = self.task.contract(s.acceptance)
        old = ", ".join(c.id for c in contract.criteria if c.regression)
        fail = "They fail on a program that does nothing and on the project as it is now"
        tried = (
            "The reference wrote a program from the spec alone. It passes all of them, twice."
            if s.with_reference
            else "No reference is used: nobody tried them on a program that follows the spec."
        )
        checked = self._last("checked")
        known = checked.event.get("hints") if checked else None
        hints = list(known or ())
        told = "When they fail, they tell the coder nothing but the criterion."
        if known is None:
            told = (
                "An older version of cheeseless checked them, so their hints are not listed here."
            )
        if hints:
            shown = bullets(said(hint, 300) for hint in hints[:_HINTS_SHOWN])
            more = len(hints) - _HINTS_SHOWN
            shown += (
                f"\n- and {more} more: `needs.hints` in the data (`--json`) has them all"
                if more > 0
                else ""
            )
            told = (
                f"A test that fails may tell the coder one of {len(hints)} texts. The test writer "
                f"wrote them, and they must not give a test away:\n{shown}"
            ).replace("\n", "\n  ")
        crossed = self._last("crosschecked")
        loose = crossed.event.get("loose", ()) if crossed else ()
        points = [
            f"{sum(tests.values())} tests for {len(tests)} criteria: "
            f"{', '.join(f'{cid} {count}' for cid, count in tests.items())}.",
            f"{fail}, except those of {old}, which it does already." if old else f"{fail}.",
            tried,
            told,
            f"The user can read them in {self.task.acceptance / 'hidden'}. An agent leaves them "
            "closed unless the user asks it to look: what it knows could reach the coder.",
        ]
        if loose:
            points.append(
                f"The tests of {', '.join(loose)} pass even when every letter and digit that the "
                "program prints is changed. That is fine if the wording is free there, or if they "
                "are about something else, such as the exit code. If the spec says what is "
                f"printed, have the test writer look again with {_TELL.format(WRITER)}."
            )
        text = f"{self._since_approval()}\n{bullets(points)}"
        if s.approved != s.spec:
            since = "the last approval" if self._last("locked") else "the task was opened"
            text += (
                f"\n\nThe contract changed since {since}. The program is judged by this version, "
                "and approving accepts it, so show the user the difference:\n\n"
                f"```diff\n{clean(self.task.trees.diff(s.approved, s.spec)).strip()}\n```"
            )
        return _Need(
            "approval",
            text,
            "show this to the user and ask whether the tests may be locked. If yes, run "
            f"`cheeseless approve {s.version} --by NAME` with the user's name; the id stands for "
            "exactly these tests. If something has to change, run "
            f"{_TELL.format(WRITER)} or change the contract, then run `cheeseless step`.",
            {"tests": s.version, "hints": hints},
        )

    def _since_approval(self) -> str:
        """How the approval begins. A second one in a task is normal, and says what changed."""
        locked = self._last("locked")
        if locked is None:
            return "The tests are ready to be locked. After that the coder starts."
        changed = self.task.trees.changed(self.state.locked, self.state.acceptance)
        contract = [path for path in changed if path.startswith(f"{CONTRACT}/")]
        what = ["the contract"] if contract else []
        what += ["the tests"] if len(changed) > len(contract) else []
        talk = ("mail", "review", "acceptance")
        why = [t.text for t in self.told if t.line > locked.line and t.event["type"] in talk]
        return (
            f"These tests were approved before, but {' and '.join(what)} changed since then, so "
            f"they need approval again. What led to it:\n{bullets(why)}\n\nThe new version:"
        )

    def _answer(self) -> _Need:
        questions = "\n\n".join(_quoted(m.text) for m in self.state.mail(OPERATOR))
        return _Need(
            "answer",
            f"The test writer asks, in its own words:\n\n{questions}",
            "ask the user, unless the spec or what the user already said settles it. Give the "
            f"answer with {_TELL.format(WRITER)}, then run `cheeseless step`. If it is about "
            f"`run`, `build`, `env` or `tests`, also change that in {FOLDER}/{CRITERIA_FILE}: "
            "nobody but you can.",
        )

    def _agent(self) -> _Need:
        role, number = self.step.role, sum(self.state.turns.values())
        look = f" `cheeseless log --turn {number}` shows the last attempt."
        if role == WRITER:
            look = (
                f" `cheeseless log --turn {number} --hidden` shows the last attempt. It is about "
                "hidden tests, so ask the user before you look."
            )
        last = self._last("turn", role)
        why, times = self.state.last_failure.get(role, ""), self.config.limits.retries
        cause = "often an expired login, a used-up quota or a wrong model name"
        if turns.VANISHED in why:
            cause = "a restart, a lack of memory, or whatever ends programs in the engine you use"
        elif turns.OUT_OF_TIME in why:
            cause = (
                f"a turn has {self.config.limits.turn_minutes:g} minutes: raise `turn_minutes` in "
                f"{user_file()}, or make the task smaller; what the agent did so far is kept"
            )
        return _Need(
            "agent",
            f"The {NAMES[role]} failed {times} times: {_failure(last.event if last else {}, 600)}.",
            f"remove the cause ({cause}), "
            "then run `cheeseless step` to try again. To give the role to another agent, first run "
            f"`cheeseless assign {role} AGENT` with one of: {', '.join(self.config.agents)}."
            f"{look}",
        )

    def _limit(self) -> _Need:
        verdict = self._last("judged")
        return _Need(
            "limit",
            _sentence(self.step.reason) + (f" Last verdict: {verdict.text}." if verdict else ""),
            "show the user where things stand and ask whether to go on. `cheeseless step --more` "
            "allows as many turns again. If a criterion is unclear or asks too much, correct "
            f"{FOLDER} first: every role gets the difference.",
        )

    def _stalled(self) -> _Need:
        text = _sentence(self.step.reason)
        writer, reference, coder = (_TELL.format(role) for role in AGENTS)
        clearer = f"make {FOLDER}/{SPEC_FILE} say what is meant (every role gets the difference)"
        if fault := self.state.untested.get(self.step.role):
            seen = self._last("judged" if self.step.role == CODER else "crosschecked")
            text += (
                f" The details:\n\n{_quoted(seen.event['log'])}"
                if seen and seen.event["log"]
                else ""
            )
            say = f"{_TELL.format(self.step.role)}. Then run `cheeseless step`"
            what = (
                "find out whose fault it is. If something is missing in the box, such as a tool, a "
                f"file or a host for the build, add it to [sandbox] in {user_file()}, or correct "
                f"`build` and `run` in {FOLDER}/{CRITERIA_FILE}. If the program is wrong, say so "
                f"with {say}, which tries it again."
            )
            if fault == "start":
                what = (
                    f"find out whether the program is wrong or used in another way than the spec "
                    f"says. Then {clearer}, correct `run` in {FOLDER}/{CRITERIA_FILE}, add "
                    f"what the box lacks to [sandbox] in {user_file()}, or tell the one that is "
                    f"wrong: {writer} or {say}, which tries it again."
                )
            if fault == "tests":
                what = (
                    "`cheeseless log --hidden` shows how, but it names hidden tests, so ask the "
                    f"user before you look. Then help the test writer with {writer}, and run "
                    "`cheeseless step`."
                )
            if fault == "files":
                what = f"tell the {NAMES[self.step.role]} what it has to undo, with {say}."
        elif self.step.role == CODER:
            verdict = self._last("judged")
            text += f" Last verdict: {verdict.text}." if verdict else ""
            what = (
                "compare the spec with what fails, together with the user if it can be read in "
                f"two ways. Then {clearer}, or explain the rule with {coder}, or say what the "
                f"tests get wrong with {writer}. Then run `cheeseless step`."
            )
        elif self.state.problems:
            what = (
                "`cheeseless log --hidden` shows the problems. They name hidden tests, so ask the "
                f"user before you look. Then help the test writer with {writer}, or change the "
                "contract, and run `cheeseless step`."
            )
        else:
            crossed = self._last("crosschecked")
            criteria = ", ".join(crossed.event.get("criteria", ())) if crossed else ""
            text += f" They belong to: {criteria}." if criteria else ""
            what = (
                "read the spec at these criteria, together with the user if it can be read in two "
                f"ways. Then {clearer}, or tell the one that is wrong: {writer} or {reference}. "
                "Then run `cheeseless step`."
            )
        return _Need("stalled", text, what)

    def _machine(self) -> _Need:
        last = self._last("trouble")
        return _Need(
            "machine",
            _sentence(_trouble(last.event, 1000) if last else self.state.trouble),
            "remove the cause (`cheeseless doctor` checks this machine), then run `cheeseless "
            "step` to try again; nothing was lost. If it is about one agent, `cheeseless assign "
            "ROLE AGENT` gives its role to another.",
        )


def no_task(name: str, notes: Sequence[str]) -> dict[str, Any]:
    """The reply's content while there is no task. ``name`` is the task a valid contract names."""
    what = (
        f"agree with the user what to build, then write {FOLDER}/{SPEC_FILE} and {CRITERIA_FILE}. "
        "`cheeseless guide` shows how, `cheeseless contract` checks them."
    )
    if name:
        what = (
            f"run `cheeseless step`. It opens task {name} from the last commit and starts the test "
            "writer."
        )
    data = {"task": name, "state": "no-task", "stage": "", "doing": "", "needs": None}
    return {**data, "happened": [*notes], "criteria": [], "branch": "", "next": what}


def reply(data: Mapping[str, Any]) -> Reply:
    heads = {
        "no-task": "Task {task} has not started." if data["task"] else "There is no task yet.",
        "running": "Task {task} is running (stage: {stage}).",
        "ready": "Task {task} can go on (stage: {stage}).",
        "needs-operator": "Task {task} needs you (stage: {stage}).",
        "done": "Task {task} is done.",
    }
    parts = [heads[data["state"]].format(**data)]
    if data["happened"]:
        parts.append(f"What happened:\n{bullets(data['happened'])}")
    marks = {s: [c["id"] for c in data["criteria"] if c["status"] == s] for s in ("fail", "held")}
    if any(c["status"] != "unknown" for c in data["criteria"]):
        total, bad = len(data["criteria"]), len(marks["fail"]) + len(marks["held"])
        line = f"Criteria: {total - bad} of {total} pass."
        line += f" Failing: {', '.join(marks['fail'])}." if marks["fail"] else ""
        line += (
            f" Failing only held-back tests: {', '.join(marks['held'])}." if marks["held"] else ""
        )
        parts.append(line)
    if data["doing"]:
        parts.append(f"Now: {data['doing']}")
    if data["needs"]:
        parts.append(data["needs"]["text"])
    if "transcript" in data:
        parts.append(f"What it did:\n{_quoted(data['transcript'], 10**6)}")
        parts.append(f"What it said at the end:\n{_quoted(data['said'] or 'nothing', 10**6)}")
    return Reply(data, "\n\n".join([*parts, f"Next: {data['next']}"]))
