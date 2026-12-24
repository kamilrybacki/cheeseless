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


FIXED = "Nothing to do here, friend"
RULE = f"\nIf the line is a single `-`, it prints `{FIXED}`.\n"
WITH_RULE = (
    TESTS
    + f"""

@pytest.mark.criterion("join")
def test_only_a_dash(candidate):
    assert candidate.run(stdin="-\\n").stdout == "{FIXED}\\n"
"""
)
KNOWS_RULE = f"""
import sys

line = sys.stdin.readline()
sep = sys.argv[2] if sys.argv[1:] else "-"
print("{FIXED}" if line.strip() == "-" else sep.join(line.lower().split()) or "n/a")
"""


def test_a_rule_that_is_in_the_spec_can_be_quoted(world: World) -> None:
    """The host asked about it once, and the test writer left it there: it is meant to be there."""
    world.play(
        WRITER,
        writes(HIDDEN, WITH_RULE) + writes("acceptance/contract/spec.md", SPEC + RULE),
        "pass",
        f"answer('As the spec says: it prints `{FIXED}`, and nothing else.')",
    )
    world.play(REFERENCE, writes("slug.py", KNOWS_RULE) + "ask('What is printed for a dash?')")
    world.play(CODER, writes("slug.py", KNOWS_RULE))
    world.finish()
    assert "and nothing else" in world.prompts(REFERENCE)[1]
    assert world.state.turns == {WRITER: 3, REFERENCE: 2, CODER: 1}


def test_a_rule_that_the_operator_adds_is_no_secret(world: World) -> None:
    """No test had it when it was written, so nobody has to think about where it came from."""
    world.play(WRITER, writes(HIDDEN, TESTS), writes(HIDDEN, WITH_RULE))
    world.play(REFERENCE, writes("slug.py", GOOD), writes("slug.py", KNOWS_RULE))
    world.play(CODER, writes("slug.py", KNOWS_RULE))
    assert world.run(auto_approve=False).needs == "approval"
    world.contract(SPEC + RULE)
    world.finish()
    assert world.state.turns[WRITER] == 2


def test_the_operator_does_what_the_test_writer_has_asked_for(world: World) -> None:
    """Its file is the same then as the one that the test writer may not have written."""
    other = CRITERIA.replace("run: [python3, slug.py]", "run: [python3, -B, slug.py]")
    asks = writes("acceptance/contract/criteria.yaml", other) + "ask('May `run` have a -B?')"
    world.play(WRITER, writes(HIDDEN, TESTS) + asks, "pass")
    world.play(REFERENCE, writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    assert world.run().needs == "answer"
    leave_a_note(world, WRITER, "Yes, like that.")
    world.contract(SPEC, other)
    world.finish()
    assert world.state.turns[WRITER] == 2 and world.state.problems == 0


def test_a_yes_in_words_does_not_change_how_the_program_is_started(world: World) -> None:
    """The test writer hears what it was before, and asks."""
    other = CRITERIA.replace("run: [python3, slug.py]", "run: [python3, -B, slug.py]")
    world.play(WRITER, writes(HIDDEN, TESTS) + writes("acceptance/contract/criteria.yaml", other))
    world.play(WRITER, "ask('May `run` have a -B?')", "pass")
    world.play(REFERENCE, writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    assert world.run().needs == "answer"
    letter = world.prompts(WRITER)[1]
    assert 'only the operator can change `run`, so make it `["python3", "slug.py"]` again' in letter
    leave_a_note(world, WRITER, "Yes, and I have changed it.")
    world.contract(SPEC, other)
    world.finish()


def test_all_mistakes_come_in_one_letter(world: World) -> None:
    """Each letter costs a turn."""
    hook = "def pytest_configure(config): ...\n"
    other = CRITERIA.replace("run: [python3, slug.py]", "run: [python3, -B, slug.py]")
    wrong = {
        "acceptance/hidden/conftest.py": hook,
        "acceptance/hidden/.gitattributes": "* text\n",
        "acceptance/contract/notes.md": "x\n",
        "acceptance/contract/criteria.yaml": other,
    }
    world.play(WRITER, writes(HIDDEN, TESTS) + "".join(map(writes, wrong, wrong.values())))
    away = " ".join([*wrong][:3])
    right = writes("acceptance/contract/criteria.yaml", CRITERIA) + f"shell('rm {away}')\n"
    world.play(WRITER, right)
    world.play(REFERENCE, writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    world.finish()
    [letter] = world.prompts(WRITER)[1:]
    for name in ("hidden/conftest.py", ".gitattributes", "contract/notes.md", "`run`"):
        assert name in letter


def test_a_task_that_an_older_version_checked_keeps_its_hints(world: World) -> None:
    """That version compared the hints as well, but it did not write down which ones there were."""
    world.happy()
    shouts = "import sys\nprint(sys.stdin.readline().strip() + '!')\n"
    world.scenes.joinpath(CODER, "1.py").write_text(writes("slug.py", shouts))
    world.play(CODER, writes("slug.py", GOOD))
    assert world.run(auto_approve=False).needs == "approval"
    path = world.task.root / "journal.jsonl"
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    for event in (event for line in lines for event in line["events"]):
        if event["type"] == "checked":
            del event["hints"], event["names"]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    world.finish()
    # Three tests of `join` fail. One is held back, and two have a hint.
    assert "      hint: " in world.prompts(CODER)[1]
