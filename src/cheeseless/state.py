"""What is known about one task, and what to do next. Pure: no I/O.

The state is a fold over the journal. There are no phases and no transitions to get wrong:
every fact remembers what it was computed from, and the next step is the first fact that is
missing or out of date, the way ``make`` works. A changed test makes the reference check,
the lock and the verdict stale by itself; a crash loses at most the step that was running.

Two digests drive everything: ``spec`` (the public contract) and ``acceptance`` (the
contract plus the hidden tests). ``tree[role]`` is the code a coder last handed over.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

WRITER = "test-writer"
REFERENCE = "reference"
CODER = "coder"
OPERATOR = "operator"
HOST = "host"
AGENTS = (WRITER, REFERENCE, CODER)

Event = Mapping[str, Any]
Kind = Literal["turn", "check", "crosscheck", "lock", "judge", "review", "publish", "wait", "done"]


@dataclass(frozen=True, slots=True)
class Limits:
    """Bounds that turn every possible loop into a pause for the operator."""

    writer_turns: int = 12  # turns that failed do not count: for those there is ``retries``
    reference_turns: int = 6
    coder_turns: int = 12
    retries: int = 3  # failed turns in a row before the loop stops asking that agent
    review_after: int = 2  # failed rounds in a row on one criterion before its tests are reviewed
    turn_minutes: float = 45
    suite_minutes: float = 20
    build_minutes: float = 10
    call_seconds: float = 60

    def turns(self, role: str) -> int:
        limits = {WRITER: self.writer_turns, REFERENCE: self.reference_turns}
        return limits.get(role, self.coder_turns)


@dataclass(frozen=True, slots=True)
class Mail:
    """One message between roles. The host carries every one of them; agents never connect.

    ``about`` is the role whose work the message discusses, so that the test writer's reply
    finds its reader. ``number`` counts the task's letters: a turn records which ones it read.
    """

    sender: str
    to: str
    kind: str
    text: str
    about: str = ""
    number: int = 0


@dataclass(frozen=True, slots=True)
class Step:
    kind: Kind
    role: str = ""
    # For ``wait``: what the operator has to decide, and why the loop stopped.
    needs: str = ""
    reason: str = ""


@dataclass(slots=True)
class State:
    task: str = ""
    baseline: str = ""
    with_reference: bool = True
    spec: str = ""
    acceptance: str = ""
    public: str = ""  # the last spec that is known to give nothing hidden away
    agreed: str = ""  # the last spec the operator wrote or approved
    approved: str = ""  # the last spec that the user has seen: at the start or an approval
    shown: str = ""  # the last spec that is known to have been in the operator's checkout
    checked: str = ""  # the acceptance digest whose tests were checked ...
    problems: int = 0  # ... and how many problems that found
    hints: frozenset[str] = frozenset()  # what those tests may tell a coder: nothing else counts
    names: dict[str, str] = field(default_factory=dict)  # those tests, each with its criterion
    told: set[str] = field(default_factory=set)  # hidden values that are public, each named once
    crossed: tuple[str, str] = ("", "")  # (acceptance, reference tree) last compared ...
    disagreements: int = 0  # ... and how many tests the reference failed
    locked: str = ""
    seed: str = ""
    judged: tuple[str, str] = ("", "")  # (acceptance, coder tree) of the last verdict
    passed: bool = False
    failed: tuple[str, ...] = ()
    streak: dict[str, int] = field(default_factory=dict)  # criterion -> failed rounds in a row
    # What the test writer was asked to review: a coder -> (acceptance, its tree).
    reviewed: dict[str, tuple[str, str]] = field(default_factory=dict)
    # Coders whose program could not be tested when it was last tried, and why: see UNTESTED.
    untested: dict[str, str] = field(default_factory=dict)
    rounds: int = 0
    published: str = ""
    tree: dict[str, str] = field(default_factory=dict)
    seen: dict[str, str] = field(default_factory=dict)  # role -> spec digest it last worked from
    session: dict[str, str] = field(default_factory=dict)
    letters: int = 0
    notes: set[str] = field(default_factory=set)  # files with the operator's words, once recorded
    inbox: dict[str, list[Mail]] = field(default_factory=dict)
    read: dict[str, list[Mail]] = field(default_factory=dict)
    # Coders the test writer owes a reply, and what about: a "question", a "crosscheck", ...
    asking: dict[str, str] = field(default_factory=dict)
    failures: dict[str, int] = field(default_factory=dict)
    last_failure: dict[str, str] = field(default_factory=dict)
    running: str = ""  # the role whose turn was prepared and has not been recorded yet ...
    started: bool = False  # ... and whether an engine took it
    turns: dict[str, int] = field(default_factory=dict)
    granted: dict[str, int] = field(default_factory=dict)
    agent: dict[str, str] = field(default_factory=dict)  # role -> agent the operator chose for it
    played: dict[str, str] = field(default_factory=dict)  # role -> agent that had its last turn
    place: dict[str, str] = field(default_factory=dict)  # role -> where its engine last ran it
    trouble: str = ""  # why this machine could not carry out the last step
    cost: float = 0.0

    def mail(self, role: str) -> list[Mail]:
        return self.inbox.get(role, [])

    def due(self, role: str) -> bool:
        """A role has work when it has mail or has not seen the current spec."""
        return bool(self.mail(role)) or self.seen.get(role, "") != self.spec

    def resumable(self, role: str, agent: str) -> str:
        """The session that ``agent`` can continue in this role, or "" for a new one.

        After two failures in a row the session itself may be broken, so the next try does without
        it. If that fails as well, the session was not the reason, and it is there after a retry.
        """
        if self.failures.get(role, 0) >= 2 or self.played.get(role) != agent:
            return ""
        return self.session.get(role, "")

    @property
    def version(self) -> str:
        """A short name for the contract and the tests as they are. An approval has to give it."""
        return self.acceptance[:8]

    def heard(self, role: str) -> str:
        """All that the operator has told ``role``, whether it has read it yet or not."""
        letters = (*self.read.get(role, []), *self.mail(role))
        return "\n".join(mail.text for mail in letters if mail.sender == OPERATOR)

    @property
    def presentable(self) -> bool:
        """May the operator see what the test writer made of the contract? Not before the host has
        checked it, and not while the test writer thinks about values of its tests in there."""
        asked = any(mail.kind == "giveaway" for mail in self.mail(WRITER))
        return self.checked == self.acceptance and not self.problems and not asked

    @property
    def current(self) -> tuple[str, str]:
        return (self.acceptance, self.tree.get(CODER, ""))

    def apply(self, event: Event) -> None:
        handler = getattr(self, "_on_" + str(event["type"]).replace("-", "_"), None)
        if handler is not None:  # an unknown event is history, not a fact
            handler(event)

    # -- one handler per event type ----------------------------------------------------

    def _on_opened(self, e: Event) -> None:
        self.task, self.baseline = e["task"], e["baseline"]
        self.with_reference = bool(e.get("reference", True))

    def _on_acceptance(self, e: Event) -> None:
        self.spec, self.acceptance = e["spec"], e["acceptance"]
        self.published = ""
        if e["by"] == OPERATOR:
            self.agreed = self.shown = self.spec
            # What the operator adds later may quote the tests, and what the test writer changed is
            # no old news to the user because the operator edited it as well.
            self.public = self.spec if e.get("own") or not self.public else self.public
            if self.problems and self.checked == self.acceptance:
                # It made the test writer's change its own, and then this may not be wrong any more.
                self.checked, self.problems = "", 0
                self._retire(WRITER, [m for m in self.mail(WRITER) if m.kind == "problems"])
            self.approved = self.approved or self.spec
        # A verdict of other tests says nothing about this code any more. If the coder has not
        # read it, it has to be given again should those tests come back.
        if unread := [m for m in self.mail(CODER) if m.kind == "verdict"]:
            self._retire(CODER, unread)
            self.judged = ("", "")

    def _on_shown(self, e: Event) -> None:
        self.shown = e["spec"]

    def _on_mail(self, e: Event) -> None:
        self.letters += 1
        if e.get("note"):
            self.notes.add(e["note"])
        about = e.get("about", "")
        mail = Mail(e["from"], e["to"], e["kind"], e["text"], about, self.letters)
        self.inbox.setdefault(mail.to, []).append(mail)
        if mail.about and (mail.kind == "question" or mail.about not in self.asking):
            self.asking[mail.about] = mail.kind
        if mail.sender == OPERATOR:
            # Whatever the operator says to a role answers the questions it had asked by then.
            then = e.get("after", self.letters)
            asked = [m for m in self.mail(OPERATOR) if m.sender == mail.to and m.number <= then]
            self._retire(OPERATOR, asked)
        if e.get("forced"):  # a coder now knows something of the tests: they are looked at again
            self.checked = ""

    def _on_returned(self, e: Event) -> None:
        self.inbox[e["role"]] = [m for m in self.mail(e["role"]) if m.number != e["number"]]

    def _on_answered(self, e: Event) -> None:
        self.asking.pop(e["role"], None)

    def _retire(self, role: str, letters: list[Mail]) -> None:
        """Move mail that needs no turn any more from the inbox to the archive."""
        if letters:
            self.read.setdefault(role, []).extend(letters)
            self.inbox[role] = [m for m in self.mail(role) if m not in letters]

    def _on_prepared(self, e: Event) -> None:
        self.running, self.started = e["role"], False

    def _on_started(self, e: Event) -> None:
        self.started = True
        self.place[e["role"]] = e["place"]

    def _on_turn(self, e: Event) -> None:
        role = e["role"]
        self.running, self.started = "", False
        self.played[role] = e.get("agent", "")
        self.turns[role] = self.turns.get(role, 0) + 1
        self.cost += float(e.get("cost") or 0)
        if e.get("session") and (e["ok"] or role not in self.session):
            self.session[role] = e["session"]
        if not e["ok"]:
            self.granted[role] = self.granted.get(role, 0) + 1
            self.last_failure[role] = str(e.get("reason", ""))
            if not e.get("stopped"):  # that the operator stops a turn is not the agent's failure
                self.failures[role] = self.failures.get(role, 0) + 1
            return
        self.failures[role] = 0
        self.last_failure.pop(role, None)
        self.seen[role] = e["spec"]
        self._retire(role, [m for m in self.mail(role) if m.number in e["delivered"]])
        if e.get("tree"):
            self.tree[role] = e["tree"]

    def _on_assigned(self, e: Event) -> None:
        role = e["role"]
        self.agent[role] = e["agent"]
        self.session.pop(role, None)  # another CLI cannot resume this one's session
        self.failures.pop(role, None)

    def _on_checked(self, e: Event) -> None:
        self.checked, self.problems = e["acceptance"], len(e["problems"])
        self.hints = frozenset(e.get("hints", ()))
        self.names = dict(e.get("names", {}))
        # All that is there now. What was named before and is still there is meant to be there; what
        # was taken out and comes back is named again.
        found = set(e.get("told", ()))
        fresh, self.told = found - self.told, found
        if not e["problems"] and not fresh:
            self.public = self.spec

    def _on_crosschecked(self, e: Event) -> None:
        self.crossed = (e["acceptance"], e["tree"])
        self.disagreements = len(e["failed"])
        self.untested[REFERENCE] = e.get("reason", "")

    def _on_locked(self, e: Event) -> None:
        self.locked, self.seed = e["acceptance"], e["seed"]
        self.agreed = self.approved = self.spec
        self.streak = {}

    def _on_judged(self, e: Event) -> None:
        self.judged = (e["acceptance"], e["tree"])
        self.passed, self.failed = bool(e["passed"]), tuple(e["failed"])
        self.untested[CODER] = e.get("reason", "")
        self.rounds += 1
        self.streak = {c: self.streak.get(c, 0) + 1 for c in self.failed}

    def _on_review(self, e: Event) -> None:
        self.reviewed[e["role"]] = (e["acceptance"], e["tree"])
        self.streak = {}

    def _on_trouble(self, e: Event) -> None:
        self.trouble = e["text"]

    def _on_retry(self, e: Event) -> None:
        self.failures, self.trouble = {}, ""
        # Where a task stalled, what a check found wrong may be put right by now: look again.
        if e.get("recheck"):
            if self.problems:
                self.checked, self.problems = "", 0
            if self.disagreements or self.untested.get(REFERENCE):
                self.crossed, self.disagreements = ("", ""), 0
            if not self.passed:
                self.judged = ("", "")
            self.reviewed, self.untested = {}, {}
        if not self.started:  # what was prepared may be out of date by now
            self.running = ""

    def _on_granted(self, e: Event) -> None:
        self.failures, self.trouble = {}, ""
        self.granted = dict(self.turns)

    def _on_published(self, e: Event) -> None:
        self.published = e["branch"]


def fold(events: Iterable[Event]) -> State:
    state = State()
    for event in events:
        state.apply(event)
    return state


UNTESTED = {
    "files": "cannot be handed over as it is",
    "build": "does not build",
    "tests": "makes the tests break off",
    "start": "ends the same way in every test, and without any input too",
}


def _turn(s: State, role: str, limits: Limits) -> Step:
    if s.failures.get(role, 0) >= limits.retries:
        why = s.last_failure.get(role) or "no reason was reported"
        return Step("wait", role, "agent", f"the {role} failed {limits.retries} times: {why}")
    used = s.turns.get(role, 0) - s.granted.get(role, 0)
    if used >= limits.turns(role):
        return Step("wait", role, "limit", f"the {role} used all {limits.turns(role)} turns")
    return Step("turn", role)


def next_step(s: State, limits: Limits) -> Step:
    """The first thing that is missing or out of date."""
    if s.published:
        return Step("done", reason=s.published)
    if s.trouble:
        return Step("wait", needs="machine", reason=s.trouble)
    if s.running:  # its host died: nothing else may touch the task before this turn is over
        return Step("turn", s.running)
    if question := s.mail(OPERATOR):
        return Step("wait", question[0].sender, "answer", question[0].text)
    if s.due(WRITER):
        return _turn(s, WRITER, limits)
    if s.checked != s.acceptance:
        return Step("check")
    if s.problems:
        why = f"the test writer left {s.problems} problem(s) in the tests as they are"
        return Step("wait", WRITER, "stalled", why)
    if s.with_reference:
        if s.due(REFERENCE):
            return _turn(s, REFERENCE, limits)
        if s.crossed != (s.acceptance, s.tree.get(REFERENCE, "")):
            return Step("crosscheck")
        if s.untested.get(REFERENCE) == "start" and s.reviewed.get(REFERENCE) != s.crossed:
            return Step("review", REFERENCE)  # it sees no fault: the tests or the spec may have one
        if fault := s.untested.get(REFERENCE):
            why = f"the reference's program {UNTESTED[fault]}, and the reference changed nothing"
            return Step("wait", REFERENCE, "stalled", why)
        if s.disagreements:
            why = f"the reference still fails {s.disagreements} test(s) and nobody changed anything"
            return Step("wait", WRITER, "stalled", why)
    if s.locked != s.acceptance:
        return Step("lock")
    if s.due(CODER):
        return _turn(s, CODER, limits)
    if s.judged != s.current:
        return Step("judge")
    if s.passed:
        return Step("publish")
    # The coder answered a failed verdict without changing anything: it may well be right.
    doubtful = s.failed or s.untested.get(CODER) == "start"
    if doubtful and s.reviewed.get(CODER) != s.current:
        return Step("review", CODER)
    why = "the coder changed nothing after its last verdict"
    if fault := s.untested.get(CODER):
        why = f"the coder's program {UNTESTED[fault]}, and the coder changed nothing"
    if s.failed:
        why += f", and the test writer stands by the tests of {', '.join(s.failed)}"
    return Step("wait", CODER, "stalled", why)
