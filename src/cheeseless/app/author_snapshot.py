"""Keep the dev author's working tree across a stop and ``cheeseless dev --resume``.

The author projection is a throwaway directory, so work the author had not yet committed
(a half-written contract above all) vanished with it. ``save_author_tree`` copies the
agent-visible tree to ``<store root>/dev/author/<lineage>/tree/`` when the author stops, and
``restore_author_tree`` lays it over the fresh projection of an explicit ``--resume`` of the
same lineage (ADR 0013).

Only the author's own tree is ever stored here, in the trusted store that no sandbox mounts.
Nothing reads it back for an implementer: the coder's projection is built from the frozen
tree alone. The caller says when a snapshot may be saved or restored (``allowed``, checked
while holding the lock) and clears it on a fresh start and when a freeze is approved.

A snapshot records the session generation it was saved under (``generation``) and is
restored only for the same one, so a draft of an earlier session can never come back.

Every operation holds one advisory lock, so a save, a restore and a clear never interleave.
A save builds the tree in a unique ``mkdtemp`` directory outside the lineage namespace and
publishes it with a rename. All traversal goes through directory file descriptors opened with
``O_NOFOLLOW | O_DIRECTORY``, only regular files are read (size capped), and every file is
written to a fresh ``O_EXCL`` temporary and renamed into place, so a planted symlink or hard
link is replaced and never written through. Content is never logged or returned. Deletions
are not replayed: a file the author removed from the baseline reappears with the baseline.
"""

from __future__ import annotations

import errno
import fcntl
import os
import re
import secrets
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from cheeseless.app.preserve import (
    _DIR_MODE,
    DEV_DIR,
    EXCLUDED_DIRS,
    FILE_BYTES_LIMIT,
    TOTAL_BYTES_LIMIT,
    _segment,
)

AUTHOR_DIR = "author"
_STAGE_DIR = "author-stage"  # outside AUTHOR_DIR, so no lineage id can name a staging path
_LOCK_NAME = "author.lock"
_TREE = "tree"
_GENERATION_FILE = "generation"
_BASE_FILE = "projection-base"
_GENERATION = re.compile(r"[0-9a-f]{32}")
_MAX_DEPTH = 64
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_CHUNK = 1 << 16


def snapshot_path(store_root: Path, lineage: str) -> Path:
    return store_root / DEV_DIR / AUTHOR_DIR / _segment(lineage)


def _private_dir(path: Path) -> Path:
    try:
        path.mkdir(mode=_DIR_MODE)
    except FileExistsError:
        pass
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise NotADirectoryError(path.name)
    return path


@contextmanager
def _locked(store_root: Path) -> Iterator[None]:
    dev = _private_dir(store_root / DEV_DIR)
    fd = os.open(dev / _LOCK_NAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing drops the lock


class _StageError(OSError):
    """Writing the copy failed; the whole operation must abort, not skip the file."""


def _copy_file(src_dir: int, dst_dir: int, name: str, budget: list[int]) -> bool:
    """Copy one regular file; ``False`` for a policy skip, ``_StageError`` if writing failed."""
    try:
        src = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=src_dir
        )
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EACCES):
            return False  # a symlink, or a file the author cannot read: a policy skip
        raise
    tmp = f".chz-{secrets.token_hex(8)}"
    try:
        info = os.fstat(src)
        if not stat.S_ISREG(info.st_mode) or info.st_size > FILE_BYTES_LIMIT:
            return False
        if info.st_nlink > 1:
            return False  # another name for an inode that may live outside the projection
        if budget[0] + info.st_size > TOTAL_BYTES_LIMIT:
            return False
        try:
            copied = _write_temp(src, dst_dir, tmp, info)
        except _StageError:
            _unlink_quiet(tmp, dst_dir)
            raise
        if copied is None:
            _unlink_quiet(tmp, dst_dir)
            return False  # the source grew past the size limit
        try:
            os.rename(tmp, name, src_dir_fd=dst_dir, dst_dir_fd=dst_dir)
        except OSError as exc:
            _unlink_quiet(tmp, dst_dir)
            raise _StageError(exc.errno, "rename failed") from exc
        budget[0] += copied
        return True
    except OSError:
        _unlink_quiet(tmp, dst_dir)
        raise
    finally:
        os.close(src)


def _write_temp(src: int, dst_dir: int, tmp: str, info: os.stat_result) -> int | None:
    try:
        out = os.open(
            tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dst_dir
        )
    except OSError as exc:
        raise _StageError(exc.errno, "cannot create the copy") from exc
    copied = 0
    try:
        while True:
            chunk = os.read(src, _CHUNK)
            if not chunk:
                break
            copied += len(chunk)
            if copied > FILE_BYTES_LIMIT:
                return None
            try:
                remaining = memoryview(chunk)
                while remaining:
                    written = os.write(out, remaining)
                    if not written:
                        raise OSError(errno.EIO, "write made no progress")
                    remaining = remaining[written:]
            except OSError as exc:
                raise _StageError(exc.errno, "write failed") from exc
        try:
            os.fchmod(out, stat.S_IMODE(info.st_mode) & 0o700 | 0o600)
        except OSError as exc:
            raise _StageError(exc.errno, "fchmod failed") from exc
        return copied
    finally:
        os.close(out)


def _unlink_quiet(name: str, dir_fd: int) -> None:
    try:
        os.unlink(name, dir_fd=dir_fd)
    except OSError:
        pass


def _copy_dir(src_fd: int, dst_fd: int, budget: list[int], depth: int = 0) -> int:
    """Copy regular files and real directories from ``src_fd`` into ``dst_fd``."""
    if depth > _MAX_DEPTH:
        return 0
    count = 0
    for name in sorted(os.listdir(src_fd)):
        mode = os.stat(name, dir_fd=src_fd, follow_symlinks=False).st_mode
        if stat.S_ISDIR(mode):
            if name not in EXCLUDED_DIRS:
                count += _copy_subdir(src_fd, dst_fd, name, budget, depth)
        elif stat.S_ISREG(mode):
            count += _copy_file(src_fd, dst_fd, name, budget)
    return count


def _copy_subdir(src_fd: int, dst_fd: int, name: str, budget: list[int], depth: int) -> int:
    try:
        sub_src = os.open(name, _DIR_FLAGS, dir_fd=src_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            return 0  # swapped for a symlink or a file since the stat
        raise
    try:
        try:
            os.mkdir(name, _DIR_MODE, dir_fd=dst_fd)
        except FileExistsError:
            pass
        try:
            sub_dst = os.open(name, _DIR_FLAGS, dir_fd=dst_fd)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                return 0  # restore never follows a symlink already in the projection
            raise
        try:
            return _copy_dir(sub_src, sub_dst, budget, depth + 1)
        finally:
            os.close(sub_dst)
    finally:
        os.close(sub_src)


def _open_chain(root: Path, *names: str) -> int:
    """A directory fd for ``root/names...``, never following a symlink below ``root``."""
    fd = os.open(root, _DIR_FLAGS)
    try:
        for name in names:
            nxt = os.open(name, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except OSError:
        os.close(fd)
        raise
    return fd


def _read_metadata(snapshot_fd: int, name: str) -> str | None:
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=snapshot_fd)
    except OSError:
        return None
    try:
        return os.read(fd, 64).decode("ascii", "replace").strip()
    finally:
        os.close(fd)


def _aside(store_root: Path, lineage: str) -> Path:
    """Where the previous snapshot waits during a swap; outside the lineage namespace."""
    return store_root / DEV_DIR / _STAGE_DIR / f"old-{_segment(lineage)}"


def _recover(store_root: Path, lineage: str) -> None:
    """Put the aside copy back if a swap died between its two renames. Hold the lock."""
    final = snapshot_path(store_root, lineage)
    aside = _aside(store_root, lineage)
    if os.path.lexists(aside) and not os.path.lexists(final):
        _private_dir(final.parent)
        os.rename(aside, final)


def _publish(stage: Path, final: Path, aside: Path) -> None:
    """Swap ``stage`` in for ``final``, keeping the old one at ``aside`` until it is done.

    A failure puts the previous snapshot back. If the process dies between the two renames,
    ``_recover`` restores the aside copy on the next operation."""
    if os.path.lexists(aside):
        shutil.rmtree(aside)
    moved = False
    try:
        if os.path.lexists(final):
            os.rename(final, aside)
            moved = True
        os.rename(stage, final)
    except OSError:
        if moved:
            os.rename(aside, final)  # if even this fails the aside copy stays for _recover
        raise
    shutil.rmtree(aside, ignore_errors=True)


def save_author_tree(
    projection: Path,
    store_root: Path,
    lineage: str,
    generation: str,
    *,
    base: str = "",
    allowed: Callable[[], bool] = lambda: True,
) -> int | None:
    """Replace the stored snapshot of ``lineage``; the file count, or ``None`` if not saved.

    Any failure to write the copy aborts the save and leaves the previous snapshot."""
    if not _GENERATION.fullmatch(generation):
        return None
    with _locked(store_root):
        if not allowed():
            return None
        try:
            src_fd = os.open(projection, _DIR_FLAGS)
        except OSError:
            return None
        stage_root = _private_dir(store_root / DEV_DIR / _STAGE_DIR)
        stage = Path(tempfile.mkdtemp(prefix="s-", dir=stage_root))
        try:
            _recover(store_root, lineage)
            (stage / _TREE).mkdir(mode=_DIR_MODE)
            dst_fd = os.open(stage / _TREE, _DIR_FLAGS)
            try:
                files = _copy_dir(src_fd, dst_fd, [0])
            finally:
                os.close(dst_fd)
            (stage / _GENERATION_FILE).write_text(generation, encoding="ascii")
            (stage / _BASE_FILE).write_text(base, encoding="ascii")
            final = snapshot_path(store_root, lineage)
            _private_dir(final.parent)
            _publish(stage, final, _aside(store_root, lineage))
            return files
        finally:
            os.close(src_fd)
            shutil.rmtree(stage, ignore_errors=True)


def restore_author_tree(
    store_root: Path,
    lineage: str,
    generation: str,
    projection: Path,
    *,
    base: str = "",
    allowed: Callable[[], bool] = lambda: True,
) -> int:
    """Lay the snapshot over ``projection`` if it belongs to ``generation``; the file count."""
    with _locked(store_root):
        if not allowed():
            return 0
        _recover(store_root, lineage)
        try:
            snap_fd = _open_chain(store_root, DEV_DIR, AUTHOR_DIR, _segment(lineage))
        except OSError:
            return 0
        try:
            if _read_metadata(snap_fd, _GENERATION_FILE) != generation:
                return 0  # fail closed: a draft of another session is never restored
            saved_base = _read_metadata(snap_fd, _BASE_FILE)
            if saved_base != base:
                raise RuntimeError(
                    "the saved author draft has a different projection base: "
                    f"start fresh, or check out {saved_base or 'its original base'}"
                )
            try:
                src_fd = os.open(_TREE, _DIR_FLAGS, dir_fd=snap_fd)
            except OSError:
                return 0
            try:
                dst_fd = os.open(projection, _DIR_FLAGS)
                try:
                    return _copy_dir(src_fd, dst_fd, [0])
                finally:
                    os.close(dst_fd)
            finally:
                os.close(src_fd)
        finally:
            os.close(snap_fd)


def clear_author_tree(
    store_root: Path, lineage: str, *, allowed: Callable[[], bool] = lambda: True
) -> None:
    """Drop the snapshot of ``lineage``; raises ``OSError`` if it cannot be removed.

    ``allowed`` is checked under the lock, so a caller holding a stale view of the lineage
    (an older generation) clears nothing."""
    with _locked(store_root):
        if not allowed():
            return
        for path in (snapshot_path(store_root, lineage), _aside(store_root, lineage)):
            if path.is_symlink():
                path.unlink()
            elif os.path.lexists(path):
                shutil.rmtree(path)


__all__ = ["clear_author_tree", "restore_author_tree", "save_author_tree", "snapshot_path"]
