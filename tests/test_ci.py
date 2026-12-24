"""``cheeseless ci`` judges a commit by the tests it carries."""

from __future__ import annotations

from pathlib import Path

import pytest

from cheeseless import cli
from tests.e2e.world import GOOD, IGNORES_SEP, TESTS, World


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A repository as it is after a branch was merged: contract, tests and program committed."""
    world = World(tmp_path, monkeypatch)
    monkeypatch.chdir(world.repo)
    commit(world, GOOD)
    return world


def commit(world: World, program: str, tests: str = TESTS) -> None:
    world.put("slug.py", program)
    world.put("acceptance/hidden/test_slug.py", tests)
    world.git("add", "-A")
    world.git("commit", "-q", "--allow-empty", "-m", "work")


def test_a_commit_that_passes(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.put("slug.py", "broken, but not committed")
    assert cli.main(["ci"]) == 0
    shown = capsys.readouterr().out
    assert "pass  join: 3 of 3 tests pass" in shown and "pass  sep: 2 of 2 tests pass" in shown


def test_a_failure_is_shown_in_full(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    commit(world, IGNORES_SEP)
    assert cli.main(["ci"]) == 1
    shown = capsys.readouterr().out
    assert "pass  join" in shown and "FAIL  sep: 0 of 2 tests pass" in shown
    assert "test_underscore" in shown and "'Grey Seal\\n'" in shown and "'grey-seal\\n'" in shown
    assert cli.main(["ci", "HEAD~1"]) == 0


def test_tests_that_were_removed_or_broken_do_not_pass(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(world, GOOD, TESTS.split('@pytest.mark.criterion("sep"', 1)[0])
    assert cli.main(["ci"]) == 1
    assert "FAIL  sep: 0 of 0 tests pass" in capsys.readouterr().out
    commit(world, GOOD, "import nothing_like_this\n")
    assert cli.main(["ci"]) == 1
    assert "nothing_like_this" in capsys.readouterr().out


def test_a_build_that_fails(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    criteria = "task: slug\nrun: [python3, slug.py]\nbuild: [[sh, -c, 'echo no luck; exit 3']]\n"
    world.contract(criteria=f"{criteria}criteria: [{{id: join, description: d}}]\n")
    commit(world, GOOD)
    assert cli.main(["ci"]) == 1
    assert "no luck" in capsys.readouterr().out


def test_a_commit_without_tests(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.git("rm", "-rq", "acceptance")
    world.git("commit", "-q", "-m", "gone")
    assert cli.main(["ci"]) == 1
    assert "no usable contract" in capsys.readouterr().out


def test_a_machine_that_cannot_judge_says_nothing_about_the_commit(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["ci", "no-such-commit"]) == 2
    broken = world.root / "bin" / "bwrap"
    broken.parent.mkdir()
    broken.write_text("#!/bin/sh\necho 'bwrap: no permission' >&2\nexit 1\n")
    broken.chmod(0o755)
    monkeypatch.setenv("PATH", str(broken.parent), prepend=":")
    assert cli.main(["ci"]) == 2
    printed = capsys.readouterr()
    assert "no permission" in printed.err and "FAIL" not in printed.out


def test_it_judges_wherever_the_machine_keeps_its_files(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A task is refused in such places, since its tests are secret. These are public."""
    for place in ("/usr/local/state", str(world.repo / ".state")):
        monkeypatch.setenv("XDG_STATE_HOME", place)
        assert cli.main(["step"]) == 1
        assert cli.main(["ci"]) == 0, capsys.readouterr().err
    assert not list(world.repo.glob(".state")) and not Path("/usr/local/state").exists()
