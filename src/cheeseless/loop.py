"""Carry out one step after another. The only module that makes things happen.

Every step reads the state, does its work and records what it found in one journal line. If
the process dies in between, nothing was recorded and the step is simply done again. An agent's
turn takes longer than one line: it is recorded when it was prepared, when an engine took it and
when it is over, so a turn that is still running is picked up instead of being started twice.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cheeseless import prompts, suite, turn
from cheeseless.config import AgentConfig, Config, ConfigError
from cheeseless.contract import CRITERIA_FILE, SPEC_FILE, Contract, ContractError
from cheeseless.drivers import clean
from cheeseless.engines import Engine, EngineError, Job
from cheeseless.project import Task, clear, summary
from cheeseless.results import (
    Report,
    TestResult,
    Verdict,
    always,
    flaky,
    hints,
    judge,
    malformed,
    too_weak,
)
from cheeseless.sandbox import WORK, Mount, SandboxError
from cheeseless.state import (
    CODER,
    HOST,
    OPERATOR,
    REFERENCE,
    WRITER,
    Event,
    Mail,
    Step,
    next_step,
)
from cheeseless.trees import ACCEPTANCE, CONTRACT, FILE_LIMIT, TREE_LIMIT, GitError

_POLL_SECONDS = 0.5
_LETTER_LIMIT = 20_000
_LOG_LIMIT = 1500  # characters of a build log that the operator gets to see: the last ones
_GIVEN = "given.json"  # in a turn's directory: what the turn was prepared from
_DOES_NOTHING = ("/bin/true",)


@dataclass(frozen=True, slots=True)
class _Ruling:
    """What the author of one version of the code is told about it, and what that is based on."""

    text: str
    found: Verdict = field(default_factory=Verdict)
    failing: tuple[TestResult, ...] = ()
    reason: str = ""  # why it could not be tested, one of state.UNTESTED
    log: str = ""  # ... and what the machine said, for the operator
    late: float = 0  # the tests did not finish in so many minutes


def _marked(contract: Contract) -> set[str]:
    """The criteria that the project is said to meet already."""
    return {criterion.id for criterion in contract.criteria if criterion.regression}


def _mail(sender: str, to: str, kind: str, text: str, about: str = "") -> Event:
    letter = {"type": "mail", "from": sender, "to": to, "kind": kind, "text": text}
    return {**letter, "about": about} if about else letter


class Loop:
    """Advances one task. ``auto_approve`` locks tests that passed every check by itself."""

    def __init__(
        self, task: Task, config: Config, engine: Engine, *, auto_approve: bool = False
    ) -> None:
        self.task = task
        self.config = config
        self.engine = engine
        self.auto_approve = auto_approve
        self.state = task.state()

    # -- driving ---------------------------------------------------------------------------

    def run(self, *, one: bool) -> Step:
        """Advance until the operator is needed. ``one``: also stop before a second agent turn."""
        clear(self._scratch)  # what a killed run left behind
        turned, doing = False, ""
        while True:
            try:
                doing = "taking in changes"
                self.absorb()
                step = self._next()
                if step.kind in ("wait", "done") or (one and turned and step.kind == "turn"):
                    return step
                turned, doing = turned or step.kind == "turn", step.kind
                getattr(self, f"_{doing}")(step)
            except (SandboxError, EngineError, ConfigError, GitError, OSError) as exc:
                self._record("trouble", [{"type": "trouble", "text": f"{doing}: {exc}"}])
                return self._next()

    def _next(self) -> Step:
        step = next_step(self.state, self.config.limits)
        if step.kind == "lock" and not self.auto_approve:
            return Step("wait", WRITER, "approval", "the tests are ready to be locked")
        return step

    def absorb(self) -> None:
        """Take in what the operator did meanwhile: messages, and edits to the contract."""
        for note in sorted(self.task.notes.glob("*.json")):
            letter = json.loads(note.read_text())
            if note.name not in self.state.notes:
                words = _mail(OPERATOR, letter["to"], "message", letter["text"])
                self._record("tell", [{**words, "note": note.name}])
            note.unlink()
        self._share_contract()

    def _share_contract(self) -> None:
        """Keep the contract the same in the task and in the operator's checkout.

        The test writer's changes appear in the checkout, the operator's are taken from there. If
        both changed it, the operator's version counts, and the operator hears what it replaced.
        An agent at work has the contract mounted, so nothing changes before its turn is over.
        """
        state, task = self.state, self.task
        if state.running:
            return
        theirs = task.checkout_spec()
        if theirs not in (state.spec, state.shown):
            try:
                if task.project.contract().task != state.task:
                    return
            except (ContractError, OSError):
                return  # half-edited, or another branch is checked out: keep the version we have
            task.take_contract()
            replaced = task.trees.diff(state.shown, state.spec) if state.shown != state.spec else ""
            event = {**task.acceptance_event(OPERATOR), "replaced": replaced[:_LETTER_LIMIT]}
            self._record("edit", [event])
        elif state.shown != state.spec and not self._unusable():
            if theirs != state.spec:
                task.give_contract(state.spec)
            self._record("show", [{"type": "shown", "spec": state.spec}])

    def _strays(self) -> list[str]:
        """What the test writer changed in the contract besides the text of its two files.

        The coders can read it, and it would be copied into the operator's checkout, where the
        next run of a test tool starts it outside of any box.
        """
        state, trees = self.state, self.task.trees
        names = trees.changed(state.agreed, state.spec)
        other = [name for name in names if name not in (SPEC_FILE, CRITERIA_FILE)]
        return sorted({*other, *trees.odd_entries(state.spec), *trees.huge(state.spec)})

    def _record(self, step: str, events: Sequence[Event]) -> None:
        self.task.journal.append(step, events)
        for event in events:
            self.state.apply(event)

    # -- agent turns -----------------------------------------------------------------------

    def _agent(self, role: str) -> AgentConfig:
        chosen = self.state.agent.get(role)
        return self.config.agents[chosen] if chosen else self.config.roles[role]

    def _turn(self, step: Step) -> None:
        role = step.role
        number = sum(self.state.turns.values()) + 1
        directory = self.task.turn_dir(number, role)
        title = f"{self.task.name}: {role}, turn {self.state.turns.get(role, 0) + 1}"
        if self.state.running != role:
            self._prepare(role, directory, title)
        facts = json.loads((directory / _GIVEN).read_text())
        job = Job(tuple(facts["command"]), title, self.task.name, role, directory)
        if not self.state.started:
            place = self.engine.launch(job, self.state.place)
            self._record("start", [{"type": "started", "role": role, "place": place}])
        result = self._await(directory)
        self.engine.finished(job, self.state.place[role], result.ok)
        self._collect(role, facts, result)

    def _prepare(self, role: str, directory: Path, title: str) -> None:
        state, agent = self.state, self._agent(role)
        session = state.resumable(role, agent.name)
        # The test writer may have to repair the contract, so its turn cannot depend on a valid one.
        contract = None if role == WRITER else self.task.contract(state.acceptance)
        limits = self.config.limits
        intro = prompts.brief(role, contract, self.config.protected, limits.call_seconds)
        letters = state.mail(role)
        seen = state.seen.get(role, "")
        prompt = prompts.compose(
            "" if session else intro,
            role,
            letters,
            first=role not in state.seen,
            earlier=[] if session else self._earlier(role),
            news=self.task.trees.diff(seen, state.spec) if seen and seen != state.spec else "",
            cut=state.last_failure.get(role, ""),
        )
        clear(directory)
        command = turn.prepare(
            directory,
            role=role,
            title=title,
            agent=agent,
            session=session,
            prompt=prompt,
            mounts=self._mounts(role),
            settings=self.config.sandbox,
            home=self.task.role_dir("home", role),
            timeout=limits.turn_minutes * 60,
        )
        facts = {
            "command": command,
            "agent": agent.name,
            "delivered": [mail.number for mail in letters],
            "spec": state.spec,
        }
        (directory / _GIVEN).write_text(json.dumps(facts))
        self._record("prepare", [{"type": "prepared", "role": role, "title": title}])

    def _earlier(self, role: str) -> list[Mail]:
        """What a new session has to know: all that was said, and only the host's last report."""
        read = self.state.read.get(role, [])
        last = max((mail.number for mail in read if mail.sender == HOST), default=0)
        return [mail for mail in read if mail.sender != HOST or mail.number == last]

    def _projection(self) -> str:
        return self.task.projection(self.state.baseline)

    def _mounts(self, role: str) -> tuple[Mount, ...]:
        """What makes a role a role: the only difference between their boxes."""
        work = self._workspace(role)
        outbox = self.task.root / "outbox" / role
        if role not in self.state.last_failure:  # or the last try may have left a letter there
            clear(outbox)
        outbox.mkdir(parents=True, exist_ok=True)
        out = Mount(outbox, prompts.OUTBOX, "rw")
        inside = f"{WORK}/{ACCEPTANCE}"
        if role == WRITER:
            tests = Mount(self.task.acceptance, inside, "rw")
            return (Mount(work, WORK), tests, out, *suite.trial(self.task.root / "try-tests"))
        contract = Mount(self.task.acceptance / CONTRACT, f"{inside}/{CONTRACT}")
        return (Mount(work, WORK, "rw"), contract, out)

    def _workspace(self, role: str) -> Path:
        """The role's project directory. It is the role's own: nothing in it is trusted."""
        work = self.task.root / "work" / role
        if not work.exists():
            fresh = work.with_name(f"{role}.new")
            clear(fresh)
            self.task.trees.workspace(self._projection(), fresh)
            fresh.rename(work)
        place = work
        for name in (ACCEPTANCE, CONTRACT):  # where the contract is mounted
            place = place / name
            if place.is_symlink() or not place.is_dir():
                clear(place)
                place.mkdir()
        return work

    def _await(self, directory: Path) -> turn.TurnResult:
        begun = time.monotonic()
        running = False
        while True:
            alive = turn.alive(directory)
            found = turn.result(directory)  # looked up after alive, so a late result is not lost
            if found is not None:
                return found
            if running and not alive:
                turn.stop(directory)  # which cleans up what it could not
                return turn.TurnResult(False, turn.VANISHED)
            running = running or alive
            if not running and time.monotonic() - begun > self.engine.patience:
                turn.stop(directory)  # so that it cannot start late, next to its successor
                return turn.TurnResult(False, "it did not start, or it was killed right away")
            time.sleep(_POLL_SECONDS)

    def _collect(self, role: str, facts: Event, result: turn.TurnResult) -> None:
        event = {
            "type": "turn",
            "role": role,
            "agent": facts["agent"],
            "ok": result.ok,
            "session": result.session,
            "seconds": round(result.seconds),
            "cost": result.cost,
            "said": result.text[-600:],
            "refused": list(result.refused),
        }
        if not result.ok:
            self._record("turn", [{**event, "reason": result.reason}])
            return
        event["delivered"] = facts["delivered"]
        question = self._letter(role, prompts.QUESTION)
        if role == WRITER:
            self._collect_tests(event, facts, question)
            return
        work = self.task.root / "work" / role
        tree = self.task.trees.snapshot(work, self._projection(), skip=ACCEPTANCE)
        events: list[Event] = [{**event, "spec": facts["spec"], "tree": tree}]
        if question:
            events.append(_mail(role, WRITER, "question", question, about=role))
        self._record("turn", events)

    def _letter(self, role: str, name: str) -> str:
        """A file the agent left for somebody; anything but a plain file counts as nothing."""
        path = self.task.root / "outbox" / role / name
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return ""
        try:
            plain = stat.S_ISREG(os.fstat(fd).st_mode)
            content = os.read(fd, _LETTER_LIMIT) if plain else b""
        finally:
            os.close(fd)
        return clean(content.decode(errors="replace")).strip()

    def _collect_tests(self, turned: Event, facts: Event, question: str) -> None:
        """What the test writer changed, and who has to hear about it."""
        before = self.state
        spec, acceptance = self.task.digests()
        events: list[Event] = []
        if acceptance != before.acceptance:
            events.append(self.task.acceptance_event(WRITER))
        events.append({**turned, "spec": spec})
        if question:
            events.append(_mail(WRITER, OPERATOR, "question", question))
        else:
            events += self._replies(spec, acceptance)
        self._record("turn", events)

    def _replies(self, spec: str, acceptance: str) -> list[Event]:
        """Close every open conversation about somebody's work, with an answer if there is one."""
        state = self.state
        answer = self._letter(WRITER, prompts.ANSWER)
        # Unasked, for example because the operator wanted it to explain something.
        stuck = state.untested.get(REFERENCE) or state.disagreements
        reader = REFERENCE if stuck else CODER
        readers = state.asking or ({reader: "answer"} if answer and reader in state.seen else {})
        if answer and readers:
            if values := self.task.gives_away(answer, acceptance, state.baseline):
                text = prompts.not_delivered(values, answer)
                return [_mail(HOST, WRITER, "not delivered", text, about=next(iter(readers)))]
        events: list[Event] = []
        for reader, kind in readers.items():
            if answer:
                events.append(_mail(WRITER, reader, "answer", answer))
            elif reply := prompts.no_answer(
                kind, spec_changed=spec != state.spec, tests_changed=acceptance != state.acceptance
            ):
                events.append(_mail(HOST, reader, "answer", reply))
            events.append({"type": "answered", "role": reader})
        return events

    # -- checks that need no agent ---------------------------------------------------------

    @property
    def _scratch(self) -> Path:
        return self.task.root / "tmp"

    @contextmanager
    def _bench(self, code: str) -> Iterator[tuple[Path, Path]]:
        """Clean copies of the current tests and of one version of the code."""
        self._scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self._scratch) as tmp:
            tests = self.task.trees.export(self.state.acceptance, Path(tmp) / "tests")
            yield tests, self.task.trees.export(code, Path(tmp) / "code")

    def _build(self, contract: Contract, code: Path) -> suite.Built:
        limit = self.config.limits.build_minutes * 60
        return suite.build(contract, code, self.config.sandbox, timeout=limit)

    def _try(
        self, contract: Contract, tests: Path, code: Path, program: Sequence[str] | None = None
    ) -> Report:
        limits = self.config.limits
        return suite.run_suite(
            contract,
            tests,
            code,
            self.config.sandbox,
            timeout=limits.suite_minutes * 60,
            call_timeout=limits.call_seconds,
            program=program,
        )

    def _check(self, _step: Step) -> None:
        state = self.state
        told: list[str] = []
        seen: dict[str, Any] = {}
        if not (found := self._unusable()):
            contract = self.task.contract(state.acceptance)
            told = self._giveaways()
            found, seen = self._try_out(contract)
        fact = {"type": "checked", "acceptance": state.acceptance, "problems": found}
        events: list[Event] = [{**fact, **seen, "told": told}]
        if found:
            events.append(_mail(HOST, WRITER, "problems", prompts.problems(found)))
        if told:
            events.append(_mail(HOST, WRITER, "giveaway", prompts.giveaway(told)))
        self._record("check", events)

    def _unusable(self) -> list[str]:
        """Why the tests cannot even be tried."""
        state, trees = self.state, self.task.trees
        if odd := trees.odd_entries(state.acceptance):
            return [f"{p} is a link or a repository: use plain files" for p in odd]
        if huge := trees.huge(state.acceptance):
            most = f"{FILE_LIMIT // 10**6} MB a file and {TREE_LIMIT // 10**6} MB in all"
            return [f"{p} is too big: keep test data under {most}" for p in huge]
        if strays := self._strays():
            rule = "only spec.md and criteria.yaml are yours there; tests go in acceptance/hidden/"
            return [f"acceptance/contract/{path} would be public: {rule}" for path in strays]
        try:
            contract = self.task.contract(state.acceptance)
        except ContractError as exc:
            return exc.problems
        same = contract.task == state.task
        return [] if same else [f"criteria.yaml: the task must stay {state.task!r}"]

    def _try_out(self, contract: Contract) -> tuple[list[str], dict[str, Any]]:
        """Run the tests where most of them have to fail. What is wrong, and what was seen."""
        state = self.state
        with self._bench(self._projection()) as (tests, code):
            built = self._build(contract, code)
            log = built.log[-_LOG_LIMIT:]
            if not built.ok and (old := _marked(contract)):
                new = old - _marked(self.task.contract_of(state.agreed))
                why = (
                    "the project as it is now does not build in a box, so nothing shows that it "
                    f"does {', '.join(sorted(new or old))} already, as `regression: true` says"
                )
                if new:  # the test writer's own idea
                    return [f"{why}. Take that mark off again. The build says: {log}"], {}
                raise SandboxError(
                    f"{why}. Take the mark off, or add what the box lacks to [sandbox], or commit "
                    f"what makes it build and begin with another task name: {log[-500:]}"
                )
            # Otherwise that fails every test, as it should. The build may need what is not written.
            start = self._try(contract, tests, code)
            found = malformed(contract, start)
            for hint, test in {hint: test for test, hint in hints(start)}.items():
                values = self.task.gives_away(hint, state.acceptance, state.baseline)
                # The hint as a whole is in a hidden file, too, if a helper of the tests adds it.
                if values and values != [hint]:
                    found.append(f"the hint of {test} is public, but gives away {values[0]!r}")
            if not found:
                nothing = self._try(contract, tests, code, _DOES_NOTHING)
                found = too_weak(contract, start, nothing)
        counts = {c: sum(t.criterion == c for t in start.tests) for c in contract.ids}
        return found, {"tests": counts, "log": log, "late": self._late(start)}

    def _giveaways(self) -> list[str]:
        """Hidden values in text that was added to the public contract.

        Often that is no leak: a fixed text that the program has to print belongs in the spec and in
        its test. Only the author can tell, so each value is pointed out once.
        """
        state, task = self.state, self.task
        new = task.public_text(state.spec)
        values = task.gives_away(
            new, state.acceptance, state.baseline, public=state.public, most=50
        )
        return [value for value in values if value not in state.told]

    def _crosscheck(self, _step: Step) -> None:
        state = self.state
        contract = self.task.contract(state.acceptance)
        tree = state.tree[REFERENCE]
        fact = {"type": "crosschecked", "acceptance": state.acceptance, "tree": tree}
        nested = self._nested(tree)
        fault = self._refused(prompts.nested(nested)) if nested else None
        if not fault:
            with self._bench(tree) as (tests, code):
                fault = self._unbuilt(contract, code)
                if not fault:
                    first, second = self._twice(contract, tests, code)
                    fault = self._dead(contract, second, code)
        if fault:
            if fault.reason == "start":  # for the test writer, if the reference sees no fault
                self._review_file(REFERENCE).write_text(
                    prompts.disagreement(second.failing(), []), "utf-8", "replace"
                )
            event: Event = {**fact, "failed": [], "reason": fault.reason, "log": fault.log}
            self._record("crosscheck", [event, _mail(HOST, REFERENCE, fault.reason, fault.text)])
            return
        late = self._late(first, second)
        shaky = [] if late else flaky(first, second)  # what did not run is no riddle
        failing = [t for t in second.failing() if t.id not in shaky]
        names = [*shaky, *(t.id for t in failing), *second.errors]
        criteria = sorted({t.criterion for t in second.tests if t.id in names and t.criterion})
        events: list[Event] = [{**fact, "failed": names, "criteria": criteria, "late": late}]
        if names:
            text = prompts.disagreement(failing, shaky, second.errors, late)
            events.append(_mail(HOST, WRITER, "crosscheck", text, about=REFERENCE))
        self._record("crosscheck", events)

    def _twice(self, contract: Contract, tests: Path, code: Path) -> tuple[Report, Report]:
        """Two runs that should be the same. One that uses up all the time says enough."""
        for _ in range(2):  # a bad moment of this machine is no flaky test
            first = self._try(contract, tests, code)
            second = first if first.timed_out else self._try(contract, tests, code)
            if second.timed_out or not flaky(first, second):
                break
        return first, second

    def _late(self, *runs: Report) -> float:
        """The minutes that the tests had, if they did not finish in them; or 0."""
        return self.config.limits.suite_minutes if any(run.timed_out for run in runs) else 0

    @staticmethod
    def _refused(text: str) -> _Ruling:
        return _Ruling(text, reason="files", log=text[:_LOG_LIMIT])

    def _unbuilt(self, contract: Contract, code: Path) -> _Ruling | None:
        built = self._build(contract, code)
        if built.ok:
            return None
        return _Ruling(prompts.build_failed(built.log), reason="build", log=built.log[-_LOG_LIMIT:])

    def _dead(self, contract: Contract, report: Report, code: Path) -> _Ruling | None:
        """A program that ended every test like a start without any input: most likely it does not
        work at all, so its author looks at it before the test writer has to.

        What the author is told comes from one more start, without anything that a test uses.
        """
        ends = always(report)
        if ends is None:
            return None
        limit = self.config.limits.call_seconds
        bare = suite.bare_start(contract, code, self.config.sandbox, timeout=limit)
        if (bare.code, bare.out, bare.err) != (ends.code, ends.out, ends.err):
            return None
        log = "\n".join([bare.out, bare.err, f"[exit code {bare.code}]"]).strip()
        text = prompts.dead(contract, bare)
        return _Ruling(text, failing=report.failing(), reason="start", log=log[-_LOG_LIMIT:])

    def _lock(self, _step: Step) -> None:
        self.approve("cheeseless (approved in advance)")

    def approve(self, by: str) -> None:
        """Lock the current tests. Only now is it decided which of them are held back."""
        seed = secrets.token_hex(16)
        event = {"type": "locked", "acceptance": self.state.acceptance, "by": by, "seed": seed}
        self._record("lock", [event])

    def _judge(self, _step: Step) -> None:
        state, code = self.state, self.state.tree[CODER]
        contract = self.task.contract(state.acceptance)
        ruling = self._rule(contract, code)
        found = ruling.found
        fact = {
            "type": "judged",
            "acceptance": state.acceptance,
            "tree": code,
            "passed": found.passed and not ruling.reason,
            "failed": list(found.failed),
            "held": list(found.held),
            "reason": ruling.reason,
            "log": ruling.log,
            "late": ruling.late,
        }
        events: list[Event] = [fact]
        if not fact["passed"]:
            events.append(_mail(HOST, CODER, "verdict", ruling.text))
        limit = self.config.limits.review_after
        rounds = {c: state.streak.get(c, 0) + 1 for c in found.failed}
        stuck = [c for c, count in rounds.items() if count >= limit]
        blamed = stuck or found.failed or contract.ids
        about = [t for t in ruling.failing if t.criterion in blamed]
        review = prompts.review(about, max(rounds.values(), default=1))
        if ruling.reason == "tests":  # nothing that the coder could do about it
            events, review = [fact], ruling.text
        self._review_file(CODER).write_text(review, "utf-8", "replace")
        if stuck or ruling.reason == "tests":
            events += self._ask_for_review(CODER, review)
        self._record("judge", events)

    def _rule(self, contract: Contract, code: str) -> _Ruling:
        if refusal := self._refusal(code):
            return self._refused(refusal)
        with self._bench(code) as (tests, project):
            if fault := self._unbuilt(contract, project):
                return fault
            report = self._settled(contract, tests, project)
            if (
                report.errors
            ):  # not on the reference's program, and not once: it depends on this one
                return _Ruling(prompts.broke_off(report.errors, "the coder's"), reason="tests")
            if fault := self._dead(contract, report, project):
                return fault
        found = judge(contract, report, self.state.seed)
        text = prompts.verdict(contract, found, timed_out=report.timed_out)
        return _Ruling(text, found, report.failing(), late=self._late(report))

    def _settled(self, contract: Contract, tests: Path, project: Path) -> Report:
        """What the tests say. A failed run is repeated, in case it was a bad moment of this
        machine: if the next two pass, it was. Otherwise the program fails, as it does when a run
        uses up all the time. Something passes only if whole runs were green."""
        runs: list[Report] = []
        while len(runs) < 3:
            last = self._try(contract, tests, project)
            runs.append(last)
            wrong = bool(last.errors or last.failing())
            if last.timed_out or (len(runs) == 1 and not wrong):
                break
            if len(runs) == 2 and wrong and (last.errors or not flaky(*runs)):
                break
        return last if len(runs) < 3 or wrong else runs[1]

    def _refusal(self, code: str) -> str:
        """Why this code cannot be judged at all, or ""."""
        trees, start = self.task.trees, self._projection()
        rules = self.config.protected
        changed = [p for p in trees.changed(start, code) if p.startswith(rules)]
        if changed:
            return prompts.off_limits(changed)
        nested = self._nested(code)
        return prompts.nested(nested) if nested else ""

    def _nested(self, code: str) -> list[str]:
        """Repositories that an agent left in the project; submodules of the project are fine."""
        nested = self.task.trees.nested
        return sorted(set(nested(code)) - set(nested(self._projection())))

    def _review_file(self, role: str) -> Path:
        """The last failure in full, in case the test writer has to look at it later."""
        return self.task.root / f"review-{role}.md"

    def _ask_for_review(self, role: str, text: str) -> list[Event]:
        """Have the test writer look at the tests that the program of ``role`` fails."""
        fact = {"type": "review", "role": role, "acceptance": self.state.acceptance}
        about = _mail(HOST, WRITER, "review", text, about=role)
        return [{**fact, "tree": self.state.tree[role]}, about]

    def _review(self, step: Step) -> None:
        """A coder changed nothing after its program failed: it may well be right."""
        text = self._review_file(step.role).read_text("utf-8")
        self._record("review", self._ask_for_review(step.role, text))

    def _publish(self, _step: Step) -> None:
        state, trees, name = self.state, self.task.trees, self.task.name
        contract = self.task.contract(state.acceptance)
        code = state.tree[CODER]
        message = (
            f"feat: {name}\n\n"
            f"Passed all {len(contract.ids)} criteria after {state.rounds} round(s).\n"
            f"Hidden tests were locked as {state.acceptance[:12]}.\n"
        )
        commits = [
            (trees.with_acceptance(self._projection(), state.acceptance), f"test: accept {name}\n"),
            (trees.with_acceptance(code, state.acceptance), message),
        ]
        branch, commit = trees.publish(f"cheeseless/{name}", state.baseline, commits)
        changed = summary(trees.changed(self._projection(), code), 10)
        event = {"type": "published", "branch": branch, "commit": commit, "changed": changed}
        self._record("publish", [event])
