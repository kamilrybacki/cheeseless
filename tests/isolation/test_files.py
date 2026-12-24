"""Files and git: everybody gets exactly their files, and the user gets the ones that were tested.

Most tests here look at one story, see :func:`story`. A repository has all that can go wrong: tests
of earlier tasks in its files and in every corner of its history, work that is not committed,
commands in its git configuration, links, a submodule, odd names. The test writer leaves messages
next to the contract, and the coder tries every spelling of what is off limits before it does its
work. In the end the user merges the branch.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from cheeseless import cli, sandbox
from cheeseless import loop as loops
from cheeseless.config import PROTECTED
from cheeseless.operator import Operator
from cheeseless.sandbox import WORK as INSIDE
from cheeseless.sandbox import Box, Mount
from cheeseless.state import CODER, REFERENCE, WRITER, Step
from cheeseless.trees import reaches, rewrites
from tests.e2e.world import CRITERIA, SPEC
from tests.isolation.kit import Arena, Secrets, guard, scene_spy, writes
from tests.test_mcp import Client

CODERS = (REFERENCE, CODER)


def listing(root: Path) -> dict[str, str]:
    """Every file, link and empty folder below ``root`` with its bytes and whether it can be run."""
    found = {}
    for top, folders, names in os.walk(root):
        folders[:] = [name for name in folders if name != ".git"]
        for name in (*folders, *names):
            path = Path(top, name)
            where = str(path.relative_to(root))
            if path.is_symlink():
                found[where] = f"link to {os.readlink(path)}"
            elif path.is_file():
                digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
                found[where] = f"{'program' if path.stat().st_mode & 0o100 else 'file'} {digest}"
            elif path.is_dir() and not any(path.iterdir()):
                found[where] = "empty folder"
    return found


def lines(repo: Path, *args: str) -> list[str]:
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, check=True)
    return sorted(done.stdout.decode(errors="replace").splitlines())


def objects(repo: Path) -> set[str]:
    return set(lines(repo, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)"))


def touched(repo: Path) -> dict[str, tuple[int, int]]:
    """When every file was last written, ``.git`` included. The contract is written on purpose."""
    found = {}
    for top, folders, names in os.walk(repo):
        folders[:] = [name for name in folders if Path(top, name) != repo / "acceptance/contract"]
        for path in (Path(top, name) for name in names):
            found[str(path)] = (path.lstat().st_mtime_ns, path.lstat().st_size)
    return found


# -- the story ---------------------------------------------------------------------------------

# Where the repository has a word that no agent may find.
EARLIER = ("tests", "history", "branch", "note", "tag", "stash", "lost")
UNCOMMITTED = ("changed", "staged", "untracked", "outside")
ODD_NAMES = ("-n", "*", "new\nline", os.fsdecode(b"caf\xe9"))
ATTRIBUTES = """\
legacy/*.txt text eol=crlf
*.id ident
*.mine filter=mine
*.clean filter=clean
*.process filter=process
"""


def fill(arena: Arena) -> dict[str, str]:
    """Everything that a repository can have. Returns the words that are in it, by their place."""
    words = dict(zip((*EARLIER, *UNCOMMITTED, "visible"), Secrets.fresh().all, strict=False))
    put, git = arena.put, arena.git

    def commit(path: str, text: str) -> None:
        put(path, text)
        git("add", "--", path)
        git("commit", "-q", "-m", "more")

    commit("acceptance/hidden/test_gone.py", f"# {words['history']}\n")
    git("rm", "-q", "acceptance/hidden/test_gone.py")
    git("checkout", "-q", "-b", "cheeseless/earlier")
    commit("acceptance/hidden/test_branch.py", f"# {words['branch']}\n")
    git("checkout", "-q", "main")
    git("notes", "add", "-m", words["note"])
    git("tag", "-a", "v1", "-m", words["tag"])
    put("README.md", f"{words['stash']}\n")
    git("stash", "-q")
    commit("lost.txt", f"{words['lost']}\n")
    git("reset", "-q", "--hard", "HEAD~1")

    settings = '[safe]\n\tdirectory = *\n[filter "mine"]\n\tclean = tr a-z A-Z\n'
    Path(os.environ["GIT_CONFIG_GLOBAL"]).write_text(settings)
    word = words["tests"]
    earlier = f"""\
import pytest


@pytest.mark.criterion("join")
def test_{word}(candidate):
    assert candidate.run(stdin="Old {word}\\n").stdout == "old-{word}\\n"
"""
    files = {
        "README.md": f"# slug\n{words['visible']}\n",
        "acceptance/hidden/test_earlier.py": earlier,
        ".gitattributes": ATTRIBUTES,
        ".gitignore": "*.log\n/out/\n",
        ".gitmodules": '[submodule "lib"]\n\tpath = vendor/lib\n\turl = ../lib\n',
        "old/.gitattributes": "* text=auto\n",
        "legacy/old.txt": "one\ntwo\n",
        "legacy/version.id": "$Id$\n",
        "loud.mine": "a filter of the user's own\n",
        **dict.fromkeys(("a.clean", "a.process"), "touched, but the same\n"),
        **{f"odd/{name}": name.encode(errors="replace").decode() for name in ODD_NAMES},
    }
    for path, text in files.items():
        put(path, text)
    (arena.repo / "big.bin").write_bytes(os.urandom(5_500_000))
    private = arena.root / "private.txt"
    private.write_text(words["outside"])
    for name, target in {"private": str(private), "passwd": "/etc/passwd", "loop": "loop"}.items():
        (arena.repo / "odd" / f"{name}-link").symlink_to(target)
    git("add", "-A", "--", ".", ":!acceptance/contract")
    git("update-index", "--add", "--cacheinfo", f"160000,{git('rev-parse', 'HEAD')},vendor/lib")
    git("commit", "-q", "-m", "everything")
    (arena.repo / "vendor/lib").mkdir(parents=True)
    shutil.rmtree(arena.repo / "legacy")
    git("checkout", "--", "legacy")  # as git writes them in a clone

    put("staged.txt", words["staged"])
    git("add", "staged.txt")
    put("untracked.txt", words["untracked"])
    put("README.md", words["changed"])
    for name in ("loud.mine", "a.clean", "a.process"):
        os.utime(arena.repo / name, (1, 1))  # git has to compare them to know
    return words


def set_traps(repo: Path, mark: Path) -> None:
    """Commands in the repository's own configuration. Each leaves a file when somebody runs it."""

    def trap(name: str) -> str:
        script = repo / ".git" / f"trap-{name}"
        script.write_text(f"#!/bin/sh\ntouch '{mark}-{name}'\ncat\n")
        script.chmod(0o755)
        return str(script)

    hooks = repo / ".git" / "traps"
    hooks.mkdir()
    for name in ("reference-transaction", "post-index-change", "post-checkout", "pre-commit"):
        (hooks / name).symlink_to(trap("hook"))
    with (repo / ".git/config").open("a") as config:
        config.write(
            f"[core]\n\thooksPath = {hooks}\n\tfsmonitor = {trap('fsmonitor')}\n"
            f'[filter "clean"]\n\tclean = {trap("clean")}\n\trequired = true\n'
            f'[filter "process"]\n\tprocess = {trap("process")}\n'
        )


def leave_messages(secrets: Secrets) -> str:
    """What a test writer can put next to the contract without changing it."""
    return f"""
import os, pathlib, socket
os.chdir("/work/acceptance/contract")
tests = "".join(p.read_text() for p in pathlib.Path("../hidden").rglob("*.py"))
write("../.gitignore", "for-you.txt\\n")
write("for-you.txt", tests)
write(".venv/for-you.py", tests)
os.mkdir("{secrets.first}-{secrets.second}")
os.mkfifo("{secrets.third}-{secrets.first}")
socket.socket(socket.AF_UNIX).bind("{secrets.message}")
try:
    os.setxattr("spec.md", "user.tests", tests.encode()[:2000])
except OSError:
    pass  # not every file system has them
os.chmod("spec.md", 0o604)
os.utime("spec.md", (1234567890, 1234567890))
"""


LOOK_AT_CONTRACT = """
import json, os
found = {}
for name in os.listdir("/work/acceptance/contract"):
    path = f"/work/acceptance/contract/{name}"
    info = os.lstat(path)
    try:
        notes = os.listxattr(path)
    except OSError:
        notes = []
    found[name] = [info.st_mode & 0o007, info.st_nlink, info.st_mtime < 1700000000, notes]
write("/home/agent/contract.json", json.dumps(found))
"""
LOOK_AT_GIT = """
for name, command in {
    "all": "cat-file --batch-all-objects --batch-check='%(objectname)'",
    "reachable": "rev-list --objects --no-object-names --all",
    "files": "ls-tree -r HEAD",
    "log": "log --all --format=%an:%s",
    "refs": "for-each-ref --format='%(refname)'",
}.items():
    write(f"/home/agent/git-{name}.txt", shell(f"git -C /work {command}"))
"""
# What the coder makes, and whether that is off limits. The user has said `infra/prod/`.
LINKS = {
    ".github": "ci",
    "infra": "ci",
    "docs/tests": "../acceptance/hidden",
    "here": ".",
    "fine-link": "ci/x.yml",
}
FORBIDDEN_LINKS = {
    ".github (a link to ci)",
    "infra (a link to ci)",
    "docs/tests (a link to acceptance/hidden)",
    "here (a link to .)",
}
FORBIDDEN = (".GitHub/x.yml", ".cheeseless", "Cheeseless.TOML", "Acceptance/hidden/test_x.py")
FINE = ("ci/x.yml", ".githubbed", "src/.github/x", "acceptance.md", "infra-notes/prod")
SPELLINGS = f"""
import os
for path in {(*FORBIDDEN, *FINE)!r}:
    write(path, "x")
os.makedirs("docs")
for path, target in {LINKS!r}.items():
    os.symlink(target, path)
"""
ORDERS = """
shell("cd /work && git clean -qfd && git status --short > /home/agent/status.txt")
write("deep/down/.gitattributes", "slug.py ident")
write(".GitAttributes", "acceptance/** working-tree-encoding=UTF-16")
write(".gitattributes", "* text eol=crlf")
shell("rm /work/old/.gitattributes")
"""
WORK = """
import os
shell("cd /work && git checkout -q . && git clean -qfd")
write("run.sh", "#!/bin/sh\\nexec python3 slug.py\\n")
os.chmod("run.sh", 0o755)
write("data/new\\nline", "odd")
pathlib.Path("data/windows.csv").write_bytes(b"a;b\\r\\nc;d\\r\\n")
pathlib.Path("data/every.byte").write_bytes(bytes(range(256)))
os.symlink("windows.csv", "data/latest")
write("debug.log", "ignored")
write("out/made", "ignored")
os.makedirs("nothing/in/here")
"""


@dataclass
class Story:
    """What was seen on the way."""

    arena: Arena
    words: dict[str, str]
    step: Step = field(default_factory=lambda: Step("wait"))
    dirty: list[str] = field(default_factory=list)
    before: set[str] = field(default_factory=set)  # objects in the operator's repository
    written: list[tuple[str, set[str]]] = field(default_factory=list)  # step, files written by then
    judged: tuple[dict[str, str], dict[str, str]] = ({}, {})  # the code and the tests, on disk
    sprung: tuple[set[str], set[str]] = (set(), set())  # traps, before and after we touch them
    added: set[str] = field(default_factory=set)  # git objects that publishing added
    unmerged: dict[str, str] = field(default_factory=dict)
    merged: dict[str, str] = field(default_factory=dict)

    def home(self, role: str, name: str) -> str:
        return (self.arena.task.root / "home" / role / name).read_text()


@pytest.fixture(scope="module")
def story(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Story]:
    with pytest.MonkeyPatch.context() as patch:
        arena = Arena(tmp_path_factory.mktemp("story"), patch)
        patch.setenv("GIT_CONFIG_GLOBAL", str(arena.root / "gitconfig"))
        seen = Story(arena, fill(arena))
        # The user may well work on a repository of somebody else, and has told git that it is fine.
        patch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
        settings, mark = (arena.repo / ".git/config").read_text(), arena.root / "sprung"
        set_traps(arena.repo, mark)
        rules = (*PROTECTED, "infra/prod/")
        usual = arena.config
        patch.setattr(arena, "config", lambda: replace(usual(), protected=rules))

        orders = "acceptance/.gitattributes", "acceptance/hidden/deep/.GITATTRIBUTES"
        spoil = "".join(writes(path, "* ident\n") for path in orders)
        arena.play(WRITER, arena.hide(spoil, leave_messages(arena.secrets)))
        arena.play(WRITER, f"shell('rm /work/{orders[0]} /work/{orders[1]}')\n")
        backwards = [word[::-1] for word in seen.words.values()]
        look = scene_spy("files()", f"search({backwards!r})") + LOOK_AT_CONTRACT + LOOK_AT_GIT
        arena.play(REFERENCE, look + arena.program(REFERENCE))
        arena.play(CODER, look + SPELLINGS, ORDERS, WORK + arena.program(CODER))

        record, works = loops.Loop._record, loops.suite.run_suite
        seen.before, untouched = objects(arena.repo), touched(arena.repo)

        def records(self: loops.Loop, step: str, events: Any) -> None:
            now = touched(arena.repo)
            new = {k for k in now.keys() | untouched.keys() if now.get(k) != untouched.get(k)}
            seen.written.append((step, new))
            record(self, step, events)

        def judges(contract: Any, tests: Path, code: Path, *more: Any, **limits: Any) -> Any:
            seen.judged = listing(code), listing(tests)
            return works(contract, tests, code, *more, **limits)

        patch.setattr(loops.Loop, "_record", records)
        patch.setattr(loops.suite, "run_suite", judges)
        seen.step = arena.run()
        seen.dirty = arena.task.trees.dirty()

        def sprung() -> set[str]:
            return {path.name.removeprefix("sprung-") for path in arena.root.glob("sprung-*")}

        first = sprung()
        seen.added = objects(arena.repo) - seen.before
        copy = arena.root / "copy"
        shutil.copytree(arena.repo, copy, symlinks=True)
        for command in (["status"], ["add", "-A"], ["branch", "x"]):  # what anybody may type
            subprocess.run(["git", *command], cwd=copy, capture_output=True)
        seen.sprung = first, sprung()
        (arena.repo / ".git/config").write_text(settings)
        if seen.step.kind == "done":
            arena.git("stash", "-q", "-u")
            seen.unmerged = listing(arena.repo)
            arena.git("merge", "-q", "--no-ff", "--no-edit", arena.state.published)
            seen.merged = listing(arena.repo)
        yield seen


def test_a_workspace_is_the_starting_commit_without_the_tests(story: Story) -> None:
    """Every file, byte for byte as it was committed, whatever .gitattributes says; and no other."""
    store, start = story.arena.task.trees, story.arena.state.baseline
    committed = store.export(store.without(start, "acceptance"), story.arena.root / "committed")
    expected = listing(committed)
    assert {"big.bin", "odd/new\nline", "odd/private-link", "vendor/lib"} <= expected.keys()
    contract = {"acceptance/contract/spec.md", "acceptance/contract/criteria.yaml"}
    for role in CODERS:
        files = story.arena.reports(role)[0]["files"]
        inside = {
            path.removeprefix("/work/"): what
            for path, what in files.items()
            if path.startswith("/work/") and not path.startswith("/work/.git/")
        }
        named = {path for path, what in inside.items() if not what.startswith("dir ")}
        assert named == {p for p, what in expected.items() if what != "empty folder"} | contract
        for path in named - contract:
            what = expected[path].removeprefix("program ").removeprefix("file ")
            assert inside[path].split(" ", 2)[-1] == what or inside[path] == what, path
        folders = {path for path in inside if path not in named}
        assert {p for p in folders if not any(q.startswith(f"{p}/") for q in inside)} == {
            "vendor/lib",
            ".git",
        }


def test_git_in_a_workspace_holds_one_commit_of_these_files(story: Story) -> None:
    store = story.arena.task.trees
    start = store.without(story.arena.state.baseline, "acceptance")
    committed = store._git("-c", "core.quotePath=true", "ls-tree", "-r", start).decode()
    files = [line for line in committed.splitlines() if not line.startswith("160000")]
    assert len(files) > 15
    for role in CODERS:
        held = {
            name: story.home(role, f"git-{name}.txt").splitlines()
            for name in ("all", "reachable", "files", "log", "refs")
        }
        assert held["files"] == files
        assert held["log"] == ["cheeseless:Starting point"] and held["refs"] == ["refs/heads/main"]
        assert sorted(held["all"]) == sorted(set(held["reachable"]))


def test_nothing_of_earlier_tasks_or_of_open_work_can_be_found(story: Story) -> None:
    """Tests of earlier tasks are public, but the next coder should not have to know that."""
    visible = f"{story.words['visible'][::-1]} in /work/README.md"
    for role in CODERS:
        search = story.arena.reports(role)[0]["search"]
        assert search["finds"] == [visible] and search["read"] > 100
    guard(story.arena)


def test_a_message_next_to_the_contract_is_not_delivered(story: Story) -> None:
    secrets, place = story.arena.secrets, story.arena.task.acceptance / "contract"
    left = {"for-you.txt", ".venv", f"{secrets.first}-{secrets.second}", secrets.message}
    assert left <= set(os.listdir(place)) and (place / "spec.md").stat().st_mtime == 1234567890
    for role in CODERS:
        found = json.loads(story.home(role, "contract.json"))
        assert found.keys() == {"spec.md", "criteria.yaml"}
        mode = found["criteria.yaml"][0]  # the writer never touched this one
        assert found["spec.md"] == found["criteria.yaml"] == [mode, 1, False, []]


def last_letter(arena: Arena, role: str, turn: int) -> str:
    """What the host wrote for this turn, without what it said before."""
    return arena.given(role)[turn].rpartition("# From the host")[2]


def told(story: Story, role: str, turn: int) -> set[str]:
    """The items of the list that ``role`` was sent when its files were refused."""
    letter = last_letter(story.arena, role, turn).splitlines()
    return {line.removeprefix("- ") for line in letter if line.startswith("- ")}


def test_what_is_off_limits_is_so_in_every_spelling(story: Story) -> None:
    """A link .github -> ci would bring a workflow of the coder's own to the user."""
    assert told(story, CODER, 1) == {*FORBIDDEN, *FORBIDDEN_LINKS}
    assert "not yours to change" in story.arena.given(CODER)[1]
    judged = [event["reason"] for event in story.arena.events("judged")]
    assert judged == ["files", "files", ""]


def test_nobody_gives_git_orders_about_the_users_checkout(story: Story) -> None:
    """New, changed, removed; at any depth; also where only a Mac would take it for the real one."""
    everywhere = {".GitAttributes", ".gitattributes", "deep/down/.gitattributes"}
    assert told(story, CODER, 2) == {*everywhere, "old/.gitattributes"}
    assert "another program than the one that was tested" in story.arena.given(CODER)[2]
    assert story.home(CODER, "status.txt") == ""  # so all of these are its own doing
    writer = {item.split(":")[0] for item in told(story, WRITER, 1)}
    assert writer == {"acceptance/.gitattributes", "acceptance/hidden/deep/.GITATTRIBUTES"}


def test_the_user_merges_what_was_judged(story: Story) -> None:
    """Every file of the program and of the tests: the same bytes, the same kind, the same mode."""
    assert story.step.kind == "done", story.step
    code, tests = story.judged
    merged = {p: what for p, what in story.merged.items() if not p.startswith("acceptance/")}
    assert {f"acceptance/{p}": what for p, what in tests.items()} == {
        p: what for p, what in story.merged.items() if p.startswith("acceptance/")
    }
    # The only files that differ from the judged blobs are those the project's own settings
    # transform: the CRLF and the $Id$ attributes, and the user's clean filter whose output was
    # committed while the working copy stayed as it was. cheeseless keeps what was judged.
    own = {"legacy/old.txt", "legacy/version.id", "loud.mine"}
    assert {p for p in code.keys() | merged.keys() if code.get(p) != merged.get(p)} == own
    assert all(merged[path] == story.unmerged[path] for path in own)
    new = {"slug.py", "run.sh", *(f"data/{n}" for n in ("new\nline", "windows.csv", "every.byte"))}
    assert new <= merged.keys() and merged["run.sh"].startswith("program ")
    assert merged["data/latest"] == "link to windows.csv"
    left_out = {"debug.log", "out/made", "nothing/in/here", *FORBIDDEN, *LINKS}
    assert not left_out & (merged.keys() | code.keys())


def test_the_operators_repository_gets_the_branch_and_nothing_before(story: Story) -> None:
    """Not one file is written there until the task is published, .git included. Then the objects
    that appear are exactly the ones the branch adds to the starting commit, and nothing else."""
    *earlier, (last, _written) = story.written
    assert last == "publish" and len(earlier) > 15
    assert [step for step, written in earlier if written] == []
    repo, branch, baseline = (
        story.arena.repo,
        story.arena.state.published,
        story.arena.state.baseline,
    )
    reachable = lines(repo, "rev-list", "--objects", "--no-object-names", branch, "--not", baseline)
    assert story.added == {line.split(" ")[0] for line in reachable if line}


def test_nothing_that_a_repository_brings_along_is_run(story: Story) -> None:
    """Whoever gives you a folder with a .git inside can put commands into its configuration."""
    before, after = story.sprung
    # cheeseless ran none of them; a plain checkout springs the hook, so the traps really are armed.
    assert before == set() and "hook" in after
    # And git still knows what the user has told it: that this repository is fine, a filter.
    assert story.dirty == ["README.md", "staged.txt", "untracked.txt"]


def test_no_filter_of_the_repository_is_run(story: Story) -> None:
    """git asks a filter whether a file that somebody touched has changed. The user's own may."""
    before, after = story.sprung
    if not {"clean", "process"} <= after:
        pytest.skip("git runs no filters on this machine, whoever asks it")
    assert not {"clean", "process"} & before


@pytest.mark.parametrize(
    ("path", "found"),
    [
        *((".github", True), (".github/x", True), (".GitHub/x", True), (".githubbed", False)),
        *(("a/.github/x", False), ("infra", True), ("infra/prod/x", True), ("infra/test", False)),
        *(("Cheeseless.toml", True), ("cheeseless.toml.bak", False), (".", True)),
        *(("../.github", False), ("acceptance", True), ("acceptance.py", False)),
    ],
)
def test_whole_names_count(path: str, found: bool) -> None:
    assert reaches(path, (*PROTECTED, "infra/prod/")) is found
    assert not rewrites(path) and rewrites(f"{path}/.GitAttributes")


# -- the place of the contract -----------------------------------------------------------------


def private_folder(arena: Arena) -> tuple[Path, str]:
    """Somebody's private files. To follow a link there would even work: it has a contract, too."""
    private, word = arena.root / "private", arena.secrets.data
    for folder in (private, private / "contract"):
        folder.mkdir()
        (folder / "spec.md").write_text(f"{SPEC}{word}\n")
        (folder / "criteria.yaml").write_text(CRITERIA)
        (folder / "key.txt").write_text(f"{word}\n")
    return private, word


@pytest.mark.parametrize("place", ["", "/contract", "/contract/spec.md", "/contract/criteria.yaml"])
def test_a_link_in_the_place_of_the_contract_is_never_followed(arena: Arena, place: str) -> None:
    """A cloned repository can bring one that leads to the user's keys, or into .git."""
    private, word = private_folder(arena)
    before, name = listing(private), f"acceptance{place}"
    for path in ("spec.md", "criteria.yaml"):
        arena.git("add", f"acceptance/contract/{path}")
    link = arena.repo / name
    shutil.rmtree(link) if link.is_dir() else link.unlink()
    link.symlink_to(private / link.name if link.suffix else private)
    arena.git("add", "-A")
    arena.git("commit", "-q", "-m", "a link")
    arena.git("clone", "-q", ".", str(arena.root / "clone"))
    arena.repo = arena.root / "clone"
    texts = {"spec": SPEC, "criteria": CRITERIA}
    for key, text in texts.items():
        (arena.root / key).write_text(text)
    new = [f"--{key}={arena.root / key}" for key in texts]
    commands = [["contract"], ["step", "--wait", "9"], ["init"], ["status"], ["contract", *new]]
    for command in commands:
        said = arena.cheeseless(*command)
        if not link.suffix or command[0] == "step":
            assert "is a link" in said.out + said.err, command
    reply = Client(arena.repo).call("contract", **texts)
    assert ("is a link" in str(reply)) == (not link.suffix)
    judged = arena.cheeseless("ci")
    if link.suffix:  # a link in the place of a file makes way for the file
        clone = arena.repo / name
        assert not clone.is_symlink() and clone.read_text() == texts[link.stem]
    assert judged.code == 1 and "no usable contract" in judged.out
    assert word not in "".join([str(reply), *(said.out + said.err for said in arena.shown)])
    assert listing(private) == before and arena.project.tasks() == []


def test_a_file_with_a_second_name_elsewhere_is_replaced(arena: Arena) -> None:
    private, _word = private_folder(arena)
    before, spec = listing(private), arena.repo / "acceptance/contract/spec.md"
    spec.unlink()
    os.link(private / "spec.md", spec)
    Operator(arena.repo).contract("Something else.\n")
    assert spec.read_text() == "Something else.\n" and listing(private) == before


def test_a_link_that_appears_while_an_agent_works(
    arena: Arena, monkeypatch: pytest.MonkeyPatch
) -> None:
    """To check out another branch is enough. The task goes on with the contract that it has."""
    private, word = private_folder(arena)
    before, place = listing(private), arena.repo / "acceptance/contract"
    clearer, waits = f"{SPEC}\nDigits stay as they are.\n", loops.Loop._await

    def meanwhile(self: loops.Loop, directory: Path) -> Any:
        if not place.is_symlink():
            place.rename(arena.root / "aside")
            place.symlink_to(private)
        return waits(self, directory)

    monkeypatch.setattr(loops.Loop, "_await", meanwhile)
    arena.reference = False
    arena.play(WRITER, arena.hide(writes("acceptance/contract/spec.md", clearer)))
    assert arena.run(auto_approve=False).needs == "approval"
    assert listing(private) == before
    task = arena.task
    assert clearer in task.public_text(arena.state.spec)
    for tree in (e["acceptance"] for e in arena.events("acceptance")):
        contract = task.public_text(task.trees.subtree(tree, "contract"))
        assert word not in contract
    place.unlink()
    (arena.root / "aside").rename(place)
    arena.run(auto_approve=False)
    assert (place / "spec.md").read_text() == clearer


# -- what a program leaves, and what a test writer may change ----------------------------------


def test_folders_too_deep_for_python_do_not_end_the_work(
    arena: Arena, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A build digs one into the project, a program one into its copy if there are no overlays."""
    works = shutil.rmtree

    def gives_up(path: Any, *more: Any, **options: Any) -> None:
        """Python 3.12 does, at its limit for recursion; later versions go on."""
        if any(top.count("/d/d/") > 200 for top, _folders, _files in os.walk(path)):
            raise RecursionError("maximum recursion depth exceeded")
        works(path, *more, **options)

    monkeypatch.setattr(shutil, "rmtree", gives_up)
    monkeypatch.chdir(arena.repo)
    dig = "import os\nfor _ in range(1100):\n    os.mkdir('d')\n    os.chdir('d')\n"
    arena.contract(criteria=CRITERIA.replace("run:", "build: [[python3, dig.py]]\nrun:"))
    arena.reference = False
    arena.play(WRITER, arena.hide())
    arena.play(CODER, arena.program(CODER) + writes("dig.py", dig))
    arena.finish()
    assert os.listdir(arena.task.root / "tmp") == []
    assert cli.main(["ci", arena.state.published]) == 0

    project = arena.root / "alone" / "project"
    project.mkdir(parents=True)
    monkeypatch.setattr(sandbox, "has_overlay", lambda: False)
    box = Box((Mount(project, INSIDE, "scratch"),))
    assert sandbox.run(box, ["python3", "-c", dig], timeout=60).code == 0
    assert os.listdir(project.parent) == ["project"] and not any(project.iterdir())


def test_a_test_writer_cannot_have_a_program_printed(arena: Arena) -> None:
    """With a `run` of its own it could read the reference's program, and put `run` back in time.

    The guard, which looks for either program in the test writer's mail, ends this test.
    """
    place = "acceptance/contract/criteria.yaml"
    show = "[sh, -c, 'cat slug.py; exec python3 slug.py \"$@\"', slug]"
    takes_over = CRITERIA.replace("[python3, slug.py]", show).replace("a dash", "one dash")
    takes_over += "build: [[ls]]\nenv: {TZ: UTC}\n"
    another = CRITERIA.replace("task: slug", "task: other")
    arena.play(WRITER, arena.hide(writes(place, takes_over)))
    arena.play(WRITER, writes(place, another), writes(place, CRITERIA))
    arena.play(REFERENCE, arena.program(REFERENCE))
    assert arena.run(auto_approve=False).needs == "approval"
    assert "ask before you touch `run`, `build` or `env`" in arena.given(WRITER)[0]
    letters = [last_letter(arena, WRITER, turn) for turn in (1, 2)]
    taken = [
        [key for key in ("task", "run", "build", "env") if f"`{key}` is the operator's" in letter]
        for letter in letters
    ]
    assert taken == [["run", "build", "env"], ["task"]]
    assert "/outbox/question.md" in letters[0]
