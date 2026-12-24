"""The next step follows from the journal alone: every rule, every pause, and thousands of games.

Events have the shapes that ``loop.py`` records.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import pytest

from cheeseless.state import (
    AGENTS,
    CODER,
    HOST,
    OPERATOR,
    REFERENCE,
    WRITER,
    Event,
    Limits,
    State,
    Step,
    fold,
    next_step,
)

LIMITS = Limits()

# -- events, as the loop writes them ---------------------------------------------------------


def opened(reference: bool = True) -> Event:
    return {"type": "opened", "task": "toy", "baseline": "b0", "reference": reference}


def wrote(acceptance: str, spec: str = "s1", by: str = WRITER) -> Event:
    return {"type": "acceptance", "by": by, "spec": spec, "acceptance": acceptance}


def mail(
    sender: str, to: str, kind: str = "message", text: str = "hello", about: str = ""
) -> Event:
    letter = {"type": "mail", "from": sender, "to": to, "kind": kind, "text": text}
    return {**letter, "about": about} if about else letter


def turn(role: str, *delivered: int, spec: str = "s1", tree: str = "", **more: Any) -> Event:
    event = {"type": "turn", "role": role, "agent": "claude", "ok": True, "session": f"{role}-1"}
    event |= {"cost": 0.5, "delivered": list(delivered), "spec": spec}
    return {**event, **({"tree": tree} if tree else {}), **more}


def failed_turn(role: str, reason: str = "out of time", session: str = "") -> Event:
    event = {"type": "turn", "role": role, "agent": "claude", "ok": False, "session": session}
    return {**event, "cost": 0.25, "reason": reason}


def stopped_turn(role: str) -> Event:
    return {**failed_turn(role, "the operator stopped it"), "stopped": True}


def prepared(role: str) -> Event:
    return {"type": "prepared", "role": role, "title": f"toy: {role}, turn 1"}


def started(role: str, place: str = "process 7") -> Event:
    return {"type": "started", "role": role, "place": place}


def checked(acceptance: str, *problems: str) -> Event:
    return {"type": "checked", "acceptance": acceptance, "problems": list(problems), "tests": {}}


def crossed(acceptance: str, tree: str, *failed: str, reason: str = "") -> Event:
    event = {"type": "crosschecked", "acceptance": acceptance, "tree": tree}
    return {**event, "failed": list(failed), "criteria": [], "reason": reason}


def locked(acceptance: str) -> Event:
    return {"type": "locked", "acceptance": acceptance, "by": "Olga", "seed": "5eed"}


def judged(acceptance: str, tree: str, *failed: str, reason: str = "") -> Event:
    event = {"type": "judged", "acceptance": acceptance, "tree": tree, "failed": list(failed)}
    return {**event, "passed": not failed and not reason, "held": [], "reason": reason}


def review(acceptance: str, tree: str, role: str = CODER) -> Event:
    return {"type": "review", "role": role, "acceptance": acceptance, "tree": tree}


def answered(role: str) -> Event:
    return {"type": "answered", "role": role}


RETRY: Event = {"type": "retry", "recheck": False}
RECHECK: Event = {"type": "retry", "recheck": True}
GRANTED: Event = {"type": "granted"}
PUBLISHED: Event = {"type": "published", "branch": "cheeseless/toy", "commit": "c0", "changed": ""}
TROUBLE: Event = {"type": "trouble", "text": "check: bubblewrap is not installed"}


# -- the way through a task without any obstacle ---------------------------------------------

START = (opened(), wrote("a1", by=OPERATOR))
WRITTEN = (*START, wrote("a2"), turn(WRITER))
CHECKED = (*WRITTEN, checked("a2"))
REFERENCED = (*CHECKED, turn(REFERENCE, tree="r1"))
AGREED = (*REFERENCED, crossed("a2", "r1"))
LOCKED = (*AGREED, locked("a2"))
CODED = (*LOCKED, turn(CODER, tree="c1"))
PASSED = (*CODED, judged("a2", "c1"))
DONE = (*PASSED, PUBLISHED)

# ... and where it can go wrong. Letters are numbered from 1.
PROBLEMS = (*WRITTEN, checked("a2", "no tests"), mail(HOST, WRITER, "problems"))
DISAGREED = (
    *REFERENCED,
    crossed("a2", "r1", "t"),
    mail(HOST, WRITER, "crosscheck", about=REFERENCE),
)
UNTRIED = (*REFERENCED, crossed("a2", "r1", reason="start"), mail(HOST, REFERENCE, "start"))
SURE = (*UNTRIED, turn(REFERENCE, 1, tree="r1"))
FAILED = (*CODED, judged("a2", "c1", "rows"), mail(HOST, CODER, "verdict"))
UNBUILT = (*CODED, judged("a2", "c1", reason="build"), mail(HOST, CODER, "verdict"))
STUBBORN = (*FAILED, turn(CODER, 1, tree="c1"))
REVIEWED = (*STUBBORN, review("a2", "c1"), mail(HOST, WRITER, "review", about=CODER))
STANDS = (*REVIEWED, turn(WRITER, 2), mail(HOST, CODER, "answer"), answered(CODER))
ASKED = (*LOCKED, turn(CODER, tree="c1"), mail(CODER, WRITER, "question", about=CODER))
NEEDS_YOU = (*START, turn(WRITER), mail(WRITER, OPERATOR, "question", "tabs or spaces?"))


def wait(role: str, needs: str, reason: str) -> Step:
    return Step("wait", role, needs, reason)


STALLED_TESTS = "the test writer left 1 problem(s) in the tests as they are"
STALLED_REFERENCE = "the reference still fails 1 test(s) and nobody changed anything"
STALLED_CODE = "the coder changed nothing after its last verdict"
FAILED_THRICE = "the coder failed 3 times: out of time"
BROKEN_HOST = TROUBLE["text"]

RULES: dict[str, tuple[tuple[Event, ...], Step]] = {
    # 1. the test writer has mail, or has not seen the current spec
    "a new task": (START, Step("turn", WRITER)),
    "the operator writes to the test writer": (
        (*AGREED, mail(OPERATOR, WRITER)),
        Step("turn", WRITER),
    ),
    "the operator changes the spec": (
        (*PASSED, wrote("a9", "s2", by=OPERATOR)),
        Step("turn", WRITER),
    ),
    "a coder has a question": (ASKED, Step("turn", WRITER)),
    "the reference has a question": (
        (*CHECKED, turn(REFERENCE, tree="r1"), mail(REFERENCE, WRITER, "question")),
        Step("turn", WRITER),
    ),
    # 2. these tests were not checked
    "new tests": (WRITTEN, Step("check")),
    "tests changed after a verdict": ((*PASSED, wrote("a3"), turn(WRITER)), Step("check")),
    "tests changed after publishing": ((*DONE, wrote("a3"), turn(WRITER)), Step("check")),
    "problems": (PROBLEMS, Step("turn", WRITER)),
    "problems, corrected": ((*PROBLEMS, wrote("a3"), turn(WRITER, 1)), Step("check")),
    "problems, left as they are": (
        (*PROBLEMS, turn(WRITER, 1)),
        wait(WRITER, "stalled", STALLED_TESTS),
    ),
    # 3. the reference has mail, or has not seen the current spec
    "checked tests": (CHECKED, Step("turn", REFERENCE)),
    "a new spec for a reference that is done": (
        (*AGREED, wrote("a3", "s2"), turn(WRITER, spec="s2"), checked("a3")),
        Step("turn", REFERENCE),
    ),
    "an answer for the reference": (
        (*AGREED, mail(WRITER, REFERENCE, "answer")),
        Step("turn", REFERENCE),
    ),
    "a reference that does not build": (
        (*REFERENCED, crossed("a2", "r1", "build"), mail(HOST, REFERENCE, "build")),
        Step("turn", REFERENCE),
    ),
    "no reference": ((opened(reference=False), *CHECKED[1:]), Step("lock")),
    # 4. these tests were not run on this reference
    "a reference program": (REFERENCED, Step("crosscheck")),
    "another reference program": ((*AGREED, turn(REFERENCE, tree="r2")), Step("crosscheck")),
    "other tests for the same reference": (
        (*AGREED, wrote("a3"), turn(WRITER), checked("a3")),
        Step("crosscheck"),
    ),
    "a disagreement": (DISAGREED, Step("turn", WRITER)),
    "a disagreement, left as it is": (
        (*DISAGREED, turn(WRITER, 1), answered(REFERENCE)),
        wait(WRITER, "stalled", STALLED_REFERENCE),
    ),
    # 5. these tests are not locked
    "a reference that agrees": (AGREED, Step("lock")),
    "corrected tests after a lock": (
        (*LOCKED, wrote("a3"), turn(WRITER), checked("a3"), crossed("a3", "r1")),
        Step("lock"),
    ),
    # 6. the coder has mail, or has not seen the current spec
    "locked tests": (LOCKED, Step("turn", CODER)),
    "a verdict": (FAILED, Step("turn", CODER)),
    "a program that does not build": (UNBUILT, Step("turn", CODER)),
    "an answer for the coder": (
        (*ASKED, turn(WRITER, 1), mail(WRITER, CODER, "answer"), answered(CODER)),
        Step("turn", CODER),
    ),
    "a new spec for a coder that is done": (
        (
            *(*PASSED, wrote("a3", "s2"), turn(WRITER, spec="s2"), checked("a3")),
            *(turn(REFERENCE, spec="s2", tree="r1"), crossed("a3", "r1"), locked("a3")),
        ),
        Step("turn", CODER),
    ),
    # 7. this code was not judged by these tests
    "a program": (CODED, Step("judge")),
    "another program after a verdict": ((*FAILED, turn(CODER, 1, tree="c2")), Step("judge")),
    "other tests after a verdict": (
        (*FAILED, wrote("a3"), turn(WRITER), checked("a3"), crossed("a3", "r1"), locked("a3")),
        Step("judge"),  # the verdict of the old tests is no reason for a turn any more
    ),
    # 8. it passed
    "a program that passes": (PASSED, Step("publish")),
    "a published task": (DONE, Step("done", reason="cheeseless/toy")),
    # the coder and the tests disagree
    "a coder that changes nothing": (STUBBORN, Step("review", CODER)),
    "a review": (REVIEWED, Step("turn", WRITER)),
    "the test writer stands by its tests": (STANDS, Step("turn", CODER)),
    "a settled review stays settled when the reference was reviewed since": (
        (
            *(*STANDS, turn(CODER, 3, tree="c1"), review("a2", "r9", REFERENCE)),
            *(turn(REFERENCE, tree="r1"), crossed("a2", "r1")),
        ),
        wait(CODER, "stalled", f"{STALLED_CODE}, and the test writer stands by the tests of rows"),
    ),
    "nobody gives in": (
        (*STANDS, turn(CODER, 3, tree="c1")),
        wait(CODER, "stalled", f"{STALLED_CODE}, and the test writer stands by the tests of rows"),
    ),
    "a coder that changes nothing after its next verdict": (
        (
            *(*STANDS, turn(CODER, 1, 3, tree="c2"), judged("a2", "c2", "rows")),
            *(mail(HOST, CODER, "verdict"), turn(CODER, 4, tree="c2")),
        ),
        Step("review", CODER),
    ),
    "a build that stays broken": (
        (*UNBUILT, turn(CODER, 1, tree="c1")),
        wait(CODER, "stalled", "the coder's program does not build, and the coder changed nothing"),
    ),
    "a reference that never starts": (UNTRIED, Step("turn", REFERENCE)),
    "a reference that sees no fault in that": (SURE, Step("review", REFERENCE)),
    "neither does the test writer": (
        (
            *(*SURE, review("a2", "r1", REFERENCE), mail(HOST, WRITER, "review", about=REFERENCE)),
            *(turn(WRITER, 2), mail(HOST, REFERENCE, "answer"), answered(REFERENCE)),
            turn(REFERENCE, 3, tree="r1"),
        ),
        wait(
            REFERENCE,
            "stalled",
            "the reference's program ends the same way in every test, and without any input too, "
            "and the reference changed nothing",
        ),
    ),
    "a coder that sees no fault in that either": (
        (
            *(*CODED, judged("a2", "c1", reason="start"), mail(HOST, CODER, "verdict")),
            turn(CODER, 1, tree="c1"),
        ),
        Step("review", CODER),
    ),
    # what was wrong may be this machine's fault, or put right by now: the host looks again
    "stalled over tests, and the operator says go on": (
        (*PROBLEMS, turn(WRITER, 1), RECHECK),
        Step("check"),
    ),
    "stalled over the reference, and the operator says go on": (
        (*DISAGREED, turn(WRITER, 1), answered(REFERENCE), RECHECK),
        Step("crosscheck"),
    ),
    "stalled over a reference that never starts, and go on": (
        (*SURE, RECHECK),
        Step("crosscheck"),
    ),
    "stalled over the code, and the operator says go on": (
        (*STANDS, turn(CODER, 3, tree="c1"), RECHECK),
        Step("judge"),
    ),
    "an expired login does not undo a verdict and its review": (
        (*STANDS, *[failed_turn(CODER)] * 3, RETRY, turn(CODER, 3, tree="c1")),
        wait(CODER, "stalled", f"{STALLED_CODE}, and the test writer stands by the tests of rows"),
    ),
    "what passed is not tried again": ((*PASSED, RETRY), Step("publish")),
    "tests that passed are not checked again": ((*LOCKED, RETRY), Step("turn", CODER)),
    "a word from the operator after that": (
        (*UNBUILT, turn(CODER, 1, tree="c1"), mail(OPERATOR, CODER)),
        Step("turn", CODER),
    ),
    # only a person can decide
    "a question to the operator": (NEEDS_YOU, wait(WRITER, "answer", "tabs or spaces?")),
    "an answer to somebody else": (
        (*NEEDS_YOU, mail(OPERATOR, CODER)),
        wait(WRITER, "answer", "tabs or spaces?"),
    ),
    "an answer from the operator": ((*NEEDS_YOU, mail(OPERATOR, WRITER)), Step("turn", WRITER)),
    # an agent that fails
    "one failed turn": ((*LOCKED, failed_turn(CODER)), Step("turn", CODER)),
    "three failed turns": (
        (*LOCKED, *[failed_turn(CODER)] * 3),
        wait(CODER, "agent", FAILED_THRICE),
    ),
    "three failed turns, not in a row": (
        (*LOCKED, *[failed_turn(CODER)] * 2, *FAILED[len(LOCKED) :], failed_turn(CODER)),
        Step("turn", CODER),
    ),
    "three failed turns, and the operator says go on": (
        (*LOCKED, *[failed_turn(CODER)] * 3, RETRY),
        Step("turn", CODER),
    ),
    "three failed turns, and another agent": (
        (*LOCKED, *[failed_turn(CODER)] * 3, {"type": "assigned", "role": CODER, "agent": "codex"}),
        Step("turn", CODER),
    ),
    "three turns that the operator stopped": (
        (*LOCKED, *[stopped_turn(CODER)] * 3),
        Step("turn", CODER),
    ),
    "a failure without a reason": (
        (*LOCKED, *[failed_turn(CODER, "")] * 3),
        wait(CODER, "agent", "the coder failed 3 times: no reason was reported"),
    ),
    # this machine
    "trouble": ((*CODED, TROUBLE), wait("", "machine", BROKEN_HOST)),
    "trouble, solved": ((*CODED, TROUBLE, RETRY), Step("judge")),
    "trouble comes before a question": ((*NEEDS_YOU, TROUBLE), wait("", "machine", BROKEN_HOST)),
    # a turn whose host died
    "a turn that runs": (
        (*LOCKED, prepared(CODER), started(CODER), mail(OPERATOR, WRITER)),
        Step("turn", CODER),
    ),
    "a turn that runs, whatever its tests are now": (
        (*LOCKED, prepared(CODER), started(CODER), wrote("a9", "s2", by=OPERATOR)),
        Step("turn", CODER),
    ),
    "a turn that runs, after trouble": (
        (*LOCKED, prepared(CODER), started(CODER), mail(OPERATOR, WRITER), TROUBLE, RETRY),
        Step("turn", CODER),
    ),
    "a turn that never started, after trouble": (
        (*LOCKED, prepared(CODER), mail(OPERATOR, WRITER), TROUBLE, RETRY),
        Step("turn", WRITER),
    ),
}


@pytest.mark.parametrize("name", RULES)
def test_the_next_step(name: str) -> None:
    story, expected = RULES[name]
    assert next_step(fold(story), LIMITS) == expected


@pytest.mark.parametrize("role", AGENTS)
def test_every_role_has_a_limit(role: str) -> None:
    limits = Limits(writer_turns=2, reference_turns=3, coder_turns=4)
    story: list[Event] = [*{WRITER: START, REFERENCE: CHECKED, CODER: LOCKED}[role]]
    used = sum(e["type"] == "turn" and e["role"] == role for e in story)
    story += [mail(OPERATOR, role)]  # which is never read, so there is always work
    while used < limits.turns(role):
        story += [failed_turn(role), stopped_turn(role)]  # those do not count: see ``retries``
        assert next_step(fold(story), limits) == Step("turn", role)
        story += [turn(role, tree=f"{role}-{used}")]
        used += 1
    reason = f"the {role} used all {limits.turns(role)} turns"
    assert next_step(fold(story), limits) == wait(role, "limit", reason)
    assert next_step(fold([*story, RETRY]), limits).needs == "limit"
    assert next_step(fold([*story, GRANTED]), limits) == Step("turn", role)


def test_a_limit_stops_only_a_role_that_has_work() -> None:
    limits = Limits(writer_turns=1, reference_turns=1, coder_turns=1)
    assert next_step(fold(PASSED), limits) == Step("publish")


def test_each_fact_goes_stale_by_itself_and_comes_back_by_itself() -> None:
    """Nothing is reset by hand: the same tests as before make the same facts true again."""
    other = (*PASSED, wrote("a3"), turn(WRITER))
    assert next_step(fold(other), LIMITS) == Step("check")
    assert next_step(fold((*other, wrote("a2"), turn(WRITER))), LIMITS) == Step("publish")


# -- what the state remembers ----------------------------------------------------------------


def test_a_letter_is_read_once() -> None:
    state = fold((*START, mail(OPERATOR, WRITER, text="one"), mail(OPERATOR, WRITER, text="two")))
    assert [(m.number, m.text) for m in state.mail(WRITER)] == [(1, "one"), (2, "two")]
    state.apply(prepared(WRITER))
    state.apply(mail(OPERATOR, WRITER, text="three"))  # while the turn with the first two runs
    state.apply(turn(WRITER, 1, 2))
    assert [m.text for m in state.mail(WRITER)] == ["three"]
    assert [m.text for m in state.read[WRITER]] == ["one", "two"]


def test_a_failed_turn_has_read_nothing() -> None:
    state = fold((*START, mail(OPERATOR, WRITER), failed_turn(WRITER)))
    assert len(state.mail(WRITER)) == 1 and WRITER not in state.read
    assert state.seen == {}


def test_the_same_words_twice_are_two_letters() -> None:
    state = fold((*LOCKED, mail(OPERATOR, CODER, text="go"), mail(OPERATOR, CODER, text="go")))
    state.apply(turn(CODER, 1, tree="c1"))
    assert [m.number for m in state.mail(CODER)] == [2]


def test_whatever_the_operator_says_to_a_role_answers_its_questions() -> None:
    ask = mail(WRITER, OPERATOR, "question")
    state = fold((*START, ask, ask, mail(OPERATOR, CODER)))
    assert len(state.mail(OPERATOR)) == 2
    state.apply(mail(OPERATOR, WRITER))
    assert state.mail(OPERATOR) == [] and len(state.read[OPERATOR]) == 2


@pytest.mark.parametrize(
    ("story", "role", "kind"),
    [
        (ASKED, CODER, "question"),
        (DISAGREED, REFERENCE, "crosscheck"),
        (REVIEWED, CODER, "review"),
    ],
)
def test_a_conversation_is_open_until_it_is_answered(
    story: tuple[Event, ...], role: str, kind: str
) -> None:
    """Also while the test writer asks the operator first: its answer still needs a reader."""
    letter = fold(story).mail(WRITER)[0].number
    detour = (turn(WRITER, letter), mail(WRITER, OPERATOR, "question"), mail(OPERATOR, WRITER))
    state = fold((*story, *detour))
    assert state.asking == {role: kind}
    state.apply(mail(HOST, WRITER, "not delivered", about=role))
    assert state.asking == {role: kind}
    state.apply(answered(role))
    assert state.asking == {}


def test_a_verdict_is_heard_when_its_tests_come_back() -> None:
    """An edit that is taken back, or a correction that the check does not accept.

    The verdict was thrown away unread. Without a new one the loop would say that the coder
    changed nothing after a verdict that it never saw.
    """
    story = (*FAILED, wrote("a3"), turn(WRITER), wrote("a2"), turn(WRITER))
    assert next_step(fold(story), LIMITS) == Step("judge")


def test_a_session_is_continued_unless_two_turns_in_a_row_failed() -> None:
    state = fold(CODED)
    assert state.resumable(CODER, "claude") == "coder-1"
    state.apply(failed_turn(CODER, session="coder-2"))
    assert state.resumable(CODER, "claude") == "coder-1"  # not replaced by one that never worked
    state.apply(failed_turn(CODER))
    assert state.resumable(CODER, "claude") == ""  # it may be broken: one try without it
    assert state.resumable(WRITER, "claude") == "test-writer-1"
    state.apply(RETRY)
    assert state.resumable(CODER, "claude") == "coder-1"
    state.apply({"type": "assigned", "role": CODER, "agent": "codex"})
    assert (state.agent, state.resumable(CODER, "claude")) == ({CODER: "codex"}, "")


def test_a_session_belongs_to_the_agent_that_started_it() -> None:
    """The operator may have changed who plays the role in the settings, without a word to us."""
    assert fold(CODED).resumable(CODER, "codex") == ""


def test_a_first_turn_that_fails_can_be_continued() -> None:
    state = fold((*LOCKED, failed_turn(CODER, session="coder-1")))
    assert state.resumable(CODER, "claude") == "coder-1"


def test_rounds_in_a_row_are_counted_per_criterion() -> None:
    state = fold((*CODED, judged("a2", "c1", "x", "y"), judged("a2", "c2", "y", "z")))
    assert state.streak == {"y": 2, "z": 1}
    assert (state.rounds, state.failed) == (2, ("y", "z"))
    for event in (review("a2", "c2"), locked("a3")):
        state = fold((*CODED, judged("a2", "c1", "x"), event))
        assert state.streak == {}


def test_which_spec_is_public_and_which_one_the_operator_knows() -> None:
    state = fold((*START, wrote("a2", "s2"), turn(WRITER, spec="s2")))
    assert (state.public, state.agreed, state.shown) == ("s1", "s1", "s1")
    state.apply({"type": "shown", "spec": "s2"})
    assert (state.agreed, state.shown) == ("s1", "s2")
    state.apply(checked("a2", "a giveaway"))
    assert state.public == "s1"
    state.apply(checked("a2"))
    assert (state.public, state.agreed, state.approved) == ("s2", "s1", "s1")
    state.apply(locked("a2"))
    assert state.agreed == state.approved == "s2"
    state.apply(wrote("a3", "s3", by=OPERATOR))
    assert (state.public, state.agreed, state.shown) == ("s2", "s3", "s3")
    assert state.approved == "s2"
    state.apply(checked("a3"))
    assert (state.public, state.approved) == ("s3", "s2")


def test_a_hidden_value_in_the_spec_is_named_again_when_it_comes_back() -> None:
    def told(acceptance: str, *values: str) -> dict[str, Any]:
        return {**checked(acceptance), "told": list(values)}

    named = (*START, wrote("a2", "s2"), told("a2", "Grey Seal"))
    assert fold(named).public == "s1" and fold(named).told == {"Grey Seal"}
    taken_out = fold((*named, wrote("a3", "s3"), told("a3")))
    assert (taken_out.public, taken_out.told) == ("s3", set())
    stays = fold((*named, wrote("a3", "s2"), told("a3", "Grey Seal")))  # so it is a rule
    assert (stays.public, stays.told) == ("s2", {"Grey Seal"})


def test_a_letter_that_is_returned_is_not_in_the_inbox_any_more() -> None:
    state = fold((*CODED, mail(WRITER, CODER, "answer"), mail(OPERATOR, CODER, "message")))
    first, second = state.mail(CODER)
    state.apply({"type": "returned", "role": CODER, "number": first.number})
    assert state.mail(CODER) == [second] and first not in state.read.get(CODER, [])


def test_costs_add_up_and_places_are_remembered() -> None:
    state = fold((*WRITTEN, failed_turn(REFERENCE), prepared(CODER), started(CODER, "herdr p4")))
    assert (state.cost, state.turns) == (0.75, {WRITER: 1, REFERENCE: 1})
    assert (state.place, state.running, state.started) == ({CODER: "herdr p4"}, CODER, True)


def test_an_unknown_event_is_history() -> None:
    """A journal can be read by an older version."""
    assert fold((*PASSED, {"type": "invented-later", "x": 1})) == fold(PASSED)


# -- games -----------------------------------------------------------------------------------

# How likely things are. Every game draws its own temper from here.
ODDS = {
    "fail": (0, 0.05, 0.4),
    "ask": (0, 0.1, 0.4),
    "answer": (0.3, 0.7, 1),
    "giveaway": (0, 0.3),
    "spec": (0, 0.1, 0.4),
    "tests": (0.1, 0.5, 0.9),
    "code": (0.3, 0.9),
    "problems": (0, 0.2, 0.5),
    "disagree": (0, 0.2, 0.5),
    "wrong": (0.2, 0.6, 0.9),
    "broken": (0, 0.2),
    "trouble": (0, 0, 0.05),
    "crash": (0, 0.01, 0.05),
    "operator": (0, 0.05, 0.3),
    "reject": (0, 0.3),
}


@dataclass
class Turn:
    """What is on disk about a turn: what it was given and, once the agent is done, its result."""

    role: str
    spec: str
    delivered: list[int]
    done: bool = False
    ok: bool = True
    question: bool = False
    answer: str = ""


@dataclass
class Game:
    """The host with everything around it, played with dice.

    It does what ``loop.py`` does and records the same events. What it knows about its world is
    kept apart from the state that is under test, and compared with it all the time.
    """

    dice: random.Random
    limits: Limits
    reference: bool
    journal: list[Event] = field(default_factory=list)
    state: State = field(default_factory=State)
    # the disk: versions of the contract, of the hidden tests and of each coder's program
    contract: int = 1
    earlier: int = 1
    hidden: int = 0
    code: dict[str, int] = field(default_factory=lambda: {REFERENCE: 0, CODER: 0})
    newest: int = 1
    turns: dict[tuple[int, str], Turn] = field(default_factory=dict)
    # what really happened
    live: Turn | None = None
    sound: set[str] = field(default_factory=set)
    agreeing: set[tuple[str, str]] = field(default_factory=set)
    passing: set[tuple[str, str]] = field(default_factory=set)
    reviewed: set[tuple[str, str]] = field(default_factory=set)
    approved: str = ""
    letters: dict[int, Event] = field(default_factory=dict)
    taken: Counter[int] = field(default_factory=Counter)  # letter -> successful turns with it
    overtaken: set[int] = field(default_factory=set)  # what they say may not be true any more
    doubted: str = ""  # the tests that had problems at the last check
    knows: dict[str, set[str]] = field(default_factory=lambda: {role: set() for role in AGENTS})
    waiting: set[str] = field(default_factory=set)  # asked something, and got no letter since
    discussed: set[str] = field(default_factory=set)  # the test writer owes them a reply
    used: Counter[str] = field(default_factory=Counter)  # turns of a role since the last grant
    failed: Counter[str] = field(default_factory=Counter)  # turns in a row that failed
    steps: Counter[str] = field(default_factory=Counter)  # since the operator did something
    seen: Counter[str] = field(default_factory=Counter)

    def __post_init__(self) -> None:
        self.chance = {what: self.dice.choice(odds) for what, odds in ODDS.items()}
        self.record(opened(self.reference), self.written(OPERATOR))

    def happens(self, what: str) -> bool:
        return self.dice.random() < self.chance[what]

    # -- the disk --------------------------------------------------------------------------

    def written(self, by: str) -> Event:
        return wrote(f"a{self.contract}.{self.hidden}", f"s{self.contract}", by)

    def version(self) -> int:
        """Something new, or now and then exactly what was there before."""
        if self.dice.random() < 0.2:
            return self.dice.randint(1, self.newest)
        self.newest += 1
        return self.newest

    # -- the journal, and the books beside it ------------------------------------------------

    def record(self, *events: Event) -> None:
        for event in events:
            self.journal.append(event)
            self.watch(event["type"], event)
            self.state.apply(event)
        if any(event["type"] in ("mail", "turn", "acceptance") for event in events):
            self.check_mail()

    def watch(self, kind: str, event: Event) -> None:
        """Keep the books, and stop the game when a rule is broken."""
        self.seen[kind] += 1
        role, acceptance = event.get("role", ""), event.get("acceptance", self.state.acceptance)
        if kind == "mail":
            self.letters[len(self.letters) + 1] = event
            if event["to"] == WRITER and event.get("about"):
                self.discussed.add(event["about"])
            if event["to"] == WRITER and event["kind"] == "question":
                self.waiting.add(event["from"])
            if event["kind"] == "answer":
                self.waiting.discard(event["to"])
        elif kind == "answered":
            self.discussed.discard(role)
        elif kind == "acceptance":
            old = {"verdict"}  # of other tests
            if event["by"] == OPERATOR and acceptance == self.doubted:
                old, self.doubted = {"verdict", "problems"}, ""  # these are checked once more
            self.overtaken |= {n for n, e in self.letters.items() if e["kind"] in old}
        elif kind == "prepared":
            assert self.live is None, "two turns at once"
            assert role != CODER or self.approved == acceptance, "a coder before the lock"
        elif kind == "turn":
            assert self.live is not None and self.live.role == role, "a turn nobody started"
            self.used[role] += event["ok"]
            if not event.get("stopped"):
                self.failed[role] = 0 if event["ok"] else self.failed[role] + 1
            assert self.used[role] <= self.limits.turns(role), "more turns than the limit"
            assert self.failed[role] <= self.limits.retries, "a failing agent goes on and on"
            if event["ok"]:
                self.taken.update(event["delivered"])
                self.knows[role] |= {self.live.spec, event["spec"]}
            self.live = None
        elif kind == "checked":
            self.doubted = acceptance if event["problems"] else ""
        elif kind == "crosschecked":
            assert acceptance in self.sound, "tests with problems tried on the reference"
        elif kind == "locked":
            self.check_tests(acceptance)
            self.approved = acceptance
        elif kind == "judged":
            assert self.approved == acceptance, "judged by tests that are not locked"
        elif kind == "review":
            self.reviewed.add((acceptance, event["tree"]))
        elif kind == "published":
            self.check_tests(acceptance)
            assert self.approved == acceptance, "published without a lock"
            now = (acceptance, self.state.tree[CODER])
            assert now in self.passing, "published a program that did not pass these tests"
            unread = [role for role in AGENTS if self.state.mail(role)]
            assert not unread, f"published before {unread} read their mail"
        elif kind == "granted":
            self.used.clear()
        if kind in ("granted", "retry"):
            self.failed.clear()
        elif kind == "assigned":
            self.failed[role] = 0

    def check_tests(self, acceptance: str) -> None:
        assert acceptance in self.sound, "these tests have problems"
        if self.reference:
            now = (acceptance, self.state.tree[REFERENCE])
            assert now in self.agreeing, "the reference does not agree with these tests"

    def check_mail(self) -> None:
        """Every letter is in one place, and has left the inbox for one good reason."""
        waiting = [m.number for box in self.state.inbox.values() for m in box]
        archive = [m.number for box in self.state.read.values() for m in box]
        assert sorted(waiting + archive) == list(range(1, len(self.letters) + 1))
        for role, box in self.state.inbox.items():
            assert all(self.letters[m.number]["to"] == role for m in box), "a wrong address"
            assert not any(self.taken[m.number] for m in box), "read, and still in the inbox"
        for number in archive:
            if self.letters[number]["to"] != OPERATOR and number not in self.overtaken:
                assert self.taken[number] == 1, f"letter {number} was lost or read twice"
        assert set(self.state.asking) == self.discussed, "a conversation was forgotten"

    def check_told(self, role: str) -> None:
        """Nothing is tried whose author has not seen the current spec, or waits for a reply."""
        assert self.state.spec in self.knows[role], f"the {role} was never told about this spec"
        assert role not in self.waiting, f"the {role} asked something and got no reply"

    def check_heard(self) -> None:
        """Before anybody says that the coder changed nothing, it has to know the verdict."""
        verdict = max(n for n, letter in self.letters.items() if letter["kind"] == "verdict")
        assert self.taken[verdict], "the coder never saw the verdict"

    def check_progress(self) -> None:
        turns = self.steps["turn"]
        most = sum(map(self.limits.turns, AGENTS)) * self.limits.retries
        assert turns <= most, "more turns than all limits allow"
        # Only a turn makes a check stale, so between two turns each happens at most once.
        for kind, count in self.steps.items():
            assert kind == "turn" or count <= turns + 1, f"{kind} again without any reason"

    # -- one step, as the loop does it -------------------------------------------------------

    def play(self) -> Step:
        """Go on until the operator is needed. The host may die between any two lines."""
        while True:
            self.share_contract()
            step = next_step(self.state, self.limits)
            if step.kind in ("wait", "done", "lock"):
                return step
            if self.happens("trouble"):
                self.record({"type": "trouble", "text": f"{step.kind}: the disk is full"})
                continue
            self.steps[step.kind] += 1
            self.check_progress()
            getattr(self, f"do_{step.kind}")(step.role)
            if self.happens("crash"):
                self.crash()

    def share_contract(self) -> None:
        """The operator's checkout follows the test writer, but not while an agent works."""
        if self.live is None and self.state.shown != self.state.spec and self.state.presentable:
            self.record({"type": "shown", "spec": self.state.spec})

    def crash(self) -> None:
        """Only the journal and the disk are left. The operator may do something meanwhile."""
        self.seen["crash"] += 1
        self.state = fold(self.journal)
        self.steps.clear()
        while self.happens("operator"):
            self.interfere()

    def do_turn(self, role: str) -> None:
        number = sum(self.state.turns.values()) + 1
        if self.state.running != role:
            letters = [letter.number for letter in self.state.mail(role)]
            self.record(prepared(role))
            self.live = self.turns[number, role] = Turn(role, self.state.spec, letters)
            if self.happens("crash"):
                return self.crash()
        now = self.turns[number, role]
        assert now is self.live, "the turn that runs was forgotten"
        if not self.state.started:
            if self.happens("trouble"):
                return self.record({"type": "trouble", "text": "turn: there is no such engine"})
            self.record(started(role))
        if not now.done:
            self.work(now)
            if self.happens("crash"):
                return self.crash()
        self.collect(now)
        return None

    def work(self, now: Turn) -> None:
        """The agent. What it did to the disk is there, also when its turn fails."""
        now.done, now.ok, now.question = True, not self.happens("fail"), self.happens("ask")
        if now.role != WRITER:
            self.code[now.role] = self.version() if self.happens("code") else self.code[now.role]
            return
        self.contract = self.version() if self.happens("spec") else self.contract
        self.hidden = self.version() if self.happens("tests") else self.hidden
        if self.happens("answer"):
            now.answer = "a giveaway" if self.happens("giveaway") else "the rule is ..."

    def collect(self, now: Turn) -> None:
        if not now.ok:
            self.record(failed_turn(now.role))
        elif now.role == WRITER:
            self.collect_tests(now)
        else:
            tree = f"{now.role[0]}{self.code[now.role]}"
            ask = [mail(now.role, WRITER, "question", about=now.role)] if now.question else []
            self.record(turn(now.role, *now.delivered, spec=now.spec, tree=tree), *ask)

    def collect_tests(self, now: Turn) -> None:
        written = self.written(WRITER)
        changed = written["acceptance"] != self.state.acceptance
        done = turn(WRITER, *now.delivered, spec=written["spec"])
        if now.question:
            replies = [mail(WRITER, OPERATOR, "question")]
        else:
            replies = self.replies(now, changed)
        self.record(*([written] if changed else []), done, *replies)

    def replies(self, now: Turn, changed: bool) -> list[Event]:
        """Close every conversation. Changed tests or a changed spec speak for themselves, but
        whoever asked a question gets a letter in any case."""
        if self.state.asking and now.answer == "a giveaway":
            return [mail(HOST, WRITER, "not delivered", about=next(iter(self.state.asking)))]
        events: list[Event] = []
        for reader, kind in self.state.asking.items():
            if now.answer:
                events.append(mail(WRITER, reader, "answer", now.answer))
            elif kind == "question" or (kind == "review" and not changed):
                events.append(mail(HOST, reader, "answer", "read the spec once more"))
            events.append(answered(reader))
        return events

    def do_check(self, _role: str) -> None:
        self.check_told(WRITER)
        if self.happens("problems"):
            self.sound.discard(self.state.acceptance)
            self.record(checked(self.state.acceptance, "x"), mail(HOST, WRITER, "problems"))
        else:
            self.sound.add(self.state.acceptance)
            self.record(checked(self.state.acceptance))

    def do_crosscheck(self, _role: str) -> None:
        self.check_told(REFERENCE)
        now = (self.state.acceptance, self.state.tree[REFERENCE])
        self.agreeing.discard(now)
        if not self.happens("disagree"):
            self.agreeing.add(now)
            self.record(crossed(*now))
        elif self.happens("broken"):
            why = self.dice.choice(["build", "start"])
            self.record(crossed(*now, reason=why), mail(HOST, REFERENCE, why))
        else:
            note = mail(HOST, WRITER, "crosscheck", about=REFERENCE)
            self.record(crossed(*now, "t1", "t2"), note)

    def do_judge(self, _role: str) -> None:
        self.check_told(CODER)
        now, verdict = self.state.current, mail(HOST, CODER, "verdict")
        self.passing.discard(now)
        if not self.happens("wrong"):
            self.passing.add(now)
            self.record(judged(*now))
        elif self.happens("broken"):
            self.record(judged(*now, reason=self.dice.choice(["build", "start"])), verdict)
        else:
            failed = self.dice.sample(["x", "y", "z"], self.dice.randint(1, 3))
            rounds = max(self.state.streak.get(criterion, 0) + 1 for criterion in failed)
            ask = self.ask_for_review(CODER) if rounds >= self.limits.review_after else ()
            self.record(judged(*now, *failed), verdict, *ask)

    def ask_for_review(self, role: str) -> tuple[Event, ...]:
        now = (self.state.acceptance, self.state.tree[role])
        return review(*now, role), mail(HOST, WRITER, "review", about=role)

    def do_review(self, role: str) -> None:
        if role == CODER:
            self.check_heard()
        self.record(*self.ask_for_review(role))

    def do_publish(self, _role: str) -> None:
        self.record(PUBLISHED)

    # -- the operator ------------------------------------------------------------------------

    def edit(self, version: int) -> None:
        if version != self.contract:
            self.earlier, self.contract = self.contract, version
            self.record(self.written(OPERATOR))

    def interfere(self) -> None:
        """Something that nobody asked for."""
        role = self.dice.choice([r for r in AGENTS if self.reference or r != REFERENCE])
        what = self.dice.choice(["tell", "edit", "undo", "retry", "assign", "stop"])
        if what == "tell":
            self.record(mail(OPERATOR, role))
        elif what == "stop":
            if self.live and self.state.started:
                self.record(stopped_turn(self.live.role))
        elif what == "retry":
            self.retry()
        elif what == "assign":
            self.record({"type": "assigned", "role": role, "agent": "codex"})
        elif self.live is None:  # no edit is taken in while an agent works
            self.edit(self.version() if what == "edit" else self.earlier)

    def again(self) -> bool:
        """Does the operator simply go on? The host then repeats the check that found fault."""
        return self.dice.random() < 0.5

    def retry(self, event: Event = RETRY) -> None:
        if not self.state.started:
            self.live = None  # it was only prepared, and will be prepared again
        self.record(event)

    def react(self, step: Step) -> None:
        """Do what the pause asks for, sometimes after something else."""
        if step.needs == "agent":
            assert self.failed[step.role] == self.limits.retries, "gave up on an agent too early"
        elif step.needs == "limit":
            assert self.used[step.role] == self.limits.turns(step.role), "a limit came too early"
        elif step.needs == "stalled" and step.role == CODER:
            self.check_heard()
            assert self.state.current in self.reviewed or not self.state.failed, "nobody looked"
        while self.happens("operator"):
            self.interfere()
        if next_step(self.state, self.limits) != step:
            return
        if step.needs in ("agent", "machine") or (step.needs == "stalled" and self.again()):
            self.retry(RECHECK if step.needs == "stalled" else RETRY)
        elif step.needs == "limit":
            self.record(GRANTED)
        elif step.kind == "lock" and not self.happens("reject"):
            assert self.state.shown == self.state.spec, "approved without having seen the spec"
            self.record(locked(self.state.acceptance))
        else:
            self.record(mail(OPERATOR, step.role or WRITER))
        assert next_step(self.state, self.limits) != step, "the way out leads nowhere"

    def run(self) -> str:
        for _ in range(20):
            step = self.play()
            if step.kind != "done":
                self.seen[f"{step.kind} {step.needs}".strip()] += 1
                self.react(step)
            elif self.happens("operator"):
                self.edit(self.version())  # which opens a finished task again
            else:
                return "done"
            self.steps.clear()
        return "given up"


# What the dice have to reach often, or the games prove less than they seem to.
REACHED = (
    *("done", "given up", "crash", "lock"),
    *(f"wait {needs}" for needs in ("agent", "answer", "limit", "machine", "stalled")),
    *("opened", "acceptance", "shown", "mail", "answered", "prepared", "started", "turn"),
    *("assigned", "checked", "crosschecked", "locked", "judged", "review", "published"),
    *("trouble", "retry", "granted"),
)


def test_thousands_of_games() -> None:
    seen: Counter[str] = Counter()
    for seed in range(3000):
        dice = random.Random(seed)
        limits = Limits(*(dice.randint(1, most) for most in (6, 4, 6, 3, 3)))
        game = Game(dice, limits, reference=dice.random() < 0.8)
        try:
            seen[game.run()] += 1
        except AssertionError as exc:
            tail = "\n".join(json.dumps(event) for event in game.journal[-20:])
            pytest.fail(f"game {seed}: {exc}\n{tail}")
        saved = json.loads(json.dumps(game.journal))
        assert fold(saved) == fold(saved) == game.state, f"game {seed} is another one when read"
        seen += game.seen
    assert {name: seen[name] for name in REACHED if seen[name] < 100} == {}
