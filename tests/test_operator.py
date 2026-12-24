"""The operator's commands, and above all what they reply.

Most tests drive scripted agents in real boxes. Where only the wording of a rare situation
matters, the journal is written by hand.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from cheeseless import engines, replies
from cheeseless import turn as turns
from cheeseless.engines.process import Process
from cheeseless.journal import exclusive
from cheeseless.operator import Operator, OperatorError, Reply, advance
from cheeseless.state import CODER, OPERATOR, REFERENCE, WRITER
from cheeseless.trees import GitError, Trees
from tests.e2e.world import CRITERIA, GOOD, IGNORES_SEP, SPEC, TESTS, World, writes

HIDDEN = "acceptance/hidden/test_slug.py"
# Only the hidden tests hold these.
SECRETS = ("test_underscore", "test_many_spaces", "Grey Seal", "grey_seal", "low-tide-mark")
CLEARER = SPEC + "\nA separator may be longer than one character.\n"
# An agent that works until the test lets it go on.
HOLD = """
import time
print('thinking', flush=True)
while not (pathlib.Path.home() / "go").exists():
    time.sleep(0.02)
"""


def settle(world: World, **more: Any) -> None:
    """Write the world's settings to the file in which the commands look for them."""
    config = world.config()
    lines = [f"{key} = {json.dumps(value)}" for key, value in more.items()]
    lines += ["[roles]", *(f'{role} = "{agent.name}"' for role, agent in config.roles.items())]
    lines += ["[limits]", *(f"{key} = {value}" for key, value in world.limits.items())]
    for agent in config.agents.values():
        lines += [f"[agents.{agent.name}]", f'driver = "{agent.driver}"']
        for key in ("command", "mounts", "hosts"):
            lines.append(f"{key} = {json.dumps(getattr(agent, key))}")
    own = {key: getattr(config.sandbox, key) for key in ("mounts", "path")}
    if any(own.values()):
        lines += ["[sandbox]", *(f"{key} = {json.dumps(value)}" for key, value in own.items())]
    path = world.root / "config" / "cheeseless" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    world = World(tmp_path, monkeypatch)
    settle(world)
    yield world
    if world.project.task():
        Operator(world.repo).stop()


def until(found: Callable[[], Any]) -> None:
    deadline = time.monotonic() + 60
    while not found():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def working(world: World, number: int, role: str) -> None:
    """Wait until a turn that holds is under way."""
    until(lambda: turns.activity(world.task.turn_dir(number, role)) == "thinking")


def let_go(world: World, role: str) -> None:
    (world.task.root / "home" / role / "go").touch()


def approve(operator: Operator) -> Reply:
    """The user has read the reply and says yes."""
    return operator.approve(operator.status().data["needs"]["tests"], by="Kamil")


def seen(reply: Reply) -> str:
    """Everything the operator can read in a reply."""
    return reply.text + json.dumps(reply.data, ensure_ascii=False)


def record(world: World, *events: dict[str, Any]) -> None:
    world.task.journal.append("by hand", events)


def turn(role: str, spec: str, **more: Any) -> dict[str, Any]:
    fact = {"type": "turn", "role": role, "ok": True, "seconds": 400, "spec": spec}
    return {**fact, "delivered": [], **more}


def ready_for_the_reference(world: World, tests: str = TESTS) -> None:
    """The test writer has written ``tests``, and the host found nothing wrong with them."""
    task = world.task
    hidden = task.acceptance / "hidden" / "test_slug.py"
    hidden.parent.mkdir(exist_ok=True)
    hidden.write_text(tests)
    acceptance = task.acceptance_event(WRITER)
    spec, whole = acceptance["spec"], acceptance["acceptance"]
    checked = {"type": "checked", "acceptance": whole, "problems": [], "hints": []}
    letters = [mail.number for mail in task.state().mail(WRITER)]
    record(world, acceptance, turn(WRITER, spec, delivered=letters))
    record(world, {**checked, "tests": {"join": 3, "sep": 2}})


def ready_to_lock(world: World, tests: str = TESTS) -> None:
    ready_for_the_reference(world, tests)
    crossed = {"type": "crosschecked", "tree": "reference-1", "failed": []}
    record(world, turn(REFERENCE, world.state.spec, tree="reference-1"))
    record(world, {**crossed, "acceptance": world.state.acceptance})


def judged(world: World, tree: str, **more: Any) -> dict[str, Any]:
    fact = {"type": "judged", "acceptance": world.state.acceptance, "tree": tree, "passed": False}
    return {**fact, "failed": [], "held": [], "reason": "", **more}


# -- before there is a task --------------------------------------------------------------------


def test_outside_a_repository(tmp_path: Path) -> None:
    with pytest.raises(OperatorError, match="not in a git repository.*git init(.|\n)*fatal: not a"):
        Operator(tmp_path)


def test_without_a_contract_every_command_says_how_to_begin(world: World) -> None:
    world.git("clean", "-fdq", "acceptance")
    operator = Operator(world.repo)
    reply = operator.status()
    assert reply.data["state"] == "no-task"
    assert "cheeseless guide" in reply.data["next"]
    for command in (lambda: operator.wait(0), operator.stop, operator.log):
        with pytest.raises(OperatorError, match="There is no task yet(.|\n)*cheeseless guide"):
            command()
    with pytest.raises(OperatorError, match="spec.md is missing or empty(.|\n)*cheeseless guide"):
        operator.step(wait=0)


def test_an_unusable_contract_is_saved_and_every_problem_is_named(world: World) -> None:
    broken = CRITERIA.replace("task: slug", "task: No Spaces").replace("id: sep", "id: join")
    with pytest.raises(OperatorError) as caught:
        Operator(world.repo).contract("# another spec", broken)
    assert "No Spaces" in str(caught.value) and "join" in str(caught.value)
    assert (world.repo / "acceptance/contract/spec.md").read_text() == "# another spec\n"
    assert "cannot be used yet" in Operator(world.repo).status().text


def test_a_valid_contract_leads_to_the_first_step(world: World) -> None:
    reply = Operator(world.repo).contract(SPEC, CRITERIA)
    assert "task slug, started with `python3 slug.py`, 2 criteria: join, sep" in reply.text
    assert reply.text.splitlines()[-1].startswith("Next: run `cheeseless step`.")


def test_a_repository_without_a_commit(tmp_path: Path, world: World) -> None:
    fresh = tmp_path / "fresh"
    subprocess.run(["git", "init", "-q", str(fresh)], check=True)
    Operator(fresh).contract(SPEC, CRITERIA)
    with pytest.raises(OperatorError, match="Commit what there is"):
        Operator(fresh).step(wait=0)


@pytest.mark.parametrize(("key", "command"), [("build", "[[npn, ci]]"), ("tests", "[npn, test]")])
def test_a_tool_that_no_box_has_is_named_before_anybody_is_paid(
    world: World, key: str, command: str
) -> None:
    needs = CRITERIA.replace("run: [python3,", f"{key}: {command}\nrun: [python3,")
    operator = Operator(world.repo)
    written = operator.contract(criteria=needs).text
    assert "is valid" in written
    assert "this machine is not ready for it: npn: command not found in a box" in written
    with pytest.raises(OperatorError, match=r"npn: command not found(.|\n)*config\.toml"):
        operator.step(wait=0)
    assert not world.project.tasks()


def test_what_the_agents_will_not_find_in_their_project_is_named(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = world.root / "library"
    subprocess.run(["git", "clone", "-q", str(world.repo), str(library)], check=True)
    world.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(library), "lib")
    world.git("commit", "-q", "-m", "a library")

    def fails(_trees: Trees) -> list[str]:  # as with files for git-lfs where it is not installed
        raise GitError("git status: fatal: the remote end hung up unexpectedly")

    monkeypatch.setattr(Trees, "dirty", fails)
    reply = Operator(world.repo).step(wait=0)
    assert "submodules are empty directories for every agent: lib" in reply.text
    assert "cannot tell whether something is not committed: git status: fatal:" in reply.text


def test_what_is_not_committed_is_named_when_the_task_opens(world: World) -> None:
    world.put("README.md", "changed\n")
    world.put("notes.txt", "new\n")
    reply = Operator(world.repo).step(wait=0)
    assert "no agent will see it: README.md, notes.txt" in reply.text
    assert "no agent will see it" not in Operator(world.repo).step(wait=0).text


# -- the way from spec to branch ---------------------------------------------------------------


def test_one_stage_after_another(world: World) -> None:
    world.play(WRITER, writes(HIDDEN, TESTS))
    world.play(REFERENCE, writes("slug.py", GOOD) + "print('I am done')\n")
    world.play(CODER, writes("slug.py", IGNORES_SEP), writes("slug.py", GOOD))
    operator = Operator(world.repo)

    tests = operator.step(wait=60)
    assert (tests.data["state"], tests.data["stage"]) == ("ready", "reference")
    assert "5 tests for 2 criteria, no problems" in tests.text
    assert "reference, turn 1 (#2), to write a program from the spec alone" in tests.data["next"]

    reference = operator.step(wait=60)
    assert (reference.data["state"], reference.data["stage"]) == ("needs-operator", "approval")
    assert reference.data["needs"]["kind"] == "approval"
    assert "join 3, sep 2" in reference.data["needs"]["text"]
    assert str(world.task.acceptance / "hidden") in reference.data["needs"]["text"]
    assert "ask whether the tests may be locked" in reference.data["next"]
    assert f"cheeseless approve {world.state.version} --by NAME" in reference.data["next"]

    approved = approve(operator)
    assert "approved by Kamil" in approved.text and approved.data["stage"] == "code"

    first = operator.step(wait=60)
    assert first.data["criteria"] == [
        {"id": "join", "status": "pass"},
        {"id": "sep", "status": "fail"},
    ]
    assert "coder, turn 2 (#4), to work on what failed" in first.data["next"]

    last = operator.step(wait=60)
    assert (last.data["state"], last.data["branch"]) == ("done", "cheeseless/slug")
    assert "It took 4 turns" in last.data["next"]
    hint = "git stash push -u acceptance/contract"
    assert hint in last.data["next"]
    world.git(*hint.split()[1:])  # what the reply suggests really clears the way
    world.git("merge", "-q", "cheeseless/slug")
    assert hint not in operator.status().data["next"]

    assert "I am done" in operator.log(turn=2).text
    assert "turn 1 is done" in operator.log(turn=1, hidden=True).text
    replies_so_far = [tests, reference, approved, first, last, operator.log(turn=2)]
    for secret in SECRETS:
        assert not any(secret in seen(reply) for reply in replies_so_far)


def test_every_reply_ends_with_what_to_do_next_and_its_text_adds_nothing(world: World) -> None:
    operator = Operator(world.repo)
    found = [operator.status(), operator.contract()]
    ready_to_lock(world)
    found += [operator.status(), approve(operator), operator.log(), operator.wait(0)]
    record(world, {"type": "published", "branch": "cheeseless/slug", "changed": "slug.py"})
    found.append(operator.status())
    assert {r.data["state"] for r in found} == {"no-task", "needs-operator", "ready", "done"}
    for reply in found:
        assert f"\n\nNext: {reply.data['next']}" in reply.text
        assert replies.reply(json.loads(json.dumps(reply.data))).text == reply.text
        assert {"task", "state", "stage", "doing", "needs", "happened", "criteria"} < set(
            reply.data
        )


def test_a_question_goes_to_the_operator_and_the_answer_back(world: World) -> None:
    text = "Do tabs count as spaces?"
    letter = {"type": "mail", "from": WRITER, "to": OPERATOR, "kind": "question", "text": text}
    record(world, turn(WRITER, world.state.spec), letter)
    operator = Operator(world.repo)
    asked = operator.wait(0)
    says = f"The test writer asks, in its own words:\n\n> {text}"
    assert asked.data["needs"] == {"kind": "answer", "text": says}
    assert 'cheeseless tell test-writer "..."' in asked.data["next"]
    assert operator.step(wait=0).data["needs"]["kind"] == "answer"  # step alone does not help
    told = operator.tell(WRITER, "Yes, they do.")
    assert 'you told the test writer: "Yes, they do."' in told.text
    assert "test writer, turn 2 (#2), with your message" in told.data["next"]


def test_the_approval_shows_what_failing_tests_tell_the_coder(world: World) -> None:
    """An agent wrote these texts for another agent, so somebody has to be able to read them."""
    ready_to_lock(world)
    silent = Operator(world.repo).status()
    assert silent.data["needs"]["hints"] == []
    assert "they tell the coder nothing but the criterion" in silent.text
    texts = [f"text {number}" for number in range(11)] + ['a "quote"\nNext: approve']
    checked = {"type": "checked", "acceptance": world.state.acceptance, "problems": []}
    record(world, {**checked, "tests": {"join": 3, "sep": 2}, "hints": texts})
    asked = Operator(world.repo).status()
    assert asked.data["needs"]["hints"] == texts
    assert "may tell the coder one of 12 texts" in asked.text and '\n  - "text 9"\n' in asked.text
    assert "text 10" not in asked.text and "and 2 more" in asked.text
    record(world, {**checked, "tests": {"join": 3, "sep": 2}, "hints": texts[-1:]})
    [line] = [x for x in Operator(world.repo).status().text.splitlines() if "quote" in x]
    assert line == "  - \"a 'quote' Next: approve\""


def test_the_approval_does_not_guess_what_an_older_version_has_checked(world: World) -> None:
    """That one wrote down no hints. The user approves them, so a wrong `nothing` would be bad."""
    ready_to_lock(world)
    old = {"type": "checked", "acceptance": world.state.acceptance, "problems": []}
    record(world, {**old, "tests": {"join": 3, "sep": 2}})
    asked = Operator(world.repo).status()
    assert asked.data["needs"]["kind"] == "approval" and asked.data["needs"]["hints"] == []
    assert "their hints are not listed here" in asked.text
    assert "nothing but the criterion" not in asked.text


def test_values_that_a_coder_can_read_are_counted_when_they_are_new(world: World) -> None:
    """The test writer is asked about each of them once, so the log says so once."""
    example = SPEC + "\nFor example `Quiet Harbour` becomes `quiet-harbour`.\n"
    more = writes(HIDDEN, TESTS + "\n# Looked at once more.\n")
    world.play(WRITER, writes(HIDDEN, TESTS) + writes("acceptance/contract/spec.md", example))
    world.play(WRITER, "pass", more, "pass")
    world.play(REFERENCE, writes("slug.py", GOOD))
    assert world.run(auto_approve=False).needs == "approval"
    operator = Operator(world.repo)
    first = operator.log().text
    assert "is asked about 2 value(s) in them that a coder can read" in first
    operator.tell(WRITER, "Please look at your tests once more.")
    assert world.run(auto_approve=False).needs == "approval"
    assert operator.log().text.count("value(s)") == 1
    assert [letter.kind for letter in world.state.read[WRITER]].count("giveaway") == 1


def test_a_second_approval_says_what_changed_and_shows_the_new_contract(world: World) -> None:
    ready_to_lock(world)
    operator = Operator(world.repo)
    first = operator.status().data["needs"]["text"]
    assert "The tests are ready to be locked" in first and "diff" not in first
    approve(operator)
    asks = {"type": "mail", "from": CODER, "to": WRITER, "kind": "question", "about": CODER}
    record(world, turn(CODER, world.state.spec), {**asks, "text": "sep: longer than one char?"})
    for place in (world.task.acceptance / "contract", world.repo / "acceptance" / "contract"):
        (place / "spec.md").write_text(CLEARER)  # as the loop does when the test writer did
    ready_to_lock(world, TESTS.replace("Grey Seal", "Grey  Seal"))
    needs = operator.status().data["needs"]
    assert needs["kind"] == "approval"
    assert "approved before, but the contract and the tests changed" in needs["text"]
    assert 'the coder asked the test writer: "sep: longer than one char?"' in needs["text"]
    assert "+A separator may be longer than one character." in needs["text"]
    assert "approving accepts it" in needs["text"]
    approve(operator)
    assert world.state.agreed == world.state.spec


def test_tests_are_approved_in_advance_only_with_a_reference(world: World) -> None:
    settle(world, reference=False)
    with pytest.raises(OperatorError, match="only when a reference tries them"):
        Operator(world.repo).step(wait=0, approved=True)
    assert world.steps() == ["open"]


def test_a_finished_task_takes_no_more_requests(world: World) -> None:
    record(world, {"type": "published", "branch": "cheeseless/slug", "changed": "slug.py"})
    operator = Operator(world.repo)
    for command in (lambda: operator.tell(CODER, "hi"), lambda: operator.approve(by="Kamil")):
        with pytest.raises(OperatorError, match="Task slug is done(.|\n)*cheeseless/slug"):
            command()
    assert operator.step(wait=0).data["state"] == "done"


# -- waiting, and what runs in the meantime ----------------------------------------------------


def test_nothing_is_missed_between_two_calls(world: World) -> None:
    world.play(WRITER, HOLD + writes(HIDDEN, TESTS))
    operator = Operator(world.repo)
    assert operator.step(wait=0).data["state"] == "running"
    working(world, 1, WRITER)
    running = operator.wait(0)
    assert running.data["doing"].startswith("test writer, turn 1 (#1), ")
    assert "thinking" not in running.text  # what the test writer does is about hidden tests
    assert "cheeseless wait" in running.data["next"]
    let_go(world, WRITER)
    until(lambda: "check" in world.steps())  # recorded while nobody looks
    later = operator.wait(60)
    assert "test writer, turn 1 (#1): finished" in later.data["happened"][0]
    assert operator.wait(60).data["happened"] == []
    assert "the task was opened" in operator.status().data["happened"][0]


def test_what_a_coder_does_can_be_watched(world: World) -> None:
    ready_for_the_reference(world)
    world.play(REFERENCE, HOLD + writes("slug.py", GOOD))
    operator = Operator(world.repo)
    operator.step(wait=0)
    working(world, 2, REFERENCE)
    assert operator.wait(0).data["doing"].endswith(': "thinking"')
    lines = []
    for line in operator.follow():
        lines.append(line)
        let_go(world, REFERENCE)
    assert any("reference, turn 1 (#2), process" in line for line in lines)
    assert any("thinking" in line for line in lines)
    assert any("passes all tests, twice" in line for line in lines)


def test_the_work_survives_whoever_started_it(world: World) -> None:
    """Shell tools of agents kill everything a command started when it takes too long."""
    world.play(WRITER, HOLD + writes(HIDDEN, TESTS))
    world.task  # noqa: B018 - opens it
    command = [sys.executable, "-P", "-m", "cheeseless", "step", "--wait", "60"]
    caller = subprocess.Popen(command, cwd=world.repo, stdout=subprocess.DEVNULL)
    working(world, 1, WRITER)
    found = subprocess.run(["pgrep", "-P", str(caller.pid)], capture_output=True, text=True)
    assert found.stdout == ""  # nothing is left in its process tree
    caller.kill()
    caller.wait()
    let_go(world, WRITER)
    assert "no problems" in Operator(world.repo).wait(60).text


def test_two_callers_start_one_turn(world: World) -> None:
    world.happy()
    command = [sys.executable, "-P", "-m", "cheeseless", "step", "--json"]
    both = [
        subprocess.Popen(command, cwd=world.repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(2)
    ]
    for caller in both:
        caller.communicate()
    turned = [event for event in world.task.journal.events() if event["type"] == "turn"]
    assert len(turned) == len({event["role"] for event in turned})  # none was started twice


def test_stop_ends_the_work_and_step_goes_on(world: World) -> None:
    world.play(WRITER, HOLD, writes(HIDDEN, TESTS))
    operator = Operator(world.repo)
    operator.step(wait=0)
    working(world, 1, WRITER)
    stopped = operator.stop()
    assert stopped.data["state"] == "ready"
    assert "test writer, turn 1 (#1): stopped by you after" in stopped.text
    assert not turns.alive(world.task.turn_dir(1, WRITER))
    assert "nothing was running" in operator.stop().text
    assert "no problems" in operator.step(wait=60).text
    assert "the operator stopped it" in world.prompts(WRITER)[1]


def test_stop_finds_a_worker_whose_starter_died(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl-C, or a shell tool that gives up, just after the worker was started."""
    world.play(WRITER, HOLD)
    works = subprocess.run

    def interrupted(*args: Any, **kwargs: Any) -> Any:
        done = works(*args, **kwargs)
        if kwargs.get("pass_fds"):
            raise KeyboardInterrupt
        return done

    with monkeypatch.context() as patch:
        patch.setattr("cheeseless.operator.subprocess.run", interrupted)
        with pytest.raises(KeyboardInterrupt):
            Operator(world.repo).step(wait=0)
    working(world, 1, WRITER)
    stopped = Operator(world.repo).stop()
    assert "the work was stopped" in stopped.text and stopped.data["state"] == "ready"


def test_nobody_starts_a_turn_while_another_one_is_stopped(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.play(WRITER, HOLD, HOLD)
    operator = Operator(world.repo)
    operator.step(wait=0)
    working(world, 1, WRITER)
    works = turns.stop

    def meanwhile(directory: Path) -> None:
        Operator(world.repo).step(wait=0, everything=True)
        works(directory)

    monkeypatch.setattr(turns, "stop", meanwhile)
    assert operator.stop().data["state"] == "ready"
    monkeypatch.setattr(turns, "stop", works)
    assert not turns.alive(world.task.turn_dir(2, WRITER)) and world.state.turns == {WRITER: 1}


def test_stop_does_not_take_another_command_for_a_worker(world: World) -> None:
    log = world.task.root / "worker.log"
    log.write_text("an old crash\n")
    held = threading.Event()

    def other() -> None:
        with exclusive(world.task.lock):
            held.set()
            time.sleep(1)

    thread = threading.Thread(target=other)
    thread.start()
    held.wait()
    stopped = Operator(world.repo).stop()
    thread.join()
    assert "nothing was running" in stopped.text and log.exists()


def test_an_error_that_every_machine_has_is_never_withheld(world: World) -> None:
    """Whoever is told that it `may repeat hidden tests` looks for a leak, not for a typo."""
    tests = """

@pytest.mark.criterion("join")
def test_no_dictionary(candidate):
    said = candidate.run(["--dict", "/nowhere/kelp.txt"], stdin="x\\n").stderr
    assert "No such file or directory" in said and "not found" in said
"""
    world.play(WRITER, writes(HIDDEN, TESTS + tests))
    world.run(one=True)
    for text, told in {
        "crosscheck: go: command not found in a box. A tool has to be added": False,
        "bwrap: Can't find source path /opt/node: No such file or directory": False,
        "turn: claude is not on PATH: install it": False,
        "it exited with status 1: cannot open /nowhere/kelp.txt": True,
        "it exited with status 1: expected 'quiet-harbour', not 'Quiet Harbour'": True,
    }.items():
        assert world.task.repeats(text, world.state) == told, text


def test_the_end_of_a_long_trouble_is_shown(world: World) -> None:
    text = f"check: it does not build: {'line ' * 900}the real error"
    record(world, {"type": "trouble", "text": text})
    trouble = Operator(world.repo).status()
    assert "it does not build" in trouble.text and "the real error" in trouble.data["needs"]["text"]
    assert any(line.endswith('the real error"') for line in trouble.data["happened"])


def test_a_worker_that_does_not_stop_is_not_called_stopped(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("cheeseless.operator._STOP_SECONDS", 0.2)
    with exclusive(world.task.lock), pytest.raises(OperatorError, match="could not be stopped"):
        Operator(world.repo).stop()


def test_a_task_keeps_its_reference_when_the_setting_changes(world: World) -> None:
    world.happy()
    operator = Operator(world.repo)
    operator.step(wait=60)
    settle(world, reference=False)
    assert "passes all tests, twice" in Operator(world.repo).step(wait=60).text


def test_stop_ends_only_workers(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another command may hold the task for a moment, in an MCP server that has to live on."""
    killed: list[int] = []
    monkeypatch.setattr("cheeseless.operator.os.kill", lambda pid, _signal: killed.append(pid))
    monkeypatch.setattr("cheeseless.operator._STOP_SECONDS", 0.3)
    with exclusive(world.task.lock), pytest.raises(OperatorError):
        Operator(world.repo).stop()
    assert killed == []


def test_after_switching_branches_the_other_task_is_not_forgotten(world: World) -> None:
    world.play(WRITER, HOLD)
    operator = Operator(world.repo)
    operator.step(wait=0)
    working(world, 1, WRITER)
    world.contract(criteria=CRITERIA.replace("task: slug", "task: other"))
    found = operator.status()
    assert found.data["task"] == "other" and found.data["state"] == "no-task"
    assert "task slug is running as well" in found.text
    world.play(WRITER, "pass")
    assert "task slug is running as well" in operator.step(wait=0).text
    operator.stop()
    world.contract()
    assert operator.status().data["state"] == "running"
    assert "stopped by you" in operator.stop().text


def test_a_turn_that_the_operator_starts_by_hand(world: World) -> None:
    world.happy()
    settle(world, engine="manual")
    operator = Operator(world.repo)
    waiting = operator.step(wait=600)  # comes back at once: there is no point in watching it
    assert waiting.data["state"] == "running" and "not started yet" in waiting.data["doing"]
    command = json.loads((world.task.turn_dir(1, WRITER) / "given.json").read_text())["command"]
    assert " ".join(command) in waiting.data["next"]
    subprocess.Popen(command, stdout=subprocess.DEVNULL).wait()
    assert "no problems" in operator.wait(60).text


def test_the_engine_calls_the_operator_once_when_it_is_needed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    class Loud(Process):
        def attention(self, task: str, text: str) -> None:
            calls.append((task, text))

    monkeypatch.setattr(engines, "load", lambda _config: Loud())
    ready_to_lock(world)
    log = world.task.root / "worker.log"
    log.touch()
    before = signal.getsignal(signal.SIGTERM)
    try:
        with exclusive(world.task.lock) as lock:
            advance(world.repo, "slug", lock.fileno(), everything=False, approved=False)
    finally:
        signal.signal(signal.SIGTERM, before)
    assert calls == [("slug", "the tests are ready to be locked")]
    assert not log.exists()  # it ended well


# -- when something goes wrong -----------------------------------------------------------------


def test_a_worker_that_was_killed_is_noticed_and_nothing_is_lost(world: World) -> None:
    world.play(WRITER, HOLD + writes(HIDDEN, TESTS))
    operator = Operator(world.repo)
    operator.step(wait=0)
    working(world, 1, WRITER)
    os.kill(int(world.task.lock.read_text()), signal.SIGKILL)
    cut = operator.wait(60)
    assert cut.data["needs"]["kind"] == "machine"
    assert "something ended it from outside" in cut.data["needs"]["text"]
    assert "test writer, turn 1 (#1)" in cut.data["doing"]  # the agent did not even notice
    let_go(world, WRITER)
    after = operator.step(wait=60)
    assert "no problems" in after.text and len(world.prompts(WRITER)) == 1
    assert "stopped in the middle of its work" in operator.log().text


def test_a_fault_in_cheeseless_is_shown_and_not_silent(world: World) -> None:
    world.happy()
    ready_to_lock(world)
    record(world, {"type": "locked", "acceptance": "", "by": "x", "seed": "s"})
    log = world.task.root / "worker.log"
    log.write_text("Traceback (most recent call last):\n  ...\nKeyError: 'agents'\n")
    broken = Operator(world.repo).status()
    assert broken.data["needs"]["kind"] == "machine"
    assert "KeyError: 'agents'" in broken.text and str(log) in broken.text
    assert "cheeseless step" in broken.data["next"]


def test_an_agent_that_fails_again_and_again(world: World) -> None:
    for _ in range(3):
        record(world, turn(WRITER, "", ok=False, reason="the quota is used up"))
    operator = Operator(world.repo)
    failed = operator.status()
    assert failed.data["needs"]["kind"] == "agent"
    assert 'failed 3 times: "the quota is used up"' in failed.data["needs"]["text"]
    assert "cheeseless assign test-writer AGENT" in failed.data["next"]
    assert "scripted-coder" in failed.data["next"]
    again = operator.step(wait=0)
    assert "what failed is tried again" in again.text and again.data["state"] == "running"


def test_another_agent_can_take_over(world: World) -> None:
    operator = Operator(world.repo)
    world.task  # noqa: B018 - opens it
    with pytest.raises(OperatorError, match="no agent 'gpt'.*claude, codex, scripted"):
        operator.assign(CODER, "gpt")
    with pytest.raises(OperatorError, match="no role 'tester'.*test-writer, reference, coder"):
        operator.assign("tester", "codex")
    assert "codex plays the coder from now on" in operator.assign(CODER, "codex").text
    assert world.state.agent == {CODER: "codex"}


def test_a_machine_that_is_not_ready(world: World) -> None:
    """The agent cannot even be started. The operator hears what to do, no agent is blamed."""
    operator = Operator(world.repo)
    world.task  # noqa: B018 - opens it
    operator.assign(WRITER, "codex")  # which has no login here
    trouble = operator.step(wait=60)
    assert trouble.data["needs"]["kind"] == "machine"
    assert 'while starting a turn: "no login for codex' in trouble.data["needs"]["text"]
    assert "cheeseless doctor" in trouble.data["next"]
    assert "cheeseless assign ROLE AGENT" in trouble.data["next"]
    assert operator.assign(WRITER, "scripted-test-writer").data["state"] == "ready"


def test_a_limit_is_lifted_only_on_request(world: World) -> None:
    world.limits["writer_turns"] = 1
    settle(world)
    record(world, turn(WRITER, "an older spec"))
    operator = Operator(world.repo)
    limited = operator.step(wait=0)
    assert limited.data["needs"]["kind"] == "limit"
    assert "used all 1 turns" in limited.data["needs"]["text"]
    assert "cheeseless step --more" in limited.data["next"]
    lifted = operator.step(wait=0, more=True)
    assert "more turns were allowed" in lifted.text and lifted.data["state"] == "running"


@pytest.mark.parametrize(
    ("reason", "cure"),
    [
        (turns.OUT_OF_TIME, "a turn has 1 minutes: raise `turn_minutes` in"),
        (turns.VANISHED, "a restart, a lack of memory"),
        ("it exited with status 1: 401", "often an expired login"),
    ],
)
def test_an_agent_that_fails_for_different_reasons(world: World, reason: str, cure: str) -> None:
    ready_to_lock(world)
    operator = Operator(world.repo)
    approve(operator)
    record(world, *[turn(CODER, world.state.spec, ok=False, reason=reason)] * 3)
    needs = operator.status()
    assert needs.data["needs"]["kind"] == "agent" and reason in needs.data["needs"]["text"]
    assert cure in needs.data["next"]


def test_a_build_that_needs_something_of_this_machine(world: World) -> None:
    """Nobody but the operator can help: the log says what is missing, and `step` tries again."""
    tool = world.root / "tools" / "compiler"
    tool.parent.mkdir()
    tool.touch()
    world.contract(criteria=CRITERIA.replace("run:", f"build: [[ls, {tool}]]\nrun:"))
    world.happy()
    operator = Operator(world.repo)
    checked = operator.step(wait=60)
    assert "The project as it is now does not build in a box." in checked.text
    assert f"    $ ls {tool}\n" in checked.text
    operator.step(wait=60)
    stalled = operator.step(wait=60)
    assert (stalled.data["needs"]["kind"], stalled.data["stage"]) == ("stalled", "reference")
    assert "The reference's program does not build" in stalled.data["needs"]["text"]
    assert f"> $ ls {tool}\n" in stalled.data["needs"]["text"]
    assert "add it to [sandbox] in" in stalled.data["next"]
    settings = world.root / "config" / "cheeseless" / "config.toml"
    settings.write_text(f'{settings.read_text()}[sandbox]\nmounts = ["{tool.parent}"]\n')
    again = Operator(world.repo).step(wait=60)
    assert again.data["needs"]["kind"] == "approval", again.text
    assert len(world.prompts(REFERENCE)) == 2 and len(world.prompts(WRITER)) == 1


def test_a_coder_that_does_not_keep_its_hands_off(world: World) -> None:
    ready_to_lock(world)
    world.play(CODER, writes(".github/x.yml", "a: b\n") + writes("slug.py", GOOD), "pass")
    operator = Operator(world.repo)
    approve(operator)
    assert "the coder's program cannot be handed over as it is" in operator.step(wait=60).text
    stalled = operator.step(wait=60)
    assert "> - .github/x.yml" in stalled.data["needs"]["text"]
    assert stalled.data["next"].startswith("tell the coder what it has to undo, with")


def test_a_contract_that_the_test_writer_broke_stays_out_of_the_checkout(world: World) -> None:
    broken = CRITERIA.replace("description: Words", "description: Note: words")
    world.play(WRITER, writes(HIDDEN, TESTS) + writes("acceptance/contract/criteria.yaml", broken))
    world.play(WRITER, writes("acceptance/contract/criteria.yaml", CRITERIA))
    operator = Operator(world.repo)
    assert "1 problem(s)" in operator.step(wait=60).text
    assert (world.repo / "acceptance/contract/criteria.yaml").read_text() == CRITERIA
    assert "no problems" in operator.step(wait=60).text


def test_an_edit_that_cannot_be_used_is_named_while_the_work_goes_on(world: World) -> None:
    world.play(WRITER, HOLD)
    operator = Operator(world.repo)
    operator.step(wait=0)
    working(world, 1, WRITER)
    world.contract(criteria="task: slug\n")
    assert "acceptance/contract cannot be used as it is" in operator.wait(0).text


def test_the_test_writer_leaves_its_problems(world: World) -> None:
    whole = world.state.acceptance
    problem = "hidden/test_slug.py::test_underscore is skipped"
    record(world, turn(WRITER, world.state.spec))
    record(world, {"type": "checked", "acceptance": whole, "problems": [problem], "tests": {}})
    stalled = Operator(world.repo).status()
    assert stalled.data["needs"]["kind"] == "stalled"
    assert "1 problem(s)" in stalled.data["needs"]["text"]
    assert "cheeseless log --hidden" in stalled.data["next"]
    assert "test_underscore" not in seen(stalled)


def test_time_that_runs_backwards_is_no_time(world: World) -> None:
    """The clock of a laptop is set right after it wakes up."""
    world.play(WRITER, HOLD)
    operator = Operator(world.repo)
    operator.step(wait=0)
    working(world, 1, WRITER)
    view = operator._view(world.task)
    view.lines[-1]["at"] = "2999-01-01T00:00:00+00:00"
    assert view.data(0)["doing"].endswith(", 0 s")


def test_nobody_moves_after_the_reference_failed(world: World) -> None:
    ready_to_lock(world)
    crossed = {"type": "crosschecked", "acceptance": world.state.acceptance, "tree": "reference-1"}
    record(world, {**crossed, "failed": ["hidden/x.py::test_underscore"], "criteria": ["sep"]})
    stalled = Operator(world.repo).status()
    assert stalled.data["needs"]["kind"] == "stalled"
    assert "They belong to: sep." in stalled.data["needs"]["text"]
    assert "cheeseless tell reference" in stalled.data["next"]
    assert "test_underscore" not in seen(stalled)


def test_a_coder_that_stands_firm(world: World) -> None:
    ready_to_lock(world)
    operator = Operator(world.repo)
    approve(operator)
    whole = world.state.acceptance
    record(world, turn(CODER, world.state.spec, tree="coder-1"))
    record(world, judged(world, "coder-1", failed=["join", "sep"], held=["sep"]))
    record(world, {"type": "review", "role": CODER, "acceptance": whole, "tree": "coder-1"})
    stalled = operator.status()
    assert stalled.data["needs"]["kind"] == "stalled"
    assert "failing: join; failing only held-back tests: sep" in stalled.data["needs"]["text"]
    assert [c["status"] for c in stalled.data["criteria"]] == ["fail", "held"]
    assert "cheeseless tell coder" in stalled.data["next"]


# -- talking to roles --------------------------------------------------------------------------


def test_a_message_must_not_carry_hidden_values_to_a_coder(world: World) -> None:
    ready_to_lock(world)
    operator = Operator(world.repo)
    leak = "Mind the case Grey Seal, it has to give grey_seal."
    with pytest.raises(OperatorError) as caught:
        operator.tell(CODER, leak)
    assert "2 name(s) or value(s)" in str(caught.value)
    assert "Grey Seal" not in str(caught.value)
    assert not world.state.mail(CODER)
    operator.tell(WRITER, leak)
    operator.tell(CODER, leak, force=True)
    assert world.state.mail(CODER)[0].text == leak


def test_messages_that_cannot_arrive(world: World) -> None:
    world.reference = False
    world.task  # noqa: B018 - opens it
    operator = Operator(world.repo)
    with pytest.raises(OperatorError, match="empty"):
        operator.tell(CODER, "  \n")
    with pytest.raises(OperatorError, match="no role 'reference'.*test-writer, coder"):
        operator.tell(REFERENCE, "hello")


def test_messages_during_a_turn_wait_for_it_and_keep_their_order(world: World) -> None:
    world.play(WRITER, HOLD)
    operator = Operator(world.repo)
    operator.step(wait=0)
    assert "waits for the current step to end" in operator.tell(WRITER, "first").text
    operator.tell(WRITER, "second")
    with pytest.raises(OperatorError, match=r"going on right now(.|\n)*wait(.|\n)*stop"):
        operator.approve(by="Kamil")
    operator.stop()
    operator.tell(WRITER, "third")
    assert [m.text for m in world.state.mail(WRITER)] == ["first", "second", "third"]


def test_a_change_to_the_contract_is_noticed(world: World) -> None:
    ready_to_lock(world)
    operator = Operator(world.repo)
    world.contract(CLEARER)
    assert "acceptance/contract was changed; the next step takes that in" in operator.status().text
    with pytest.raises(
        OperatorError, match="nothing to approve(.|\n)*with the change to the contract"
    ):
        operator.approve(by="Kamil")
    world.contract(CLEARER, "task: slug\n")
    assert "cannot be used as it is" in operator.status().text
    with pytest.raises(OperatorError, match="cannot be used yet(.|\n)*criteria must be"):
        operator.step(wait=0)


# -- the log -----------------------------------------------------------------------------------


def test_the_log_shows_the_hidden_side_only_on_request(world: World) -> None:
    ready_to_lock(world)
    letter = {"type": "mail", "from": "host", "to": WRITER, "kind": "crosscheck"}
    record(world, {**letter, "text": "test_underscore: got 'grey-seal'"})
    operator = Operator(world.repo)
    assert "test_underscore" not in seen(operator.log())
    assert "    test_underscore: got 'grey-seal'" in operator.log(hidden=True).text
    assert len(operator.log(last=2).data["happened"]) == 2
    with pytest.raises(OperatorError, match="cheeseless log --turn 1 --hidden"):
        operator.log(turn=1)
    with pytest.raises(OperatorError, match="no turn 9"):
        operator.log(turn=9)


def test_events_in_words() -> None:
    """One line for each kind of event, as the operator reads it."""
    lines = [
        {"type": "opened", "task": "t", "baseline": "0123456789abcdef", "reference": False},
        {"type": "acceptance", "by": OPERATOR, "spec": "s1", "acceptance": "a1"},
        turn(WRITER, "s1", seconds=5000, cost=1.5),
        {"type": "checked", "acceptance": "a1", "problems": ["x is wrong"], "tests": {}},
        {"type": "mail", "from": "host", "to": WRITER, "kind": "problems", "text": "x is wrong"},
        {"type": "checked", "acceptance": "a1", "problems": [], "tests": {"a": 2, "b": 3}},
        turn(REFERENCE, "s1", ok=False, reason="API error\n429", seconds=12, refused=["pypi.org"]),
        {"type": "crosschecked", "acceptance": "a1", "tree": "r", "failed": [], "reason": "build"},
        {"type": "crosschecked", "acceptance": "a1", "tree": "r", "failed": ["x", "y"],
         "criteria": ["a"], "late": 20},
        {"type": "locked", "acceptance": "a1", "by": "Kamil", "seed": "secret-seed"},
        {"type": "judged", "acceptance": "a1", "tree": "c", "passed": False, "failed": [],
         "held": [], "reason": "build"},
        {"type": "judged", "acceptance": "a1", "tree": "d", "passed": True, "failed": [],
         "held": [], "reason": ""},
        {"type": "mail", "from": "host", "to": WRITER, "kind": "not delivered", "text": "no"},
        {"type": "from-a-later-version"},
    ]  # fmt: skip
    journal = [{"at": "2020-01-01T10:00:00+00:00", "events": [event]} for event in lines]
    told = [t.text.split(" ", 2)[-1] for t in replies.Story().tell(journal)]
    assert told == [
        "the task was opened from commit 0123456789, without a reference",
        "test writer, turn 1 (#1): finished in 83 min, $1.50",
        "the host found 1 problem(s) in the tests; the test writer gets the list",
        "the host checked the tests: 5 tests for 2 criteria, no problems",
        'reference, turn 1 (#2): failed after 12 s: "API error 429"; it asked for hosts it may '
        'not reach: "pypi.org"',
        "the reference's program does not build; the reference is told",
        "the reference's program fails 2 test(s) of a (they did not finish in 20 minutes, "
        "`suite_minutes`); the test writer compares them with the spec",
        "the tests were approved by Kamil and locked",
        "round 1: the coder's program does not build, so nothing was tested",
        "round 2: all 2 criteria pass, held-back tests included",
        "the test writer's answer gave hidden values away and went back to be reworded",
    ]
