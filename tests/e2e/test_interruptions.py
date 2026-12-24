"""What goes wrong in practice: crashes, time-outs, silence, disagreement, a broken machine."""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest

from cheeseless import loop as loops
from cheeseless.sandbox import SandboxError
from cheeseless.state import CODER, REFERENCE, WRITER, Step
from tests.e2e.world import CRITERIA, GOOD, IGNORES_SEP, SPEC, TESTS, World, writes


class Killed(BaseException):
    """Stands for a closed terminal, a kill or a reboot: nothing catches it."""


def note(world: World, event: dict[str, object]) -> None:
    """What the operator's tools write when the operator decides something."""
    world.task.journal.append(str(event["type"]), [event])


@pytest.mark.parametrize("role", [WRITER, REFERENCE, CODER])
def test_a_killed_host_picks_up_the_turn_that_was_running(
    world: World, monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    world.happy()
    original = loops.Loop._await

    def dies(self: loops.Loop, directory: object) -> object:
        if str(directory).endswith(role):
            raise Killed
        return original(self, directory)  # type: ignore[arg-type]

    monkeypatch.setattr(loops.Loop, "_await", dies)
    with pytest.raises(Killed):
        world.run()
    monkeypatch.setattr(loops.Loop, "_await", original)
    world.finish()
    assert len(world.prompts(role)) == 1  # the same turn, not a second one
    assert world.steps().count("start") == 3


@pytest.mark.parametrize(
    "step", ["prepare", "start", "turn", "check", "crosscheck", "lock", "judge", "publish"]
)
def test_a_host_killed_before_it_wrote_something_down_does_it_again(
    world: World, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    world.happy()
    record: Callable[..., None] = loops.Loop._record

    def dies(self: loops.Loop, name: str, events: object) -> None:
        if name == step:
            raise Killed
        record(self, name, events)

    monkeypatch.setattr(loops.Loop, "_record", dies)
    with pytest.raises(Killed):
        world.run()
    monkeypatch.setattr(loops.Loop, "_record", record)
    world.finish()
    assert [len(world.prompts(role)) for role in (WRITER, REFERENCE, CODER)] == [1, 1, 1]


def test_a_turn_that_runs_out_of_time_is_continued(world: World) -> None:
    world.limits["turn_minutes"] = 0.05
    world.happy()
    slow = writes("half.txt", "half of the work") + "import time\ntime.sleep(60)\n"
    world.scenes.joinpath(CODER, "1.py").write_text(slow)
    world.play(CODER, "assert open('half.txt').read()\n" + writes("slug.py", GOOD))
    world.finish()
    again = world.prompts(CODER)[1]
    assert "Your previous turn did not finish" in again and "carry on from there" in again


def test_what_the_operator_says_does_not_overtake_a_running_turn(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host dies while the coder works, and the operator changes the spec before the retry."""
    world.happy()
    world.play(WRITER, "pass")
    world.play(REFERENCE, "pass")
    world.play(CODER, "pass")
    original = loops.Loop._await

    def dies(self: loops.Loop, directory: object) -> object:
        if str(directory).endswith(CODER):
            raise Killed
        return original(self, directory)  # type: ignore[arg-type]

    monkeypatch.setattr(loops.Loop, "_await", dies)
    with pytest.raises(Killed):
        world.run()
    monkeypatch.setattr(loops.Loop, "_await", original)
    world.contract(SPEC + "\nTabs separate words like spaces do.\n")
    world.finish()
    roles = [e["role"] for e in world.task.journal.events() if e["type"] == "turn"]
    assert roles == [WRITER, REFERENCE, CODER, WRITER, REFERENCE, CODER]
    assert "Tabs separate" not in world.prompts(CODER)[0]
    assert "Tabs separate" in world.prompts(CODER)[1]


def test_an_agent_that_keeps_failing_pauses_the_task_and_can_be_retried(world: World) -> None:
    world.happy()
    for number in (1, 2, 3):
        world.scenes.joinpath(CODER, f"{number}.py").write_text("sys.exit('out of credits')")
    world.play(CODER, writes("slug.py", GOOD))
    step = world.run()
    assert (step.kind, step.needs, step.role) == ("wait", "agent", CODER)
    assert "out of credits" in step.reason
    note(world, {"type": "retry"})
    world.finish()
    assert world.state.rounds == 1  # a failed turn is not a failed attempt at the program


def test_a_broken_machine_is_never_a_verdict(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.happy()
    works = loops.suite.run_suite

    def breaks(*args: object, **kwargs: object) -> object:
        if world.steps()[-1] == "turn" and world.state.tree.get(CODER):
            raise SandboxError("bubblewrap cannot create a namespace")
        return works(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(loops.suite, "run_suite", breaks)
    step = world.run()
    assert (step.kind, step.needs) == ("wait", "machine")
    assert "cannot create a namespace" in step.reason
    assert world.state.rounds == 0 and len(world.prompts(CODER)) == 1
    monkeypatch.setattr(loops.suite, "run_suite", works)
    note(world, {"type": "retry"})
    world.finish()
    assert len(world.prompts(CODER)) == 1


def test_a_coder_and_a_test_writer_who_both_stand_firm_need_the_operator(world: World) -> None:
    world.happy()
    world.scenes.joinpath(CODER, "1.py").write_text(writes("slug.py", IGNORES_SEP))
    step = world.run()
    assert (step.kind, step.needs) == ("wait", "stalled")
    assert "sep" in step.reason
    assert "Check your tests against the spec" in world.prompts(WRITER)[-1]
    world.play(CODER, "pass", writes("slug.py", GOOD))
    turns = len(world.prompts(CODER))
    for number in range(turns + 1, turns + 3):
        world.scenes.joinpath(CODER, f"{number}.py").write_text(writes("slug.py", GOOD))
    letter = {"from": "operator", "to": CODER, "kind": "message", "text": "Read --sep again."}
    note(world, {"type": "mail", **letter})
    world.finish()
    assert "Read --sep again." in world.prompts(CODER)[turns]


def test_a_question_for_the_operator_stops_everything_until_it_is_answered(world: World) -> None:
    world.happy()
    world.scenes.joinpath(WRITER, "1.py").write_text("ask('Should digits be kept?')")
    world.play(WRITER, writes("acceptance/hidden/test_slug.py", TESTS))
    step = world.run()
    assert step == Step("wait", WRITER, "answer", "Should digits be kept?")
    assert world.run() == step
    world.task.notes.mkdir(exist_ok=True)
    letter = {"to": WRITER, "text": "Yes, keep digits."}
    world.task.notes.joinpath("1.json").write_text(json.dumps(letter))
    world.finish()
    assert "Yes, keep digits." in world.prompts(WRITER)[1]


def test_the_operator_changes_the_spec_halfway(world: World) -> None:
    world.happy()
    world.play(WRITER, "pass")
    world.play(REFERENCE, "pass")
    world.play(CODER, "pass")
    while world.run(one=True).role != CODER:
        pass
    world.contract(SPEC + "\nTabs separate words like spaces do.\n")
    world.finish()
    for role in (WRITER, REFERENCE):
        assert "+Tabs separate words" in world.prompts(role)[1]
    assert "Tabs separate words" in world.git("show", "cheeseless/slug:acceptance/contract/spec.md")


def test_the_test_writers_change_of_the_spec_is_never_taken_for_the_operators(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even when the host dies while it copies the new spec to the checkout."""
    clearer = SPEC + "\nDigits stay as they are.\n"
    world.happy()
    world.scenes.joinpath(WRITER, "1.py").write_text(
        writes("acceptance/hidden/test_slug.py", TESTS)
        + writes("acceptance/contract/spec.md", clearer)
    )
    record: Callable[..., None] = loops.Loop._record

    def dies(self: loops.Loop, name: str, events: object) -> None:
        if name == "show":
            raise Killed
        record(self, name, events)

    monkeypatch.setattr(loops.Loop, "_record", dies)
    with pytest.raises(Killed):
        world.run()
    monkeypatch.setattr(loops.Loop, "_record", record)
    assert world.run(auto_approve=False).needs == "approval"
    assert (world.repo / "acceptance/contract/spec.md").read_text() == clearer
    assert world.state.approved != world.state.spec  # so the approval shows the difference


def test_when_both_change_the_spec_at_once_the_operators_version_counts(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = SPEC + "\nTabs separate words like spaces do.\n"
    world.happy()
    world.scenes.joinpath(WRITER, "1.py").write_text(
        writes("acceptance/hidden/test_slug.py", TESTS)
        + writes("acceptance/contract/spec.md", SPEC + "\nDigits stay as they are.\n")
    )
    world.play(WRITER, "pass")
    original = loops.Loop._await

    def meanwhile(self: loops.Loop, directory: object) -> object:
        if str(directory).endswith("0001-test-writer"):
            world.contract(mine)
        return original(self, directory)  # type: ignore[arg-type]

    monkeypatch.setattr(loops.Loop, "_await", meanwhile)
    world.finish()
    edit = [e for e in world.task.journal.events() if e["type"] == "acceptance"][-1]
    assert edit["by"] == "operator" and "+Digits stay" in edit["replaced"]
    assert "+Tabs separate words" in world.prompts(WRITER)[1]
    assert world.git("show", "cheeseless/slug:acceptance/contract/spec.md") == mine.strip()


def test_an_approval_stops_the_loop_until_somebody_gives_it(world: World) -> None:
    world.happy()
    step = world.run(auto_approve=False)
    assert (step.kind, step.needs) == ("wait", "approval")
    assert world.prompts(CODER) == []
    world.loop().approve("Kamil")
    assert world.run(auto_approve=False).kind == "done"


def test_a_rejected_approval_sends_the_test_writer_back(world: World) -> None:
    world.happy()
    more = TESTS + (
        '\n\n@pytest.mark.criterion("join")\ndef test_tabs(candidate):\n'
        '    assert candidate.run(stdin="A\\tB\\n").stdout == "a-b\\n"\n'
    )
    world.play(WRITER, writes("acceptance/hidden/test_slug.py", more))
    assert world.run(auto_approve=False).needs == "approval"
    letter = {"from": "operator", "to": WRITER, "kind": "message", "text": "Test tabs as well."}
    note(world, {"type": "mail", **letter})
    assert world.run(auto_approve=False).needs == "approval"
    assert "Test tabs as well." in world.prompts(WRITER)[1]
    assert world.steps().count("crosscheck") == 2


def test_without_a_reference(world: World) -> None:
    world.reference = False
    world.happy()
    world.finish()
    assert world.prompts(REFERENCE) == [] and "crosscheck" not in world.steps()


def test_a_project_that_is_built_and_already_does_half_of_it(world: World) -> None:
    world.put("src/slug.src", IGNORES_SEP)
    world.git("add", "-A")
    world.git("commit", "-q", "-m", "half of it")
    build = (
        "run: [python3, out/slug.py]\n"
        "build:\n  - [mkdir, -p, out]\n  - [cp, src/slug.src, out/slug.py]\n"
    )
    criteria = CRITERIA.replace("run: [python3, slug.py]\n", build)
    keeps = "description: Words are lower-cased and joined with a dash.\n"
    criteria = criteria.replace(keeps, keeps + "    regression: true\n")
    world.contract(criteria=criteria)
    world.play(WRITER, writes("acceptance/hidden/test_slug.py", TESTS))
    world.play(REFERENCE, writes("src/slug.src", GOOD))
    world.play(CODER, "shell('rm /work/src/slug.src')", writes("src/slug.src", GOOD))
    world.finish()
    assert "does not build in a clean box" in world.prompts(CODER)[1]
    changed = world.git("diff", "--name-only", "main", "cheeseless/slug").splitlines()
    assert "src/slug.src" in changed and not any(path.startswith("out/") for path in changed)


def test_the_next_task_keeps_the_tests_of_the_last_one(world: World) -> None:
    world.happy()
    world.finish()
    world.git("add", "-A")
    world.git("stash", "-q")
    world.git("merge", "-q", "--ff-only", "cheeseless/slug")
    criteria = CRITERIA.replace("task: slug", "task: slug-tail").replace(
        "joined with a dash.\n", "joined with a dash.\n    regression: true\n"
    )
    criteria = criteria.replace(
        "replaces the dash.\n", "replaces the dash.\n    regression: true\n"
    )
    criteria += "  - id: tail\n    description: --tail N keeps only the last N words.\n"
    world.contract(SPEC + "\nWith `--tail N` only the last N words are used.\n", criteria)
    tail = """\
import pytest


@pytest.mark.criterion("tail")
def test_last_two(candidate):
    assert candidate.run(["--tail", "2"], stdin="One Two Three\\n").stdout == "two-three\\n"


@pytest.mark.criterion("tail")
def test_last_one(candidate):
    assert candidate.run(["--tail", "1"], stdin="Red Kite\\n").stdout == "kite\\n"
"""
    does_tail = GOOD.replace(
        "sys.stdin.readline().lower().split()",
        'sys.stdin.readline().lower().split()[-int(args[args.index("--tail") + 1]) '
        'if "--tail" in args else 0 :]',
    )
    assert does_tail != GOOD
    for role, scene in {
        WRITER: writes("acceptance/hidden/test_tail.py", tail),
        REFERENCE: writes("slug.py", does_tail),
        CODER: writes("slug.py", does_tail),
    }.items():
        world.scenes.joinpath(role, "1.py").write_text(scene)
        for later in world.scenes.joinpath(role).glob("[2-9].py"):
            later.unlink()
    world.finish()
    assert world.task.name == "slug-tail"
    files = world.git("ls-tree", "-r", "--name-only", "cheeseless/slug-tail").splitlines()
    assert "acceptance/hidden/test_slug.py" in files and "acceptance/hidden/test_tail.py" in files
