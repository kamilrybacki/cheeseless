"""The guard and the auditor find what they are there for. Otherwise their silence means nothing."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from cheeseless.state import CODER, REFERENCE, WRITER
from tests.isolation.kit import GOOD, Arena, Said, audit, guard, scene_spy


@pytest.fixture(scope="module")
def finished(tmp_path_factory: pytest.TempPathFactory) -> Arena:
    patch = pytest.MonkeyPatch()
    arena = Arena(tmp_path_factory.mktemp("finished"), patch)
    arena.limits["coder_turns"] = 1
    arena.honest()
    arena.scenes.joinpath(CODER, "1.py").write_text(arena.program(CODER, "print('wrong')"))
    assert arena.run().needs == "limit"  # nothing is published, so everything is still secret
    guard(arena)
    audit(arena.task)
    return arena


PLACES = {
    "a file of the coder": "work/coder/note.txt",
    "a file with another name": "work/reference/{word}.txt",
    "the coder's HOME": "home/coder/.cache/deep/down.bin",
    "a letter": "outbox/coder/question.md",
    "the contract as the coder sees it": "contract/coder/.venv/x",
    "a prompt": "turns/0003-coder/prompt.md",
}


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("kind", ["test", "first", "comment", "folder"])
def test_the_guard_finds_a_planted_secret(finished: Arena, place: str, kind: str) -> None:
    word = finished.secrets.words[kind]
    path = finished.task.root / PLACES[place].format(word=word)
    before = path.read_bytes() if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((before or b"") + b"\0...." + word.upper().encode() + b"....")
    try:
        with pytest.raises(AssertionError, match=f"'{kind}' is in"):
            guard(finished)
    finally:
        path.unlink() if before is None else path.write_bytes(before)
    guard(finished)


@pytest.mark.parametrize(
    ("author", "place"),
    [
        (REFERENCE, "work/coder/copied.py"),
        (REFERENCE, "home/test-writer/seen.txt"),
        (REFERENCE, "turns/0001-test-writer/prompt.md"),
        (CODER, "work/reference/copied.py"),
        (CODER, "acceptance/hidden/copied.py"),
        (CODER, "contract/reference/x"),
    ],
)
def test_the_guard_knows_whose_program_it_is(finished: Arena, author: str, place: str) -> None:
    path = finished.task.root / place
    before = path.read_bytes() if path.exists() else None
    path.write_bytes((before or b"") + finished.marks[author].encode())
    try:
        with pytest.raises(AssertionError, match=f"the {author}'s program"):
            guard(finished)
    finally:
        path.unlink() if before is None else path.write_bytes(before)


def test_the_guard_looks_into_git_and_at_the_operators_screen(finished: Arena) -> None:
    word = finished.secrets.data
    for repository in (finished.repo, finished.task.root / "work" / CODER):
        hidden = ["git", "hash-object", "-w", "--stdin"]
        done = subprocess.run(
            hidden, cwd=repository, input=f"x {word} y".encode(), capture_output=True, check=True
        )
        with pytest.raises(AssertionError, match="the objects of"):
            guard(finished)
        name = done.stdout.decode().strip()
        (repository / ".git" / "objects" / name[:2] / name[2:]).unlink()
    finished.shown.append(Said(0, f"look at {word}", ""))
    with pytest.raises(AssertionError, match="a reply to the operator"):
        guard(finished)
    finished.shown.pop()
    guard(finished)


BROKEN = {
    "a coder before the approval": ("locked", None),
    "approved by nobody": ("locked", {"by": ""}),
    "other tests are approved": ("locked", {"acceptance": "0" * 40}),
    "nobody checked them": ("checked", {"problems": ["x"]}),
    "the reference fails them": ("crosschecked", {"failed": ["x"]}),
    "judged by other tests": ("judged", {"acceptance": "0" * 40}),
    "other code is judged": ("judged", {"tree": "0" * 40}),
    "passed with a failure": ("judged", {"failed": ["join"], "passed": True}),
    "passed out of time": ("judged", {"late": 2, "passed": True}),
}


@pytest.mark.parametrize("wrong", BROKEN)
def test_the_auditor_finds_what_breaks_a_rule(
    finished: Arena, wrong: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    kind, change = BROKEN[wrong]
    lines = list(finished.task.journal.lines())
    for line in lines:
        line["events"] = [
            {**e, **(change or {})} if e["type"] == kind else e
            for e in line["events"]
            if change is not None or e["type"] != kind
        ]
    task = finished.task
    monkeypatch.setattr(task.journal, "lines", lambda: iter(lines))
    with pytest.raises(AssertionError, match="journal line"):
        audit(task)


def test_the_auditor_compares_the_branch(arena: Arena) -> None:
    arena.honest()
    arena.finish()
    audit(arena.task)
    branch = arena.state.published
    arena.git("checkout", "-q", "-f", branch)
    arena.put("slug.py", GOOD + "# one more line\n")
    arena.git("commit", "-q", "-a", "--amend", "--no-edit")
    with pytest.raises(AssertionError, match="not the judged code"):
        audit(arena.task)
    arena.git("checkout", "-q", "main")
    arena.git("branch", "-f", branch, "HEAD@{2}")


def test_the_spy_finds_what_is_there(arena: Arena) -> None:
    """In the test writer's box, where the secrets belong."""
    words = arena.secrets.backwards
    arena.play(WRITER, arena.hide(scene_spy("look()", f"search({words!r})")))
    arena.play(REFERENCE, "sys.exit('enough')")
    arena.limits["retries"] = 1
    arena.run()
    [report] = arena.reports(WRITER)
    finds = "\n".join(report["search"]["finds"])
    for word in words:  # a report names its finds backwards, so that it is none itself
        assert f"{word} in /work/acceptance/hidden/" in finds or f"{word} in the name" in finds
    assert report["search"]["read"] > 100
    assert f"{arena.secrets.folder[::-1]} in the name of a file" in finds
    assert any(Path(p).name == f"{arena.secrets.helper}.py" for p in report["look"]["files"])
