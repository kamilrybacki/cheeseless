"""Snapshots of directories that agents control, and publishing without disturbing anybody.

Real git throughout. Whatever an agent leaves in its workspace must give a tree: never a command
run on this machine, never a file from outside, never a run that hangs or stops.
"""

from __future__ import annotations

import hashlib
import os
import random
import signal
import socket
import stat
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from cheeseless.trees import ACCEPTANCE, GitError, Trees, find_repository

Files = Mapping[str, str | bytes]


@pytest.fixture(autouse=True)
def _nobody(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An operator without any personal git settings."""
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home" / ".config"))
    (tmp_path / "home").mkdir()


def git(cwd: Path, *args: str) -> str:
    """What the operator would type."""
    who = ("-c", "user.name=Olga", "-c", "user.email=olga@example.org", "-c", "gc.auto=0")
    done = subprocess.run(["git", *who, *args], cwd=cwd, capture_output=True, check=False)
    assert done.returncode == 0, done.stderr.decode()
    return done.stdout.decode(errors="replace").strip()


def write(root: Path, files: Files) -> Path:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)
    return root


def read(root: Path) -> dict[bytes, bytes]:
    """Every regular file below ``root``, except those of git."""
    found = {}
    for folder, names, files in os.walk(os.fsencode(root)):
        names[:] = [n for n in names if n != b".git"]
        for name in files:
            path = os.path.join(folder, name)
            if stat.S_ISREG(os.lstat(path).st_mode):
                with open(path, "rb") as handle:
                    found[os.path.relpath(path, os.fsencode(root))] = handle.read()
    return found


def make_repo(root: Path, files: Files | None = None, *init: str) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main", *init)
    write(root, files or {"src/app.py": "print('hi')\n", "README.md": "# app\n"})
    git(root, "add", "-A", "-f")
    git(root, "commit", "-q", "-m", "start")
    return root


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo")


@pytest.fixture
def trees(repo: Path, tmp_path: Path) -> Trees:
    return Trees(repo, tmp_path / "task")


@pytest.fixture
def work(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


@contextmanager
def within(seconds: int) -> Iterator[None]:
    """Fail instead of hanging."""

    def give_up(*_: object) -> None:
        raise TimeoutError(f"still running after {seconds} s")

    old = signal.signal(signal.SIGALRM, give_up)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


# -- a snapshot is what is on disk ---------------------------------------------------------


def test_the_bytes_survive_whatever_gitattributes_asks_for(trees: Trees, work: Path) -> None:
    files: Files = {
        ".gitattributes": (
            "*.txt text eol=crlf\n*.id ident\n*.u16 working-tree-encoding=UTF-16\n"
            "*.bad working-tree-encoding=NO-SUCH\n*.x filter=missing\n"
            "[attr]all text=auto ident\n* all\n"
        ),
        "crlf.txt": b"a\r\nb\r\n",
        "lf.txt": b"a\nb\n",
        "k.id": b"$Id$\n",
        "wide.u16": "zażółć".encode("utf-16"),
        "not-wide.u16": b"abc",
        "x.bad": b"abc",
        "x.x": b"abc",
        "bytes": bytes(range(256)),
        "empty": b"",
    }
    write(work, files)
    tree = trees.snapshot(work)
    assert trees.files(tree) == {n.decode(): content for n, content in read(work).items()}
    copy = trees.export(tree, work.with_name("copy"))
    assert read(copy) == read(work)
    assert trees.snapshot(copy) == tree


ODD_NAMES = (
    *(b"new\nline", b'quo"te', b"tab\t", b" lead", b"trail ", b"back\\slash", b"*", b"-n", b"~"),
    *(b":(top)x", b":!x", b"[a]", b"caf\xe9.txt", b"\xff\xfe", "zażółć 🧀.py".encode()),
)


def test_any_file_name_survives(trees: Trees, work: Path) -> None:
    root = os.fsencode(work)
    for name in ODD_NAMES:
        folder = os.path.join(root, b"in " + name)
        os.mkdir(folder)
        for path in (os.path.join(root, name), os.path.join(folder, name)):
            with open(path, "wb") as handle:
                handle.write(name)
    tree = trees.snapshot(work)
    assert trees.snapshot(work, tree) == tree  # also as names that were there before
    assert read(trees.export(tree, work.with_name("copy"))) == read(work)
    assert len(trees.files(tree)) == len(read(work)) == 2 * len(ODD_NAMES)


def test_odd_names_can_be_shown_to_anybody(trees: Trees, work: Path) -> None:
    """Names end up in prompts and in the journal, where half a character would stop the task."""
    os.symlink("x", os.path.join(os.fsencode(work), b"link\xff"))
    with open(os.path.join(os.fsencode(work), b"file\xff"), "wb"):
        pass
    tree = trees.snapshot(work)
    names = [*trees.files(tree), *trees.odd_entries(tree), *trees.changed(trees.empty, tree)]
    for text in (*names, trees.diff(trees.empty, tree)):
        text.encode()
    assert names == ["file\\xff", "link\\xff", "file\\xff", "link\\xff"]


def test_names_that_git_refuses_are_left_out(trees: Trees, work: Path) -> None:
    write(work, {"git~1": "x", "a/git~1/config": "x", "a/ok": "x", "ok": "x"})
    assert set(trees.files(trees.snapshot(work))) == {"a/ok", "ok"}


def test_nothing_gives_the_empty_tree(trees: Trees, work: Path) -> None:
    assert trees.snapshot(work) == trees.empty
    (work / "empty" / "folder").mkdir(parents=True)
    assert trees.snapshot(work) == trees.snapshot(work, skip="empty") == trees.empty
    assert trees.files(trees.empty) == {}
    assert read(trees.export(trees.empty, work.with_name("copy"))) == {}


def test_executable_bits_and_links_survive(trees: Trees, work: Path) -> None:
    write(work, {"run": "#!/bin/sh\n", "plain": "x"})
    (work / "run").chmod(0o755)
    (work / "link").symlink_to("plain")
    tree = trees.snapshot(work)
    copy = trees.export(tree, work.with_name("copy"))
    assert (copy / "run").stat().st_mode & 0o100 and not (copy / "plain").stat().st_mode & 0o100
    assert os.readlink(copy / "link") == "plain"
    assert trees.odd_entries(tree) == ["link"]
    (work / "plain").chmod(0o755)
    assert trees.changed(tree, trees.snapshot(work)) == ["plain"]


@pytest.mark.parametrize("seed", range(3))
def test_random_directories_make_the_round_trip(trees: Trees, work: Path, seed: int) -> None:
    dice = random.Random(seed)
    for _ in range(60):
        above = [dice.choice(ODD_NAMES) + b"d" for _ in range(dice.randrange(4))]
        folder = os.path.join(os.fsencode(work), *above)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, dice.choice(ODD_NAMES))
        with open(path, "wb") as handle:
            handle.write(dice.randbytes(dice.randrange(200)) + dice.choice([b"", b"\r\n", b"\n"]))
        os.chmod(path, dice.choice([0o644, 0o755]))
    tree = trees.snapshot(work)
    copy = trees.export(tree, work.with_name("copy"))
    assert read(copy) == read(work)
    assert trees.snapshot(copy, dice.choice(["", tree])) == tree


def test_twenty_thousand_files(trees: Trees, work: Path) -> None:
    for number in range(200):
        folder = work / f"d{number}"
        folder.mkdir()
        for name in range(100):
            (folder / f"f{name}").write_text("same")
    with within(30):
        tree = trees.snapshot(work)
        assert trees.snapshot(work, tree) == tree
    assert len(trees.changed(trees.empty, tree)) == 20_000


# -- what does not count -------------------------------------------------------------------


def test_ignore_rules(trees: Trees, work: Path) -> None:
    files = (".gitignore", "a.log", "keep.log", "build/out", "src/build/in", ".venv/bin/python")
    write(work, dict.fromkeys(files, "x"))
    write(work, {"src/__pycache__/m.pyc": "x", "node_modules/x/index.js": "x"})
    write(work, {".gitignore": "*.log\n/build/\n!keep.log\n"})
    assert set(trees.files(trees.snapshot(work))) == {".gitignore", "keep.log", "src/build/in"}


def test_what_was_there_at_the_start_stays_although_a_rule_ignores_it(
    trees: Trees, work: Path
) -> None:
    write(work, {"dist/app.js": "old", "dist/gone.js": "x", "dist/same.js": "x", "a": "x"})
    start = trees.snapshot(work)
    write(work, {".gitignore": "dist/\n", "dist/app.js": "new", "dist/made.js": "x"})
    (work / "dist" / "gone.js").unlink()
    files = trees.files(trees.snapshot(work, start))
    assert files.keys() == {".gitignore", "a", "dist/app.js", "dist/same.js"}
    assert files["dist/app.js"] == b"new"


def test_skip_leaves_out_one_name_at_the_top(trees: Trees, work: Path) -> None:
    write(work, {"acceptance/hidden/t.py": "x", "src/acceptance/x": "x", "acceptance.md": "x"})
    start = trees.snapshot(work)
    git(work / "acceptance" / "hidden", "init", "-q")
    for base in ("", start):  # also when the starting point had it
        tree = trees.snapshot(work, base, skip="acceptance")
        assert set(trees.files(tree)) == {"src/acceptance/x", "acceptance.md"}
        assert trees.nested(tree) == []


def test_pipes_and_sockets_do_not_count(trees: Trees, work: Path) -> None:
    write(work, {"a": "x", "sub/b": "x", "was-a-file": "x"})
    start = trees.snapshot(work)
    (work / "was-a-file").unlink()
    for name in ("pipe", "was-a-file", ".gitignore", ".gitattributes", "sub/.gitignore"):
        os.mkfifo(work / name)
    with tempfile.TemporaryDirectory() as short, socket.socket(socket.AF_UNIX) as server:
        server.bind(f"{short}/socket")  # the path of a socket has to be short
        os.rename(f"{short}/socket", work / "socket")
        with within(20):
            assert set(trees.files(trees.snapshot(work, start))) == {"a", "sub/b"}


def test_a_file_a_folder_and_a_link_can_change_places(trees: Trees, work: Path) -> None:
    write(work, {"a": "file", "b/c": "folder", "d/e": "folder"})
    start = trees.snapshot(work)
    for path in ("a", "b/c", "d/e"):
        (work / path).unlink()
    for path in ("b", "d"):
        (work / path).rmdir()
    write(work, {"a/x": "folder now", "b": "file now"})
    (work / "d").symlink_to("a")
    tree = trees.snapshot(work, start)
    assert trees.files(tree) == {"a/x": b"folder now", "b": b"file now"}
    assert trees.odd_entries(tree) == ["d"]


# -- hostile workspaces --------------------------------------------------------------------


def test_secret_texts_are_in_no_list_of_processes(
    trees: Trees, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Everybody on this machine can read the arguments of a command."""
    (work / "deep").mkdir()
    (work / "deep" / "a b.txt").write_text("one\nwith a Quiet Harbour in it\n")
    (work / "data.bin").write_bytes(b"\0\xff grey_seal \0")
    tree = trees.snapshot(work)
    arguments: list[str] = []
    works = subprocess.run

    def run(argv: Sequence[str], **more: Any) -> Any:
        arguments.extend(argv)
        return works(argv, **more)

    monkeypatch.setattr(subprocess, "run", run)
    texts = ["Quiet Harbour", "grey_seal", "-e", "nowhere"]
    assert trees.mentioned(tree, texts) == ["Quiet Harbour", "grey_seal"]
    assert trees.holding(tree, texts) == ["data.bin", "deep/a b.txt"]
    assert trees.holding(tree, ["quiet harbour"]) == trees.holding(tree, []) == []
    assert "grep" in arguments
    assert not [word for word in arguments if "Quiet" in word or "grey" in word]


@pytest.fixture
def trap(tmp_path: Path) -> Iterator[Path]:
    """A command that leaves a mark on the host if anything runs it."""
    mark, script = tmp_path / "ESCAPED", tmp_path / "trap"
    script.write_text(f"#!/bin/sh\ntouch {mark}\ncat\n")
    script.chmod(0o755)
    yield script
    assert not mark.exists(), "the host ran a command that an agent configured"


def set_trap(repository: Path, trap: Path) -> None:
    """Fill a repository's own configuration with everything that makes git run a command."""
    config, hooks = repository / ".git" / "config", repository / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    for name in ("post-index-change", "pre-commit", "reference-transaction", "post-checkout"):
        (hooks / name).write_bytes(trap.read_bytes())
        (hooks / name).chmod(0o755)
    config.write_text(
        f"{config.read_text()}[core]\n\tfsmonitor = {trap}\n\thooksPath = {hooks}\n"
        f"\tpager = {trap}\n\teditor = {trap}\n\talternateRefsCommand = {trap}\n"
        f"[diff]\n\texternal = {trap}\n[gc]\n\trecentObjectsHook = {trap}\n"
        f'[filter "x"]\n\tclean = {trap}\n\tsmudge = {trap}\n\trequired = true\n'
        f'[diff "x"]\n\ttextconv = {trap}\n\tcommand = {trap}\n'
    )
    write(repository, {".gitattributes": "* filter=x diff=x\n"})


def test_the_trap_works(tmp_path: Path, trap: Path) -> None:
    """Without this the tests below would prove nothing."""
    victim = make_repo(tmp_path / "victim")
    set_trap(victim, trap)
    git(victim, "add", "-A")
    (tmp_path / "ESCAPED").unlink()  # it was sprung


def test_the_configuration_of_a_workspace_is_never_used(
    trees: Trees, tmp_path: Path, trap: Path
) -> None:
    start = trees.head()
    work = trees.workspace(start, tmp_path / "w")
    outside = write(tmp_path / "outside", {"secret": "s"})
    set_trap(work, trap)
    with (work / ".git" / "config").open("a") as config:
        config.write(f"[core]\n\tworktree = {outside}\n")
    write(work, {"new.py": "x"})
    tree = trees.snapshot(work, start)
    assert trees.changed(start, tree) == [".gitattributes", "new.py"]
    assert "+x" in trees.diff(start, tree)
    trees.export(tree, tmp_path / "copy")
    trees.publish("done", start, [(tree, "m")])


@pytest.mark.parametrize("commit", [False, True])
def test_a_nested_repository_is_one_entry_and_stays_shut(
    trees: Trees, work: Path, trap: Path, commit: bool
) -> None:
    write(work, {"a": "x", "lib/app/main.py": "x", "lib/b": "x"})
    start = trees.snapshot(work)
    app = work / "lib" / "app"
    git(app, "init", "-q")
    git(app, "add", "-A")
    if commit:
        git(app, "commit", "-q", "-m", "x")
    set_trap(app, trap)
    for base in ("", start, trees.snapshot(work)):  # the last one has the entry already
        tree = trees.snapshot(work, base)
        assert trees.nested(tree) == trees.odd_entries(tree) == ["lib/app"]
        assert set(trees.files(tree)) == {"a", "lib/b"}
    trees.export(tree, work.with_name("copy"))


@pytest.mark.parametrize(
    "content", ["", "nonsense", "gitdir: /work/.git/worktrees/helper", "gitdir: {repo}/.git", None]
)
def test_any_folder_with_a_git_inside_is_a_repository(
    trees: Trees, repo: Path, work: Path, content: str | None
) -> None:
    """Valid on this machine or not: a worktree made in a box points to a path in the box.

    Taken for a plain folder, its copy of the whole project would be published.
    """
    if content is None:
        (work / "helper" / ".git").mkdir(parents=True)
    else:
        write(work, {"helper/.git": content.format(repo=repo)})
    write(work, {"helper/src/app.py": "x", "helper/lib/.git/HEAD": "x", "helper2": "x"})
    for base in ("", trees.snapshot(write(work.with_name("start"), {"helper/src/app.py": "x"}))):
        tree = trees.snapshot(work, base)
        assert trees.nested(tree) == ["helper"]
        assert set(trees.files(tree)) == {"helper2"}
        # Not even the name of a commit is taken from outside.
        assert git(repo, "rev-parse", "HEAD") not in trees._git("ls-tree", tree).decode()
    write(work, {".gitignore": "helper/\n"})
    assert trees.nested(trees.snapshot(work)) == []  # nobody wants to have it, so it is no problem


def test_links_are_not_followed(trees: Trees, work: Path, tmp_path: Path) -> None:
    write(work, {"etc/passwd": "mine", "a": "x"})
    start = trees.snapshot(work)
    outside = write(tmp_path / "outside", {"passwd": "SECRET", ".gitignore": "a\n"})
    (work / "etc" / "passwd").unlink()
    (work / "etc").rmdir()
    (work / "etc").symlink_to(outside)
    (work / "file").symlink_to(outside / "passwd")
    (work / "loop").symlink_to("loop")
    (work / ".gitignore").symlink_to(outside / ".gitignore")
    tree = trees.snapshot(work, start)
    assert trees.files(tree) == {"a": b"x"}
    assert trees.odd_entries(tree) == [".gitignore", "etc", "file", "loop"]
    assert "SECRET" not in trees.diff(start, tree)
    # An export into a directory with such a link replaces it instead of writing through it.
    trees.export(start, work)
    assert (work / "etc" / "passwd").read_text() == "mine"
    assert (outside / "passwd").read_text() == "SECRET"


def test_a_folder_too_deep_for_any_path(trees: Trees, work: Path) -> None:
    write(work, {"a": "x"})
    at = os.open(work, os.O_RDONLY)
    for _ in range(2100):  # two characters each, and a path has at most 4096
        os.mkdir("d", dir_fd=at)
        below = os.open("d", os.O_RDONLY, dir_fd=at)
        os.close(at)
        at = below
    os.close(at)
    try:
        assert set(trees.files(trees.snapshot(work))) == {"a"}
    finally:
        subprocess.run(["rm", "-rf", str(work)], check=True)


def without_root(test: Callable[[Path], None]) -> None:
    """Run ``test`` in a directory of its own as a user who cannot simply read everything."""
    with tempfile.TemporaryDirectory() as tmp:
        if os.getuid() != 0:
            test(Path(tmp))
            return
        os.chown(tmp, 65534, 65534)
        child = os.fork()
        if child == 0:
            status = 1
            try:
                os.setgid(65534)
                os.setuid(65534)
                os.environ["HOME"] = os.environ["XDG_CONFIG_HOME"] = tmp
                test(Path(tmp))
                status = 0
            finally:
                os._exit(status)
        assert os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 0


def test_locked_files_and_folders_are_opened() -> None:
    """A program's own tests may leave some; a snapshot without them would delete them."""

    def check(root: Path) -> None:
        trees = Trees(make_repo(root / "repo"), root / "task")
        names = ("locked/deep/a", "locked/b", "secret", "c")
        work = write(root / "work", dict.fromkeys(names, "x"))
        outside = write(root / "outside", {"key": "x"}) / "key"
        (work / "link").symlink_to(outside)
        start = trees.snapshot(work)
        for path in (outside, *(work / name for name in ("secret", "locked/deep", "locked", ""))):
            path.chmod(0)
        assert trees.snapshot(work, start) == start
        assert outside.stat().st_mode & 0o777 == 0  # what a link points to is left alone

    without_root(check)


# -- the operator's repository -------------------------------------------------------------


def fingerprint(root: Path) -> dict[str, tuple[int, str]]:
    """Every file with its time and content: equal only when nothing was written at all."""
    return {
        str(path.relative_to(root)): (
            path.lstat().st_mtime_ns,
            hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "",
        )
        for path in sorted(root.rglob("*"))
    }


def test_nothing_is_written_there_before_publishing(repo: Path, tmp_path: Path) -> None:
    write(repo, {"src/app.py": "work in progress\n", "new": "x"})
    git(repo, "add", "new")
    before = fingerprint(repo)
    trees = Trees(repo, tmp_path / "task")
    start = trees.head()
    trees.dirty()
    work = trees.workspace(trees.without(start, ACCEPTANCE), tmp_path / "w")
    write(work, {"src/app.py": "work in progress\n", "more.py": "x"})  # one of them exists there
    tree = trees.snapshot(work, start)
    trees.changed(start, tree)
    trees.with_acceptance(tree, tree)
    assert fingerprint(repo) == before


@pytest.mark.parametrize("rewrite", [False, True])
def test_the_operator_may_clean_up_while_a_task_runs(
    repo: Path, tmp_path: Path, rewrite: bool
) -> None:
    """Objects that the task needs can vanish from the repository: the task has its own."""
    first = Trees(repo, tmp_path / "one")
    start = first.head()
    work = write(first.export(start, tmp_path / "w"), {"new.py": "same in both runs\n"})
    first.publish("cheeseless/x", start, [(first.snapshot(work), "m")])
    git(repo, "branch", "-D", "cheeseless/x")  # its objects are still there, but not for long

    trees = Trees(repo, tmp_path / "two")
    assert trees.head() == start
    tree = trees.snapshot(work)
    if rewrite:
        git(repo, "commit", "-q", "--amend", "-m", "a new starting point")
    git(repo, "reflog", "expire", "--expire=now", "--all")
    git(repo, "gc", "-q", "--prune=now")
    assert trees.files(tree)["new.py"] == b"same in both runs\n"
    branch, _commit = trees.publish("cheeseless/x", start, [(tree, "m")])
    git(repo, "fsck", "--full", "--strict")
    assert git(repo, "show", f"{branch}:new.py") == "same in both runs"


def test_publishing_leaves_uncommitted_work_alone(trees: Trees, repo: Path, tmp_path: Path) -> None:
    start = trees.head()
    work = write(trees.workspace(start, tmp_path / "w"), {"src/app.py": "done\n"})
    write(repo, {"src/app.py": "staged\n", "untracked": "x"})
    git(repo, "add", "src/app.py")
    write(repo, {"src/app.py": "not staged\n"})
    status = git(repo, "status", "--porcelain")

    def theirs() -> dict[str, tuple[int, str]]:
        added = (".git/objects", ".git/refs", ".git/logs")
        return {p: v for p, v in fingerprint(repo).items() if not p.startswith(added)}

    before = theirs()
    tests = trees.snapshot(write(tmp_path / "t", {"hidden/test_a.py": "x\n"}))
    commits = [
        (trees.with_acceptance(start, tests), "test: accept x\n"),
        (trees.with_acceptance(trees.snapshot(work, start), tests), "feat: x\n\nPassed.\n"),
    ]
    branch, commit = trees.publish("cheeseless/x", start, commits)
    assert {p: v for p, v in theirs().items() if p != ".git"} == {
        p: v for p, v in before.items() if p != ".git"
    }
    assert git(repo, "status", "--porcelain") == status
    assert (branch, git(repo, "rev-parse", branch)) == ("cheeseless/x", commit)
    subjects = git(repo, "log", "--format=%s", branch).splitlines()
    assert subjects == ["feat: x", "test: accept x", "start"]
    changed = git(repo, "diff", "--name-only", "main", branch).splitlines()
    assert changed == ["acceptance/hidden/test_a.py", "src/app.py"]
    git(repo, "fsck", "--full", "--strict")


def test_a_partial_clone_says_how_to_fetch_the_rest(repo: Path, tmp_path: Path) -> None:
    git(repo, "config", "uploadpack.allowFilter", "true")
    partial = tmp_path / "partial"
    clone = ("clone", "-q", "--filter=blob:none", "--no-checkout")
    git(tmp_path, *clone, repo.as_uri(), str(partial))
    trees = Trees(partial, tmp_path / "other task")
    with pytest.raises(GitError, match="partial clone(.|\n)*git archive HEAD > /dev/null"):
        trees.head()
    git(partial, "archive", "-o", str(tmp_path / "x.tar"), "HEAD")
    assert trees.files(trees.head())


def test_a_taken_branch_name_gets_a_number(trees: Trees, repo: Path) -> None:
    start = trees.head()
    tree = trees.subtree(start, "")
    git(repo, "checkout", "-q", "-b", "cheeseless/x")
    for number in (2, 3):
        found = trees.publish("cheeseless/x", start, [(tree, f"try {number}")])
        assert found[0] == f"cheeseless/x-{number}"
    assert git(repo, "rev-parse", "cheeseless/x") == start


def test_a_branch_that_was_made_before_a_crash_is_found_again(trees: Trees, repo: Path) -> None:
    """Between making the branch and recording it a run can be killed, and does it all again."""
    start = trees.head()
    commits = [(trees.empty, "test: accept x\n"), (trees.subtree(start, ""), "feat: x\n\nDone.\n")]
    git(repo, "branch", "cheeseless/x")  # somebody else's
    first = trees.publish("cheeseless/x", start, commits)
    assert first[0] == "cheeseless/x-2"
    git(repo, "config", "user.name", "Somebody New")  # so the commit would be another one
    assert trees.publish("cheeseless/x", start, commits) == first
    assert trees.publish("cheeseless/x", start, commits[1:])[0] == "cheeseless/x-3"


def test_a_branch_in_the_way_is_named(trees: Trees, repo: Path) -> None:
    start = trees.head()
    commits = [(trees.subtree(start, ""), "m")]
    git(repo, "branch", "cheeseless")
    with pytest.raises(GitError, match=r"git branch: .*'refs/heads/cheeseless' exists"):
        trees.publish("cheeseless/x", start, commits)
    git(repo, "branch", "-m", "cheeseless", "mine")
    assert trees.publish("cheeseless/x", start, commits)[0] == "cheeseless/x"


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        (None, "cheeseless"),
        (b"", "cheeseless"),
        ("Żółć".encode(), "Żółć"),
        ("Żółć".encode("iso8859-2"), "¯ó³æ"),  # what git makes of it; it must not stop anything
    ],
)
def test_the_commits_name_the_operator(
    trees: Trees, repo: Path, name: bytes | None, shown: str
) -> None:
    if name is not None:
        subprocess.run([b"git", b"config", b"user.name", name], cwd=repo, check=True)
    start = trees.head()
    branch, _ = trees.publish("x", start, [(trees.subtree(start, ""), "zażółć\n")])
    line = git(repo, "log", "-1", "--format=%an <%ae>|%cn <%ce>|%s", branch)
    who = f"{shown} <cheeseless@localhost>"
    assert line == f"{who}|{who}|zażółć"


def _linked(root: Path) -> Path:
    git(make_repo(root / "main"), "worktree", "add", "-q", str(root / "linked"), "-b", "side")
    return root / "linked"


def _shallow(root: Path) -> Path:
    origin = make_repo(root / "origin")
    write(origin, {"src/app.py": "print('later')\n"})
    git(origin, "commit", "-q", "-a", "-m", "later")
    git(root, "clone", "-q", "--depth", "1", f"file://{origin}", "clone")
    return root / "clone"


def _borrowing(root: Path) -> Path:
    make_repo(root / "origin")
    git(root, "clone", "-q", "--shared", "origin", "clone")
    return root / "clone"


def _packed(root: Path) -> Path:
    repo = make_repo(root / "repo")
    git(repo, "gc", "-q")
    return repo


def _detached(root: Path) -> Path:
    repo = make_repo(root / "repo")
    git(repo, "checkout", "-q", "--detach")
    return repo


REPOSITORIES: dict[str, Callable[[Path], Path]] = {
    "sha256": lambda root: make_repo(root / "repo", None, "--object-format=sha256"),
    "linked worktree": _linked,
    "shallow clone": _shallow,
    "borrows objects": _borrowing,
    "packed": _packed,
    "detached head": _detached,
    "odd path": lambda root: make_repo(root / 'a:b "c" \\ż;$x '),
}


@pytest.mark.parametrize("kind", REPOSITORIES)
def test_any_kind_of_repository(tmp_path: Path, kind: str) -> None:
    repo = REPOSITORIES[kind](tmp_path / "theirs")
    assert find_repository(repo / "src") == repo
    trees = Trees(repo, tmp_path / "task")
    start = trees.head()
    work = write(trees.workspace(trees.without(start, ACCEPTANCE), tmp_path / "w"), {"new": "x\n"})
    tree = trees.snapshot(work, start)
    assert trees.changed(start, tree) == ["new"]
    branch, _ = trees.publish("cheeseless/x", start, [(tree, "m")])
    assert git(repo, "show", f"{branch}:new") == "x"
    assert git(repo, "merge-base", "HEAD", branch) == git(repo, "rev-parse", "HEAD")
    git(repo, "fsck", "--full", "--strict")


def test_a_project_with_a_submodule(tmp_path: Path, trap: Path) -> None:
    library = make_repo(tmp_path / "library", {"lib.py": "x\n"})
    repo = make_repo(tmp_path / "repo")
    allow = ("-c", "protocol.file.allow=always")
    git(repo, *allow, "submodule", "add", "-q", str(library), "deps/library")
    git(repo, "commit", "-q", "-m", "add the library")
    trees = Trees(repo, tmp_path / "task")
    start = trees.head()
    start_tree = trees.without(start, ACCEPTANCE)
    work = trees.workspace(start_tree, tmp_path / "w")
    assert trees.nested(start) == ["deps/library"]
    assert trees.snapshot(work, start) == start_tree

    # An agent makes it a repository of its own, full of commands for whoever looks into it.
    inside = work / "deps" / "library"
    git(inside, "init", "-q")
    write(inside, {"lib.py": "mine"})
    git(inside, "add", "-A")
    set_trap(inside, trap)
    write(work, {"new": "x"})
    tree = trees.snapshot(work, start)
    assert trees.changed(start, tree) == ["new"]  # the submodule is still at its commit
    branch, _ = trees.publish("x", start, [(tree, "m")])
    assert git(repo, "diff", "--name-only", "HEAD", branch) == "new"

    # Plain files in its place are what the program was tried with, so they count.
    subprocess.run(["rm", "-rf", str(inside / ".git")], check=True)
    tree = trees.snapshot(work, start)
    assert trees.nested(tree) == [] and trees.files(tree)["deps/library/lib.py"] == b"mine"

    subprocess.run(["rm", "-rf", str(inside)], check=True)
    assert trees.nested(trees.snapshot(work, start)) == []


def test_personal_settings_change_nothing(trees: Trees, repo: Path, tmp_path: Path) -> None:
    """They belong to the operator's own commands, not to what a program is judged by."""
    files: Files = {"a.txt": b"x\r\n", "b.log": "x", "c.py": "x\n"}
    before = trees.snapshot(write(tmp_path / "before", files))
    settings = (
        "[core]\n\tautocrlf = true\n\thooksPath = /nowhere\n\tquotePath = true\n"
        "[commit]\n\tgpgSign = true\n[init]\n\tdefaultBranch = trunk\n\ttemplateDir = /nowhere\n"
        "[status]\n\tshowUntrackedFiles = no\n[branch]\n\tautoSetupMerge = always\n"
    )
    ignore, attributes = ".config/git/ignore", ".config/git/attributes"
    home: Files = {".gitconfig": settings, ignore: "*.log\n", attributes: "*.txt text eol=lf\n"}
    write(tmp_path / "home", home)
    start = trees.head()
    assert trees.snapshot(write(tmp_path / "after", files)) == before
    work = trees.workspace(before, tmp_path / "w")
    assert read(work) == read(tmp_path / "after")
    assert git(work, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    write(repo, {"untracked": "x"})
    assert trees.dirty() == ["untracked"]
    assert trees.publish("x", start, [(before, "m")])[0] == "x"


# -- workspaces ----------------------------------------------------------------------------


def test_a_workspace_is_clean_and_has_no_history(tmp_path: Path) -> None:
    """The project's attributes and ignore rules must not make its own files look changed."""
    files: Files = {
        ".gitattributes": "* text=auto\n*.u16 working-tree-encoding=UTF-16\n",
        ".gitignore": "dist/\n",
        "dist/app.js": "committed, although ignored\n",
        "windows.txt": b"a\r\nb\r\n",
        "plain.u16": "not UTF-16\n",
    }
    repo = make_repo(tmp_path / "repo", {"src/old.py": "secret history\n"})
    trees = Trees(repo, tmp_path / "task")
    listed = write(tmp_path / "files", {n: c for n, c in files.items() if n != ".gitignore"})
    tree = trees.snapshot(listed)
    tree = trees.snapshot(write(listed, files), tree)
    work = trees.workspace(tree, tmp_path / "w")
    write(work, {f"{ACCEPTANCE}/contract/spec.md": "mounted there later"})
    assert git(work, "status", "--porcelain") == ""
    assert git(work, "ls-files").splitlines() == sorted(files)
    assert git(work, "log", "--all", "--format=%s %an") == "Starting point cheeseless"
    assert git(work, "config", "--local", "gc.auto") == "0"
    assert trees.snapshot(work, tree, skip=ACCEPTANCE) == tree
    git(work, "clean", "-q", "-f", "-d", "-x")  # agents do that, and must not lose the project
    assert trees.snapshot(work, tree, skip=ACCEPTANCE) == tree


# -- parts of trees ------------------------------------------------------------------------


def test_parts_of_a_tree(trees: Trees, work: Path) -> None:
    write(work, {"acceptance/contract/spec.md": "s", "acceptance/hidden/t.py": "t"})
    write(work, {"src/a": "a", "file": "x"})
    tree = trees.snapshot(work)
    contract = trees.subtree(tree, "acceptance/contract")
    assert trees.files(contract) == {"spec.md": b"s"}
    assert trees.subtree(tree, "") == tree
    for absent in ("nothing", "file", "src/a/b"):
        assert trees.subtree(tree, absent) == trees.empty
    code = trees.without(tree, ACCEPTANCE)
    assert set(trees.files(code)) == {"src/a", "file"}
    assert trees.without(code, ACCEPTANCE) == code
    assert trees.without(trees.empty, ACCEPTANCE) == trees.empty
    assert trees.with_acceptance(code, trees.subtree(tree, ACCEPTANCE)) == tree
    replaced = trees.with_acceptance(tree, contract)
    assert set(trees.files(replaced)) == {"acceptance/spec.md", "src/a", "file"}


def test_no_kind_of_acceptance_survives_without(trees: Trees, work: Path) -> None:
    write(work, {"a": "x"})
    bare = trees.snapshot(work)
    (work / ACCEPTANCE).symlink_to("a")
    assert trees.without(trees.snapshot(work), ACCEPTANCE) == bare
    (work / ACCEPTANCE).unlink()
    write(work, {ACCEPTANCE: "a file"})
    assert trees.without(trees.snapshot(work), ACCEPTANCE) == bare


def test_a_commit_works_wherever_a_tree_does(trees: Trees) -> None:
    start = trees.head()
    tree = trees.subtree(start, "")
    assert tree != start
    assert trees.files(start) == trees.files(tree)
    assert trees.without(start, "nothing") == tree
    assert trees.changed(start, tree) == []


def test_a_diff_shows_everything(trees: Trees, work: Path) -> None:
    write(work, {"spec.md": "one\ntwo\n", ".gitattributes": "* -diff\n", "bin": b"\0\1"})
    old = trees.snapshot(work)
    write(work, {"spec.md": "one\nzwei\n", "żółć.md": "new\n", "bin": b"\0\2"})
    diff = trees.diff(old, trees.snapshot(work)).splitlines()
    for line in ("-two", "+zwei", "+++ b/żółć.md", "+new", "-\0\1", "+\0\2"):
        assert line in diff
    assert trees.diff(old, old) == ""


# -- work that is not committed ------------------------------------------------------------


def test_dirty_lists_what_the_task_will_not_have(trees: Trees, repo: Path) -> None:
    write(repo, {".gitignore": "*.log\n", "gone": "x", "moved": "long enough to look moved\n"})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "more")
    assert trees.dirty() == []
    write(repo, {"src/app.py": "changed", "staged": "x", "new/a": "x", "new/b": "x"})
    write(repo, {"x.log": "x", "odd ż\n": "x", "acceptance/contract/spec.md": "x"})
    git(repo, "add", "staged")
    git(repo, "mv", "moved", "elsewhere")
    (repo / "gone").unlink()
    index = (repo / ".git" / "index").read_bytes()
    os.utime(repo / "README.md")  # git would like to write down the new time
    expected = {"src/app.py", "staged", "new/", "odd ż\n", "moved", "elsewhere", "gone"}
    assert set(trees.dirty()) == expected
    assert (repo / ".git" / "index").read_bytes() == index


@pytest.mark.parametrize("scope", ["--local", "--worktree", "--global"])
def test_dirty_leaves_out_what_only_a_filter_can_tell(
    trees: Trees, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    """`git lfs install --local` writes a command into the repository, and nobody but that command
    knows whether a file that somebody touched is still the same. We do not run it."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "config", scope, "filter.shout.clean", "tr a-z A-Z")
    write(repo, {".gitattributes": "*.bin filter=shout\n", "a.bin": "a", "b.txt": "b"})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "more")
    runs = git(repo, "show", "HEAD:a.bin") == "A"  # not every git runs the filters it is told to
    write(repo, {"a.bin": "aa", "b.txt": "bb"})
    mine = scope == "--global" and runs
    assert trees.dirty() == (["a.bin", "b.txt"] if mine else ["b.txt"])


def test_dirty_leaves_out_acceptance_tests(trees: Trees, repo: Path) -> None:
    write(repo, {"acceptance/contract/spec.md": "x"})
    assert trees.dirty() == []
    git(repo, "add", "-A")
    assert trees.dirty() == []


# -- when it cannot work -------------------------------------------------------------------


def test_errors_say_what_is_wrong(
    trees: Trees, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare = tmp_path / "no-commit"
    bare.mkdir()
    with pytest.raises(GitError, match="not a git repository"):
        find_repository(bare)
    git(bare, "init", "-q")
    with pytest.raises(GitError, match=r"no commit 'HEAD' in .*no-commit .*Commit what there is"):
        Trees(bare, tmp_path / "t").head()
    nothing = "1" * 40
    with pytest.raises(GitError, match=f"there is no version {nothing}"):
        trees.subtree(nothing, "x")
    with pytest.raises(GitError, match=r"^git ls-tree: "):
        trees.files(nothing)
    with pytest.raises(GitError, match="cannot run git in .*missing"):
        trees.snapshot(tmp_path / "missing")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(GitError, match=r"cannot run git .*'git'"):
        trees.files(nothing)


def test_a_damaged_store_is_an_error_and_not_an_answer(trees: Trees, work: Path) -> None:
    write(work, {"a": "content"})
    tree = trees.snapshot(work)
    oid = trees._git("rev-parse", f"{tree}:a").decode().strip()
    (trees.root / "objects" / oid[:2] / oid[2:]).unlink()
    with pytest.raises(GitError, match=r"the content of a .* is gone from .*store\.git"):
        trees.files(tree)


def test_a_store_that_a_crash_left_half_made_is_made_again(
    repo: Path, work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def dies(*_: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", dies)  # git is done, the rules are not written yet
        with pytest.raises(KeyboardInterrupt):
            Trees(repo, tmp_path / "task")
    trees = Trees(repo, tmp_path / "task")
    start = trees.head()
    assert set(trees.files(start)) == {"README.md", "src/app.py"}
    write(work, {"m.pyc": "x", "a": "x"})
    assert set(trees.files(trees.snapshot(work))) == {"a"}
    again = Trees(repo, tmp_path / "task")  # another process, while the first one works
    assert again.files(start) == trees.files(start)
