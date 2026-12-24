"""Versions of the tests and the code, kept as git trees.

Every snapshot goes into a private bare repository next to the journal. It holds its own copy
of the starting commit, so whatever the operator does to their repository while a task runs
(rebase, delete branches, collect garbage) cannot break the task, and nothing is written there
until :meth:`Trees.publish` creates a branch.

Agents own their workspaces, including any ``.git`` inside, so git never runs *in* one and
never opens a repository it finds there: both would run commands that an agent configured, here
on the host. The store is given a list of files instead. It keeps their bytes as they are on
disk, whatever a ``.gitattributes`` asks for, because a program has to be judged with the files
its author saw.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from functools import cached_property, lru_cache
from pathlib import Path

ACCEPTANCE = "acceptance"
FILE_LIMIT, TREE_LIMIT = 5_000_000, 50_000_000
CONTRACT = "contract"
_LINK, _MODULE = "120000", "160000"
_IGNORED = """\
__pycache__/
*.pyc
.pytest_cache/
.mypy_cache/
.ruff_cache/
.venv/
node_modules/
.DS_Store
"""
# In info/attributes, which wins over every .gitattributes: store and restore the bytes.
_VERBATIM = "* -text -filter -ident !working-tree-encoding\n"
# The journal is synced and names versions in here, so they have to survive as much as it does.
_STORE_CONFIG = "[core]\n\tfsync = loose-object\n\tquotePath = false\n"
_FALLBACK_NAME, _FALLBACK_EMAIL = "cheeseless", "cheeseless@localhost"


class GitError(RuntimeError):
    """git could not do what it was asked; the message is mostly its own."""


def _run(argv: Sequence[str], env: Mapping[str, str] | None, cwd: Path, data: bytes = b"") -> bytes:
    try:
        done = subprocess.run(
            ["git", *argv], cwd=cwd, env=env, input=data, capture_output=True, check=False
        )
    except OSError as exc:
        raise GitError(f"cannot run git in {cwd}: {exc}") from exc
    if done.returncode != 0:
        # Every line but the first is moved in: a file name in there can hold line breaks and words.
        reason = done.stderr.decode(errors="replace").strip().replace("\n", "\n    ")
        name = next((a for a in argv if not a.startswith("-") and "=" not in a), "git")
        raise GitError(f"git {name}: {reason or f'exit {done.returncode}'}")
    return done.stdout


# A repository that came from somewhere may bring settings of its own, and git runs the commands in
# them whenever somebody looks at it. The operator's hooks are not for us either.
_NOTHING_RUNS = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")


def _clean_env() -> dict[str, str]:
    """For git on our own files: none of the operator's settings, ignore rules or attributes."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    nowhere = {"HOME": os.devnull, "XDG_CONFIG_HOME": os.devnull}
    return {**kept, **nowhere, "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1", "LC_ALL": "C"}


def _switched_off(filters: Collection[str]) -> dict[str, str]:
    """Variables for git that make it run none of ``filters``."""
    if not filters:
        return {}
    off = [(f"{name}.{key}", "") for name in sorted(filters) for key in ("clean", "process")]
    off += [(f"{name}.required", "false") for name in sorted(filters)]
    first = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
    more = {"GIT_CONFIG_COUNT": str(first + len(off))}
    for number, (key, value) in enumerate(off, first):
        more |= {f"GIT_CONFIG_KEY_{number}": key, f"GIT_CONFIG_VALUE_{number}": value}
    return more


def _text(path: bytes) -> str:
    """A path for people and prompts: bytes that are not UTF-8 are spelled out."""
    return path.decode(errors="backslashreplace")


def _parts(path: str) -> list[str]:
    """The names in ``path``, as a file system that ignores case would compare them."""
    return [part.casefold() for part in path.split("/") if part not in ("", ".")]


def reaches(path: str, places: Sequence[str]) -> bool:
    """Is the file or link at ``path`` one of ``places``, inside of one, or on the way to one?

    Whole names count: ``.GitHub/x`` is in ``.github/``, ``.githubbed`` is not. A link called
    ``.github`` is, and so is a link ``infra`` for ``infra/prod/``: it brings another one along.
    """
    names = _parts(path)
    return any(all(a == b for a, b in zip(names, _parts(p), strict=False)) for p in places)


def rewrites(path: str) -> bool:
    """Does git take orders from ``path`` to change files whenever it checks them out?"""
    return ".gitattributes" in _parts(path)


def find_repository(path: Path) -> Path:
    """The top of the operator's repository, asked with the operator's own configuration."""
    top = _run([*_NOTHING_RUNS, "rev-parse", "--show-toplevel"], None, path)
    return Path(os.fsdecode(top.removesuffix(b"\n")))


def history_of(repo: Path) -> Path:
    """Where a repository keeps its history. For a worktree that is somewhere else."""
    found = _run(["rev-parse", "--git-common-dir"], None, repo)
    return repo / os.fsdecode(found.removesuffix(b"\n"))


class Trees:
    def __init__(self, repo: Path, root: Path) -> None:
        self.repo = repo
        self.root = root / "store.git"
        # A tree never changes, and one step asks for the same ones many times.
        self.files = lru_cache(maxsize=8)(self._files)
        self.subtree = lru_cache(maxsize=64)(self._subtree)
        self.without = lru_cache(maxsize=64)(self._without)
        if not self.root.exists():
            self._create(root / "store.new")

    def _create(self, fresh: Path) -> None:
        """Made aside and moved into place, so that a store which exists is complete."""
        kind = self._ask("rev-parse", "--show-object-format")
        shutil.rmtree(fresh, ignore_errors=True)
        fresh.mkdir(parents=True)
        args = ["init", "-q", "--bare", "--template=", f"--object-format={kind}"]
        _run(args, _clean_env(), fresh)
        with (fresh / "config").open("a") as config:
            config.write(_STORE_CONFIG)
        (fresh / "info").mkdir()
        (fresh / "info" / "exclude").write_text(_IGNORED)
        (fresh / "info" / "attributes").write_text(_VERBATIM)
        fresh.rename(self.root)

    @cached_property
    def empty(self) -> str:
        return self._git("mktree").decode().strip()

    def _git(
        self,
        *args: str,
        data: bytes = b"",
        index: Path | None = None,
        tree: Path | None = None,
        more: Mapping[str, str] | None = None,
    ) -> bytes:
        """git on the store, with files from ``tree`` when it needs any."""
        env = {**_clean_env(), "GIT_DIR": str(self.root), **(more or {})}
        if index is not None:
            env["GIT_INDEX_FILE"] = str(index)
        if tree is not None:
            env["GIT_WORK_TREE"] = str(tree)
        return _run(args, env, tree or self.root, data)

    def _theirs(
        self, *args: str, data: bytes = b"", more: Mapping[str, str] | None = None
    ) -> bytes:
        """git in the operator's repository, with the operator's own configuration."""
        return _run((*_NOTHING_RUNS, *args), {**os.environ, **(more or {})}, self.repo, data)

    def _ask(self, *args: str) -> str:
        """The one line that git answers about the operator's repository."""
        return os.fsdecode(self._theirs(*args).removesuffix(b"\n"))

    def _copy(self, git: Callable[..., bytes], into: Path, source: Path, *revs: str) -> None:
        """Copy the objects that ``revs`` selects ``into`` the repository in which ``git`` runs.

        It gets to read those of ``source`` as well, for as long as the command takes.
        """
        lent = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": json.dumps(str(source), ensure_ascii=False)}
        try:
            wanted = git("rev-list", "--objects", *revs, more=lent)
            git("pack-objects", "-q", str(into / "pack" / "pack"), data=wanted, more=lent)
        except GitError as exc:
            if "missing" not in str(exc) and "promisor" not in str(exc):
                raise
            raise GitError(
                f"{exc}\nThe repository does not have all files of that commit, as after a partial "
                "clone. `git archive HEAD > /dev/null` in it fetches them."
            ) from exc

    @property
    def _objects(self) -> Path:
        return self.root / "objects"

    @property
    def _their_objects(self) -> Path:
        return self.repo / self._ask("rev-parse", "--git-path", "objects")

    # -- reading -------------------------------------------------------------------------

    def head(self, rev: str = "HEAD") -> str:
        """The commit ``rev`` names in the operator's repository, copied into the store."""
        try:
            commit = self._ask("rev-parse", "--verify", f"{rev}^{{commit}}")
        except GitError as exc:
            raise GitError(
                f"there is no commit {rev!r} in {self.repo} to start from. Commit what there is, "
                "or make an empty one: `git commit --allow-empty -m start`"
            ) from exc
        self._copy(self._git, self._objects, self._their_objects, "--no-walk", commit)
        return commit

    def roots(self, commit: str) -> list[str]:
        """The first commits of the history that led to ``commit``: whose repository this is."""
        return self._theirs("rev-list", "--max-parents=0", commit).decode().split()[:5]

    def known(self, commits: Sequence[str]) -> bool:
        """Does the operator's repository have one of ``commits``?"""
        asked = "".join(f"{commit}\n" for commit in commits).encode()
        answers = self._theirs("cat-file", "--batch-check", data=asked).splitlines()
        return any(not answer.endswith(b" missing") for answer in answers)

    def dirty(self) -> list[str]:
        """What differs from the last commit in the operator's checkout, except acceptance tests.

        A task starts from the commit, so none of this is part of it.
        """
        args = ("status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=normal")
        filters = self._own_filters()
        more = {"GIT_OPTIONAL_LOCKS": "0", **_switched_off(filters)}  # or it rewrites the index
        # It does not look into submodules, which have settings of their own. Agents get an empty
        # directory in the place of each.
        raw = self._theirs(*args, "--ignore-submodules=dirty", more=more)
        found = [record[3:] for record in raw.split(b"\0") if record]
        if filters and found:  # a file whose filter is off looks changed, whether it is or not
            asked = b"".join(path + b"\0" for path in found)
            words = self._theirs("check-attr", "-z", "--stdin", "filter", data=asked).split(b"\0")
            by = dict(zip(words[::3], words[2::3], strict=False))
            found = [p for p in found if f"filter.{os.fsdecode(by.get(p, b''))}" not in filters]
        paths = map(_text, found)
        return [path for path in paths if not path.startswith(f"{ACCEPTANCE}/")]

    def _own_filters(self) -> set[str]:
        """The filters which the repository itself brings: git runs their commands to find out
        whether a file that somebody touched has changed. Those that are only in the operator's own
        settings, such as git-lfs, are none of them."""
        asked = ("config", "-z", "--show-scope", "--name-only", "--get-regexp", r"^filter\.")
        try:
            words = os.fsdecode(self._theirs(*asked)).split("\0")
        except GitError:  # there are none
            return set()
        found = zip(words[::2], words[1::2], strict=False)
        return {key.rpartition(".")[0] for scope, key in found if scope in ("local", "worktree")}

    def _subtree(self, tree: str, path: str) -> str:
        """The tree at ``path`` inside ``tree``; the empty tree when there is none."""
        asked = f"{tree}^{{tree}}\n{tree}:{path}\n".encode()
        whole, part = self._git("cat-file", "--batch-check", data=asked).decode().splitlines()
        if whole.endswith(" missing"):
            raise GitError(f"there is no version {tree} in {self.root}")
        oid, kind = part.split(" ")[:2]
        return oid if kind == "tree" else self.empty

    def _entries(self, tree: str) -> list[tuple[str, str, bytes]]:
        """Mode, object and path of everything in ``tree`` that is not a directory."""
        entries = []
        for record in self._git("ls-tree", "-r", "-z", tree).split(b"\0")[:-1]:
            meta, path = record.split(b"\t", 1)
            mode, _kind, oid = meta.decode().split(" ")
            entries.append((mode, oid, path))
        return entries

    def _files(self, tree: str) -> Mapping[str, bytes]:
        """Path to content for every regular file in ``tree`` that is not :meth:`huge`."""
        without = {*self.huge(tree), *self.odd_entries(tree)}
        return self._contents([e for e in self._entries(tree) if _text(e[2]) not in without])

    def _contents(self, entries: Sequence[tuple[str, str, bytes]]) -> dict[str, bytes]:
        out: dict[str, bytes] = {}
        wanted = "".join(f"{oid}\n" for _, oid, _ in entries).encode()
        raw = self._git("cat-file", "--batch", data=wanted)
        at = 0
        for _mode, oid, path in entries:
            end = raw.index(b"\n", at)
            size = raw[at:end].split(b" ")[-1]
            if not size.isdigit():
                raise GitError(f"the content of {_text(path)} ({oid}) is gone from {self.root}")
            at = end + 1 + int(size)
            out[_text(path)] = raw[end + 1 : at]
            at += 1
        return out

    def huge(self, tree: str) -> list[str]:
        """Files too big to be read into memory, alone or together: agents decide on their size."""
        found, total = [], 0
        for record in self._git("ls-tree", "-r", "-l", "-z", tree).split(b"\0")[:-1]:
            meta, path = record.split(b"\t", 1)
            digits = meta.split()[-1]
            size = int(digits) if digits.isdigit() else 0  # a nested repository has none
            total += size
            if size > FILE_LIMIT or total > TREE_LIMIT:
                found.append(_text(path))
        return found

    def mentioned(self, tree: str, texts: Sequence[str]) -> list[str]:
        """Those of ``texts`` that are somewhere in the files of ``tree``, on one line."""
        # -w: a lock file has every short number somewhere inside a longer one.
        found = self._grep(tree, texts, "-h", "-o", "-w")
        lines = set(found.decode(errors="replace").splitlines())
        return [text for text in texts if any(text in line for line in lines)]

    def holding(self, tree: str, texts: Sequence[str]) -> list[str]:
        """The files of ``tree`` that have any of ``texts`` in them."""
        found = self._grep(tree, texts, "-l", "-z").split(b"\0")
        return [_text(path.split(b":", 1)[1]) for path in found if path]

    def _grep(self, tree: str, texts: Sequence[str], *how: str) -> bytes:
        """The texts are secrets, so git reads them where no list of processes shows them."""
        if not texts:
            return b""
        try:
            data = "\n".join(texts).encode(errors="surrogateescape")
            return self._git("grep", "-a", "-F", *how, "-f", "-", tree, data=data)
        except GitError:  # git's way to say that there is none
            return b""

    def nested(self, tree: str) -> list[str]:
        """Repositories inside ``tree``: their paths are in it, their files are not."""
        return [_text(path) for mode, _oid, path in self._entries(tree) if mode == _MODULE]

    def odd_entries(self, tree: str) -> list[str]:
        """Links and nested repositories: everything that is not a plain file."""
        return [_text(path) for mode, _oid, path in self._entries(tree) if mode in (_LINK, _MODULE)]

    def links(self, tree: str) -> dict[str, str]:
        """Path of every link in ``tree`` to the path where it leads, both seen from the top."""
        found = self._contents([entry for entry in self._entries(tree) if entry[0] == _LINK])
        return {
            path: os.path.normpath(os.path.join(os.path.dirname(path), _text(target)))
            for path, target in found.items()
        }

    def changed(self, old: str, new: str) -> list[str]:
        raw = self._git("diff-tree", "-r", "-z", "--name-only", "--no-renames", old, new)
        return [_text(path) for path in raw.split(b"\0") if path]

    def diff(self, old: str, new: str, *paths: str) -> str:
        # As text whatever it holds: with a NUL byte git would only say that something changed.
        raw = self._git("diff-tree", "-p", "--text", "--no-color", old, new, "--", *paths)
        return raw.decode(errors="replace")

    def kept(self, name: str) -> bytes:
        """What :meth:`keep` has put away under this name, or nothing."""
        try:
            return self._git("cat-file", "blob", f"refs/kept/{name}")
        except GitError:
            return b""

    # -- writing -------------------------------------------------------------------------

    def keep(self, name: str, data: bytes) -> None:
        """Put away something that belongs to a version, under a name of its own."""
        blob = self._git("hash-object", "-w", "--stdin", data=data).decode().strip()
        self._git("update-ref", f"refs/kept/{name}", blob)

    def snapshot(
        self, directory: Path, base: str = "", *, skip: str = "", ignore: Sequence[str] = ()
    ) -> str:
        """The tree of ``directory``: its files, except those that an ignore rule matches.

        ``base`` is the tree it started from: what was in there stays in, ignored or not.
        ``skip`` is a name at the top to leave out, ``ignore`` are further ignore rules. Anything
        an agent can leave there has a result. A repository in the directory is one entry (see
        :meth:`nested`), whatever state it is in; pipes and sockets do not count.
        """
        repositories = _survey(directory)
        start = {path: (mode, oid) for mode, oid, path in (self._entries(base) if base else ())}
        found = self._listed(directory, "--exclude-standard", *(f"--exclude={r}" for r in ignore))
        if missing := start.keys() - found:  # deleted, or only ignored?
            found |= missing & self._listed(directory)
        found = {path for path in found if path.split(b"/", 1)[0] != skip.encode()}
        modules = {
            path: oid  # a submodule of the project stays at its commit
            for path, (mode, oid) in start.items()
            if mode == _MODULE and os.path.isdir(os.path.join(os.fsencode(directory), path))
        }
        files = []
        for path in sorted(found):
            if holder := _holder(path, repositories):
                modules.setdefault(holder, self.empty)
            else:
                files.append(path)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            index = Path(tmp) / "index"
            entries = [f"{_MODULE} {oid}\t".encode() + path for path, oid in modules.items()]
            if entries:
                data = b"\0".join(entries)
                self._git("update-index", "-z", "--index-info", data=data, index=index)
            # --replace: plain files in the place of a submodule are what the program was tried with
            args = ("update-index", "-z", "--add", "--replace", "--stdin")
            self._git(*args, data=b"\0".join(files), index=index, tree=directory)
            return self._git("write-tree", index=index).decode().strip()

    def _listed(self, directory: Path, *rules: str) -> set[bytes]:
        """Every file in ``directory``. git may give a repository as one path with a slash."""
        raw = self._git("ls-files", "-z", "--others", *rules, tree=directory)
        return {path for path in raw.split(b"\0") if path}

    def export(self, tree: str, dest: Path) -> Path:
        """Write the files of ``tree`` into ``dest``, which is created if needed."""
        dest.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            index = Path(tmp) / "index"
            self._git("read-tree", tree, index=index)
            self._git("checkout-index", "-a", "-f", index=index, tree=dest)
        return dest

    def _without(self, tree: str, path: str) -> str:
        """``tree`` minus everything under the top-level directory ``path``."""
        listing = self._git("ls-tree", "-z", tree).split(b"\0")
        kept = [r for r in listing if r and r.split(b"\t", 1)[1] != path.encode()]
        return self._git("mktree", "-z", data=b"".join(r + b"\0" for r in kept)).decode().strip()

    def with_acceptance(self, code: str, acceptance: str) -> str:
        """The published layout: the code plus ``acceptance/``."""
        base = self._git("ls-tree", "-z", self.without(code, ACCEPTANCE))
        entry = f"040000 tree {acceptance}\t{ACCEPTANCE}\0".encode()
        return self._git("mktree", "-z", data=base + entry).decode().strip()

    def workspace(self, tree: str, dest: Path) -> Path:
        """A project directory for an agent: the files and one commit, no history.

        ``dest`` must be new: this is the one place where git runs inside a workspace.
        """
        self.export(tree, dest)
        env = {**_clean_env(), **_identity(_FALLBACK_NAME, _FALLBACK_EMAIL)}
        _run(["init", "-q", "-b", "main", "--template="], env, dest)
        # A clean-up in the background would still run here when the agent takes over.
        _run(["config", "gc.auto", "0"], env, dest)
        info = dest / ".git" / "info"
        info.mkdir()
        (info / "exclude").write_text(f"{_IGNORED}/{ACCEPTANCE}/\n")
        (info / "attributes").write_text(_VERBATIM)
        _run(["add", "-A", "--force"], env, dest)  # also what the project ignores but has
        _run(["commit", "-q", "--allow-empty", "-m", "Starting point"], env, dest)
        return dest

    def publish(
        self, name: str, baseline: str, commits: Sequence[tuple[str, str]]
    ) -> tuple[str, str]:
        """Create a branch in the operator's repository: one commit per ``(tree, message)``.

        Only objects and the branch are added; HEAD, the index and the files stay as they are.
        """
        who = _identity(
            self._setting("user.name") or _FALLBACK_NAME,
            self._setting("user.email") or _FALLBACK_EMAIL,
        )
        tip = baseline
        for tree, message in commits:
            args = ("commit-tree", tree, "-p", tip)
            tip = self._git(*args, data=message.encode(), more=who).decode().strip()
        self._copy(self._theirs, self._their_objects, self._objects, tip, "--not", "--all")
        for branch in (name, *(f"{name}-{n}" for n in range(2, 1000))):
            there = self._tip(branch)
            if there and self._history(there, len(commits)) == self._history(tip, len(commits)):
                return branch, there  # made by a run that was killed before it could say so
            if not there:
                self._theirs("branch", "--no-track", branch, tip)
                return branch, tip
        raise GitError(f"every branch name after {name} is taken")

    def _tip(self, branch: str) -> str:
        try:
            return self._ask("rev-parse", "--verify", "-q", f"refs/heads/{branch}^{{commit}}")
        except GitError:
            return ""

    def _history(self, tip: str, commits: int) -> tuple[list[bytes], bytes]:
        """What the last commits hold and say, and the parent of the first one of them."""
        args = ("log", "-z", "--no-show-signature", f"-{commits}", tip)
        first = self._theirs(*args, "--format=%P").split(b"\0")[commits - 1 :]
        return self._theirs(*args, "--format=%T %B").split(b"\0"), b"".join(first)

    def _setting(self, key: str) -> str:
        try:
            return self._ask("config", key)
        except GitError:
            return ""


def _identity(name: str, email: str) -> dict[str, str]:
    pairs = {"NAME": name, "EMAIL": email}
    return {f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER") for k, v in pairs.items()}


def _survey(directory: Path) -> set[bytes]:
    """The repositories inside ``directory``: every folder with a ``.git``, valid here or not.

    A worktree that an agent made in its box, for one, points to a place that only exists there.

    On the way, undo what would make git skip files or wait for ever. An agent can lock its own
    files and folders, and can put a pipe where git looks for one of its files.
    """
    top = os.fsencode(directory)
    found = set()
    _unlock(top)
    for folder, names, files in os.walk(top):  # top down: a folder is unlocked before it is read
        for name in (*names, *files):
            _unlock(os.path.join(folder, name))
        if folder != top and b".git" in (*names, *files):
            found.add(os.path.relpath(folder, top))
    return found


def _unlock(path: bytes) -> None:
    with suppress(OSError):  # what is out of our reach is out of git's reach, too
        mode = os.lstat(path).st_mode  # of a link this is always 0777, so nothing happens to it
        needed = stat.S_IRUSR | (stat.S_IXUSR if stat.S_ISDIR(mode) else 0)
        if stat.S_ISFIFO(mode):
            os.unlink(path)
        elif mode & needed != needed:
            os.chmod(path, stat.S_IMODE(mode) | needed)


def _holder(path: bytes, repositories: set[bytes]) -> bytes:
    """The outermost of ``repositories`` that ``path`` is in, or nothing."""
    parts = path.split(b"/") if repositories else []
    above = (b"/".join(parts[:depth]) for depth in range(1, len(parts)))
    return next((folder for folder in above if folder in repositories), b"")
