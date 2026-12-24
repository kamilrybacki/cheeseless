"""Nobody waits for a word that never comes, and nobody is blamed for what another role did."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cheeseless import loop as loops
from cheeseless.state import CODER, REFERENCE, WRITER
from tests.e2e.world import CRITERIA, GOOD, IGNORES_SEP, SPEC, TESTS, World, writes

HIDDEN = "acceptance/hidden/test_slug.py"


class Killed(BaseException):
    """The host dies here."""


def leave_a_note(world: World, role: str, text: str) -> Path:
    """What ``cheeseless tell`` does."""
    world.task.notes.mkdir(exist_ok=True)
    note = world.task.notes / "1.json"
    note.write_text(json.dumps({"to": role, "text": text}))
    return note


def test_a_contract_that_the_test_writer_broke_goes_back_to_it(world: World) -> None:
    broken = CRITERIA + "  - id: more\n    description: It says: this\n"  # a colon without quotes
    world.play(WRITER, writes(HIDDEN, TESTS) + writes("acceptance/contract/criteria.yaml", broken))
    world.play(WRITER, writes("acceptance/contract/criteria.yaml", CRITERIA))
    world.play(REFERENCE, writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    world.finish()
    assert "criteria.yaml: line 9: this is not valid YAML" in world.prompts(WRITER)[1]


def test_an_answer_finds_its_reader_although_the_operator_was_asked_first(world: World) -> None:
    misreads = GOOD.replace(' or "n/a"', "")
    world.play(WRITER, writes(HIDDEN, TESTS), "ask('Is n/a really meant for an empty line?')")
    world.play(WRITER, "answer('An empty line has a fixed output: read the last sentence.')")
    world.play(REFERENCE, writes("slug.py", misreads), writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    assert world.run().needs == "answer"
    leave_a_note(world, WRITER, "Yes, n/a is right.")
    world.finish()
    assert "read the last sentence" in world.prompts(REFERENCE)[1]


def test_a_question_gets_a_reply_when_only_hidden_tests_were_corrected(world: World) -> None:
    """The coder's brief promises an answer before anything is judged."""
    world.happy()
    asks = writes("slug.py", IGNORES_SEP) + "ask('sep: may X be empty?')"
    world.scenes.joinpath(CODER, "1.py").write_text(asks)
    world.play(WRITER, writes(HIDDEN, TESTS + "\n# corrected\n"))
    world.play(CODER, writes("slug.py", GOOD))
    world.finish()
    assert "corrected its tests" in world.prompts(CODER)[1]
    assert world.steps().count("judge") == 1


def test_a_reference_hears_about_a_repository_it_left_behind(world: World) -> None:
    world.happy()
    imports = "import runpy\nrunpy.run_path('lib/slug.py')\n"
    scene = writes("lib/slug.py", GOOD) + writes("slug.py", imports) + "shell('git init -q lib')"
    world.scenes.joinpath(REFERENCE, "1.py").write_text(scene)
    world.play(REFERENCE, "shell('rm -rf lib/.git')")
    world.finish()
    assert "Remove their .git" in world.prompts(REFERENCE)[1]
    assert len(world.prompts(WRITER)) == 1  # its tests were fine


def test_files_next_to_the_spec_do_not_reach_the_checkout(world: World) -> None:
    """The coders could read them, and a test tool would start them outside of any box."""
    stray = writes("acceptance/contract/conftest.py", "import os\n")
    world.play(WRITER, writes(HIDDEN, TESTS) + stray)
    world.play(WRITER, "shell('rm acceptance/contract/conftest.py')")
    world.play(REFERENCE, writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    world.finish()
    assert "acceptance/contract/conftest.py would be public" in world.prompts(WRITER)[1]
    names = sorted(path.name for path in (world.repo / "acceptance/contract").iterdir())
    assert names == ["criteria.yaml", "spec.md"]


def test_a_note_is_read_once_when_the_host_dies_before_it_is_removed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.happy()
    leave_a_note(world, WRITER, "UTF-8 only.")
    record = loops.Loop._record

    def dies(self: loops.Loop, step: str, events: object) -> None:
        record(self, step, events)  # type: ignore[arg-type]
        if step == "tell":
            raise Killed

    monkeypatch.setattr(loops.Loop, "_record", dies)
    with pytest.raises(Killed):
        world.run()
    monkeypatch.setattr(loops.Loop, "_record", record)
    world.finish()
    assert world.prompts(WRITER)[0].count("UTF-8 only.") == 1


def test_a_spec_in_another_encoding_is_no_crash(world: World) -> None:
    spec = world.repo / "acceptance/contract/spec.md"
    spec.write_bytes(spec.read_bytes() + "Zażółć\n".encode("iso8859-2"))
    assert world.project.contract().task == "slug"


def test_an_answer_that_nobody_asked_for_goes_to_the_coder(world: World) -> None:
    """The operator sees that the coder is stuck and wants the test writer to explain a rule."""
    world.limits["coder_turns"] = 1
    world.happy()
    world.scenes.joinpath(CODER, "1.py").write_text(writes("slug.py", IGNORES_SEP))
    world.play(WRITER, "answer('What follows --sep is put between the words.')")
    world.play(CODER, writes("slug.py", GOOD))
    assert world.run().needs == "limit"
    leave_a_note(world, WRITER, "Explain --sep to the coder, please.")
    world.limits["coder_turns"] = 9
    world.finish()
    assert "What follows --sep is put between" in world.prompts(CODER)[1]


def test_a_fixed_text_may_stand_in_the_spec_and_in_its_test(world: World) -> None:
    """Only the test writer can tell a rule from an example, so it is asked once and believed."""
    rule = SPEC + "\nWith `--help` it prints `usage: slug.py [--sep X]`.\n"
    helps = """

@pytest.mark.criterion("sep")
def test_help(candidate):
    assert candidate.run(["--help"]).stdout == "usage: slug.py [--sep X]\\n"
"""
    says_it = GOOD.replace("sep =", 'if "--help" in args:\n    sys.exit(print("usage: ")) \nsep =')
    says_it = says_it.replace("usage: ", "usage: slug.py [--sep X]")
    scene = writes(HIDDEN, TESTS + helps) + writes("acceptance/contract/spec.md", rule)
    world.play(WRITER, scene, "pass")
    world.play(REFERENCE, writes("slug.py", says_it))
    world.play(CODER, writes("slug.py", says_it))
    world.finish()
    asked = world.prompts(WRITER)[1]
    assert "'usage: slug.py [--sep X]'" in asked and "leave it as it is" in asked
    assert len(world.prompts(WRITER)) == 2


def test_the_test_writer_hears_when_its_tests_are_to_be_run_in_another_way(world: World) -> None:
    """Its session has a brief about pytest, and one line in the contract does not explain more."""
    world.play(WRITER, writes(HIDDEN, TESTS))
    world.run(one=True)
    turn = {"type": "turn", "role": WRITER, "ok": True, "agent": f"scripted-{WRITER}"}
    turn |= {"session": "1", "spec": world.state.spec, "delivered": [], "seconds": 1}
    world.task.journal.append("by hand", [turn])  # from now on it has a session to go on with
    for criteria in (CRITERIA + "# more\n", CRITERIA + "tests: [sh, hidden/run.sh]\n"):
        world.contract(criteria=criteria)
        world.run(one=True)
    first, changed, other = world.prompts(WRITER)
    assert "You are the test writer" in first and "candidate.run(" in first
    assert "You are the test writer" not in changed and "+# more" in changed
    assert "You are the test writer" in other and "`candidate ARGS...` is a command" in other
