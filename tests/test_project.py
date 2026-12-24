"""Where a task lives: opened from a real repository, found again, and in nobody's way."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest

from cheeseless.contract import ContractError
from cheeseless.journal import Journal
from cheeseless.project import Project, clear, exposes_tasks, state_home
from cheeseless.trees import GitError

SPEC = "# toy\n\nPrints zażółć.\n"
CRITERIA = "task: toy\nrun: [x]\ncriteria:\n  - id: rows\n    description: Counts rows.\n"
CONTRACT = "acceptance/contract"
OLD = "hidden/test_old.py"


def git(cwd: Path, *args: str) -> str:
    who = ("-c", "user.name=Olga", "-c", "user.email=olga@example.org")
    done = subprocess.run(["git", *who, *args], cwd=cwd, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return root


def names(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository with the tests of an earlier task, and a contract that is not committed."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    root = write(tmp_path / "my repo", f"acceptance/{OLD}", "OLD = 1\n")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "start")
    write(root, f"{CONTRACT}/spec.md", SPEC)
    return write(root, f"{CONTRACT}/criteria.yaml", CRITERIA)


# -- opening and finding a task ------------------------------------------------------------


def test_a_task_is_the_last_commit_and_the_contract_in_the_checkout(repo: Path) -> None:
    before = git(repo, "status", "--porcelain", "-uall")
    project = Project.find(repo / "acceptance")
    task = project.open(reference=False)
    state = task.state()
    assert (state.task, state.baseline) == ("toy", git(repo, "rev-parse", "HEAD"))
    assert not state.with_reference
    assert state.public == state.agreed == state.shown == state.spec == task.checkout_spec()
    assert task.hidden_files(state.acceptance) == {OLD: b"OLD = 1\n"}
    public = task.public_text(state.spec)
    assert SPEC in public and CRITERIA in public and "OLD" not in public
    assert task.contract(state.acceptance) == project.contract()
    assert task.root.stat().st_mode & 0o077 == 0
    assert git(repo, "status", "--porcelain", "-uall") == before


def test_nothing_is_opened_without_a_commit_or_a_contract(repo: Path) -> None:
    git(repo, "checkout", "-q", "--orphan", "new")
    with pytest.raises(GitError, match="Commit what there is"):
        Project.find(repo).open(reference=True)
    (repo / CONTRACT / "spec.md").unlink()
    with pytest.raises(ContractError, match=r"spec\.md is missing"):
        Project.find(repo).open(reference=True)
    assert Project.find(repo).tasks() == []


def test_a_spec_that_is_a_link_is_refused_or_can_be_read_by_the_agents(repo: Path) -> None:
    (repo / CONTRACT / "spec.md").rename(repo / "spec.md")
    (repo / CONTRACT / "spec.md").symlink_to("../../spec.md")
    try:
        task = Project.find(repo).open(reference=True)
    except ContractError:
        return
    assert (task.acceptance / "contract" / "spec.md").read_text() == SPEC


def test_the_task_is_the_one_that_the_checkout_is_about(repo: Path) -> None:
    project = Project.find(repo)
    assert project.task() is None
    assert project.root != Project(repo / "vendor" / repo.name).root  # another one of that name
    for moved, name in ((2, "one"), (0, "two"), (1, "three")):
        write(repo, f"{CONTRACT}/criteria.yaml", CRITERIA.replace("toy", name))
        os.utime(project.open(reference=True).journal.path, (moved, moved))
    assert [task.name for task in project.tasks()] == ["one", "three", "two"]
    found = {}
    for line in ("task: three", "task: four", "task: [", ""):  # the last two name nothing
        write(repo, f"{CONTRACT}/criteria.yaml", CRITERIA.replace("task: toy", line))
        tasks = (project.task(), project.task(latest=True))
        found[line] = [task.name if task else None for task in tasks]
    nothing = [None, "one"]  # only who looks gets another task than the one that is meant
    assert found["task: three"] == ["three", "three"] and found["task: four"] == [None, None]
    assert found["task: ["] == found[""] == nothing
    write(repo, f"{CONTRACT}/criteria.yaml", "task: three\nrun: [\n")
    assert project.task() is None  # no name can be read, ...
    write(repo, f"{CONTRACT}/criteria.yaml", "task: three\nrun: 7\n")
    assert (three := project.task()) and three.name == "three"  # ... or the rest is half-edited
    assert (two := project.task("two")) and two.name == "two" and project.task("four") is None


def test_a_task_that_was_half_opened_starts_from_the_commit_of_today(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def dies(*_: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(Journal, "append", dies)
        Project.find(repo).open(reference=True)
    git(repo, "rm", "-q", f"acceptance/{OLD}")
    git(repo, "commit", "-q", "-m", "drop the old tests")
    task = Project.find(repo).open(reference=True)
    assert task.hidden_files(task.state().acceptance) == {}


# -- the contract, in both directions ------------------------------------------------------


def test_the_contract_goes_both_ways_and_takes_nothing_along(repo: Path) -> None:
    write(repo, f"{CONTRACT}/old.txt", "x")
    task = Project.find(repo).open(reference=True)
    (repo / CONTRACT / "old.txt").unlink()
    write(repo, "acceptance/notes.txt", "mine")
    write(repo, f"{CONTRACT}/data/a.csv", "1,2\n")
    write(repo, f"{CONTRACT}/spec.md", SPEC + "More.\n")
    task.take_contract()
    spec, _whole = task.digests()
    assert spec == task.checkout_spec() != task.state().spec
    public = ["contract/criteria.yaml", "contract/data/a.csv", "contract/spec.md"]
    assert names(task.acceptance) == [*public, OLD]

    clear(task.acceptance / "contract" / "data")
    write(task.acceptance, "contract/spec.md", SPEC + "Clearer.\n")
    spec, _whole = task.digests()
    task.give_contract(spec)
    assert task.checkout_spec() == spec
    assert names(repo / "acceptance") == [public[0], public[2], OLD, "notes.txt"]
    assert (repo / CONTRACT / "spec.md").read_text() == SPEC + "Clearer.\n"


def test_looking_at_the_spec_in_an_editor_changes_nothing(repo: Path) -> None:
    task = Project.find(repo).open(reference=True)
    for name in (".spec.md.swp", "spec.md~", ".#spec.md"):
        write(repo, f"{CONTRACT}/{name}", "x")
    assert task.checkout_spec() == task.state().spec


def test_what_git_ignores_next_to_the_spec_stays_there(repo: Path) -> None:
    write(repo, f"{CONTRACT}/.gitignore", "draft.md\n")
    write(repo, f"{CONTRACT}/draft.md", "for myself\n")
    task = Project.find(repo).open(reference=True)
    task.give_contract(task.state().spec)
    assert (repo / CONTRACT / "draft.md").exists()


# -- clearing up after agents --------------------------------------------------------------


def test_clear_removes_what_is_there_and_never_what_a_link_leads_to(tmp_path: Path) -> None:
    outside = write(tmp_path / "outside", "keep/me", "x")
    place = tmp_path / "place"
    leaves: tuple[Callable[[], object], ...] = (
        *(place.exists, place.touch, lambda: os.mkfifo(place)),
        *(lambda: place.symlink_to(outside), lambda: place.symlink_to("nowhere")),
        lambda: (write(place, "a/b/c", "x") / "a" / "up").symlink_to(outside),
    )
    for leave in leaves:
        leave()
        clear(place)
        assert not os.path.lexists(place)
    clear(place / "below" / "nothing")
    assert names(outside) == ["keep/me"]


def test_clear_opens_what_an_agent_has_locked() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o777)
        if (child := os.fork()) == 0:
            try:
                if os.getuid() == 0:
                    os.setuid(65534)  # for root nothing is locked
                place, outside = write(Path(tmp, "a"), "b/c/d", ""), write(Path(tmp, "o"), "x", "")
                (place / "link").symlink_to(outside)
                for folder in (place / "b" / "c", place / "b", place, outside):
                    folder.chmod(0)
                clear(place)
                os._exit(place.exists() or outside.stat().st_mode & 0o777)
            finally:
                os._exit(1)
        assert os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 0


def test_clear_goes_as_deep_as_an_agent_can(tmp_path: Path) -> None:
    dig = "import os\nfor _ in range(5000):\n    os.mkdir('d')\n    os.chdir('d')\n"
    subprocess.run([sys.executable, "-c", dig], cwd=tmp_path, check=True)
    clear(tmp_path / "d")
    assert not (tmp_path / "d").exists()


def test_clear_says_so_when_something_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path, "bin/rm", "#!/bin/sh\necho it is busy >&2\nexit 1\n")
    (tmp_path / "bin" / "rm").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    with pytest.raises(OSError, match="cannot remove .*place: it is busy"):
        clear(tmp_path / "place")


# -- what must stay out of every box ---------------------------------------------------------


def test_a_box_must_not_see_a_task_by_any_path(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "in").symlink_to(state_home() / "x")
    (tmp_path / "out").symlink_to(repo)
    shown = (tmp_path, Path("/"), state_home(), state_home() / "x" / "toy", tmp_path / "in")
    assert all(map(exposes_tasks, shown))
    fine = (repo, Path("/usr"), tmp_path / "state" / "cheeseless2", tmp_path / "out")
    assert not any(map(exposes_tasks, fine))
    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert exposes_tasks(Path("~/.local")) and not exposes_tasks(Path("~/.local/share"))


def test_what_the_project_says_already_gives_nothing_away(repo: Path) -> None:
    write(repo, "README.md", "It prints `usage: toy [--all]` when it is lost.\n")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "docs")
    task = Project.find(repo).open(reference=True)
    asserts = ('c.out == "usage: toy [--all]"', 'c.name == "Grey Seal"')
    write(task.acceptance, "hidden/test_x.py", "".join(f"assert {a}\n" for a in asserts))
    _spec, acceptance = task.digests()
    says = "It prints `usage: toy [--all]`, for Grey Seal as well."
    assert task.gives_away(says, acceptance, task.state().baseline) == ["Grey Seal"]


def test_words_of_the_project_do_not_hide_a_value(repo: Path) -> None:
    """A complaint names five values. If those five are the project's, there may be a sixth. And a
    lock file has every short number somewhere, inside of a longer one."""
    words = [f"option_{number}" for number in range(9)]
    write(repo, "options.txt", "\n".join(words))
    write(repo, "a.lock", "sha256:0f1e3141592653c\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "options")
    task = Project.find(repo).open(reference=True)
    write(task.acceptance, "hidden/test_x.py", f"A, B = {words}, ['Grey Seal', 31415926]\n")
    found = (task.digests()[1], task.state().baseline)
    says = " ".join(words)
    assert task.gives_away(says, *found) == []
    assert task.gives_away(f"{says} Grey Seal", *found) == ["Grey Seal"]
    assert task.gives_away("It is 31415926.", *found) == ["31415926"]


def test_what_a_test_makes_while_it_runs_is_a_hidden_value(repo: Path) -> None:
    task = Project.find(repo).open(reference=True)
    write(task.acceptance, "hidden/test_x.py", "A, B = 'Twin', 'Oaks'\n")
    tests, baseline = task.digests()[1], task.state().baseline
    assert task.gives_away("Twin Oaks are two words.", tests, baseline) == []
    task.trees.keep(f"inputs/{tests}", b"Twin Oaks\n")
    assert task.gives_away("Twin Oaks are two words.", tests, baseline) == ["Twin Oaks"]
    write(task.acceptance, "hidden/test_x.py", "A, B = 'Grey', 'Seal'\n")  # other tests by now
    assert task.gives_away("Twin Oaks are two words.", task.digests()[1], baseline) == []
