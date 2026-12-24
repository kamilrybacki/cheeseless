"""Whole tasks, from a spec to a branch, with real boxes and scripted agents."""

from __future__ import annotations

from cheeseless.state import CODER, REFERENCE, WRITER
from tests.e2e.world import GOOD, IGNORES_SEP, SPEC, TESTS, World, writes


def test_the_whole_way_from_spec_to_branch(world: World) -> None:
    world.happy()
    step = world.run()
    assert (step.kind, step.reason) == ("done", "cheeseless/slug")
    assert world.steps() == [
        "open",
        *("prepare", "start", "turn", "check"),
        *("prepare", "start", "turn", "crosscheck", "lock"),
        *("prepare", "start", "turn", "judge", "publish"),
    ]
    files = world.git("ls-tree", "-r", "--name-only", "cheeseless/slug").splitlines()
    assert files == [
        "README.md",
        "acceptance/contract/criteria.yaml",
        "acceptance/contract/spec.md",
        "acceptance/hidden/test_slug.py",
        "slug.py",
    ]
    assert world.git("log", "--format=%s", "main..cheeseless/slug").splitlines() == [
        "feat: slug",
        "test: accept slug",
    ]
    assert world.git("branch", "--show-current") == "main"


def test_a_failed_verdict_names_criteria_and_hints_but_no_test(world: World) -> None:
    world.happy()
    world.scenes.joinpath(CODER, "1.py").write_text(writes("slug.py", IGNORES_SEP))
    world.play(CODER, writes("slug.py", GOOD))
    world.finish()
    verdict = world.prompts(CODER)[1]
    assert "FAIL  sep" in verdict and "ok    join" in verdict
    for secret in ("test_underscore", "Grey Seal", "grey_seal", "test_slug", "CANARY"):
        assert secret not in "".join(world.prompts(CODER))


def test_a_coder_asks_and_the_spec_gets_clearer_before_anything_is_judged(world: World) -> None:
    clearer = SPEC + "\nA separator may be longer than one character.\n"
    world.happy()
    world.scenes.joinpath(CODER, "1.py").write_text("ask('sep: may X be longer than one char?')")
    world.play(WRITER, writes("acceptance/contract/spec.md", clearer))
    world.play(REFERENCE, "pass")
    world.play(CODER, writes("slug.py", GOOD))
    world.finish()
    assert "may X be longer" in world.prompts(WRITER)[1]
    reply = world.prompts(CODER)[1]
    assert "+A separator may be longer than one character." in reply
    assert "making the spec clearer" in reply
    assert world.steps().count("judge") == 1
    assert (world.repo / "acceptance/contract/spec.md").read_text() == clearer


def test_a_wrong_test_is_caught_by_the_reference(world: World) -> None:
    wrong = TESTS.replace('"low-tide-mark\\n"', '"low---tide-mark\\n"')
    assert wrong != TESTS
    world.play(WRITER, writes("acceptance/hidden/test_slug.py", wrong))
    world.play(WRITER, writes("acceptance/hidden/test_slug.py", TESTS))
    world.play(REFERENCE, writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    world.finish()
    complaint = world.prompts(WRITER)[1]
    assert "test_many_spaces" in complaint and "low-tide-mark" in complaint
    assert len(world.prompts(CODER)) == 1


def test_a_wrong_test_that_the_reference_shares_is_reviewed_when_the_coder_stands_firm(
    world: World,
) -> None:
    """Both misread the spec the same way; the coder does not, and says so by not moving."""
    wrong = TESTS.replace('"n/a\\n"', '"\\n"')
    assert wrong != TESTS
    misreads = GOOD.replace(' or "n/a"', "")
    world.play(WRITER, writes("acceptance/hidden/test_slug.py", wrong))
    world.play(REFERENCE, writes("slug.py", misreads), writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    says = "answer('An empty line has a fixed output of its own: see the last sentence.')"
    world.play(WRITER, writes("acceptance/hidden/test_slug.py", TESTS) + says, says)
    step = world.run()
    assert step.kind == "done", (step, world.steps())
    assert "n/a" in world.prompts(WRITER)[1]


def test_the_test_writer_tries_its_tests_before_the_turn_is_over(world: World) -> None:
    world.happy()
    tries = f"""
{writes("acceptance/hidden/test_slug.py", TESTS)}
{writes("/tmp/prototype.py", IGNORES_SEP)}
write("/home/agent/start.txt", shell("cd /work && /cheeseless/try-tests"))
write("/home/agent/mine.txt", shell("/cheeseless/try-tests -- python3 /tmp/prototype.py"))
"""
    world.scenes.joinpath(WRITER, "1.py").write_text(tries)
    world.finish()
    home = world.task.root / "home" / WRITER
    assert "5 failed" in (home / "start.txt").read_text()
    assert "2 failed, 3 passed" in (home / "mine.txt").read_text()
