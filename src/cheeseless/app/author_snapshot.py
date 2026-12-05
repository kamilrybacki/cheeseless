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


def _copy_file(src_dir: int, dst_dir: int, name: str, budget: list[int]) -> bool:
    try:
        src = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=src_dir
        )
    except OSError:
        return False
    tmp = f".chz-{secrets.token_hex(8)}"
    try:
        info = os.fstat(src)
        if not stat.S_ISREG(info.st_mode) or info.st_size > FILE_BYTES_LIMIT:
            return False
        if info.st_nlink > 1:
            return False  # another name for an inode that may live outside the projection
        if budget[0] + info.st_size > TOTAL_BYTES_LIMIT:
            return False
        out = os.open(
            tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dst_dir
        )
        try:
            copied = 0
            while chunk := os.read(src, _CHUNK):
                copied += len(chunk)
                if copied > FILE_BYTES_LIMIT:
                    raise OSError("file grew past the size limit")
                os.write(out, chunk)
            os.fchmod(out, stat.S_IMODE(info.st_mode) & 0o700 | 0o600)
        finally:
            os.close(out)
        os.rename(tmp, name, src_dir_fd=dst_dir, dst_dir_fd=dst_dir)
        budget[0] += copied
        return True
    except OSError:
        try:
            os.unlink(tmp, dir_fd=dst_dir)
        except OSError:
            pass
        return False
    finally:
        os.close(src)


def _copy_dir(src_fd: int, dst_fd: int, budget: list[int], depth: int = 0) -> int:
    """Copy regular files and real directories from ``src_fd`` into ``dst_fd``."""
    if depth > _MAX_DEPTH:
        return 0
    count = 0
    for name in sorted(os.listdir(src_fd)):
        try:
            mode = os.stat(name, dir_fd=src_fd, follow_symlinks=False).st_mode
        except OSError:
            continue
        if stat.S_ISDIR(mode):
            if name not in EXCLUDED_DIRS:
                count += _copy_subdir(src_fd, dst_fd, name, budget, depth)
        elif stat.S_ISREG(mode):
            count += _copy_file(src_fd, dst_fd, name, budget)
    return count


def _copy_subdir(src_fd: int, dst_fd: int, name: str, budget: list[int], depth: int) -> int:
    try:
        sub_src = os.open(name, _DIR_FLAGS, dir_fd=src_fd)
    except OSError:
        return 0  # swapped for a symlink or a file since the stat
    try:
        try:
            os.mkdir(name, _DIR_MODE, dir_fd=dst_fd)
        except FileExistsError:
            pass
        try:
            sub_dst = os.open(name, _DIR_FLAGS, dir_fd=dst_fd)
        except OSError:
            return 0  # a symlink or a file sits where the directory belongs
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


def _read_generation(snapshot_fd: int) -> str | None:
    try:
        fd = os.open(
            _GENERATION_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=snapshot_fd
        )
    except OSError:
        return None
    try:
        return os.read(fd, 64).decode("ascii", "replace").strip()
    finally:
        os.close(fd)


def _publish(stage: Path, final: Path, trash: Path) -> None:
    """Rename ``stage`` over ``final``; if that fails, put the previous snapshot back.

    Raises ``_KeepTrash`` when even that fails, so the caller leaves the old snapshot on disk."""
    moved = False
    try:
        if os.path.lexists(final):
            os.rename(final, trash / "old")
            moved = True
        os.rename(stage, final)
    except OSError:
        if moved:
            try:
                os.rename(trash / "old", final)
            except OSError as exc:
                raise _KeepTrash from exc
        raise


class _KeepTrash(OSError):
    """The previous snapshot could not be put back and must not be deleted."""


def save_author_tree(
    projection: Path,
    store_root: Path,
    lineage: str,
    generation: str,
    *,
    allowed: Callable[[], bool] = lambda: True,
) -> int | None:
    """Replace the stored snapshot of ``lineage``; the file count, or ``None`` if not saved."""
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
        trash = Path(tempfile.mkdtemp(prefix="t-", dir=stage_root))
        discard_trash = True
        try:
            (stage / _TREE).mkdir(mode=_DIR_MODE)
            dst_fd = os.open(stage / _TREE, _DIR_FLAGS)
            try:
                files = _copy_dir(src_fd, dst_fd, [0])
            finally:
                os.close(dst_fd)
            (stage / _GENERATION_FILE).write_text(generation, encoding="ascii")
            final = snapshot_path(store_root, lineage)
            _private_dir(final.parent)
            _publish(stage, final, trash)
            return files
        except _KeepTrash:
            discard_trash = False
            raise
        finally:
            os.close(src_fd)
            shutil.rmtree(stage, ignore_errors=True)
            if discard_trash:
                shutil.rmtree(trash, ignore_errors=True)


def restore_author_tree(
    store_root: Path,
    lineage: str,
    generation: str,
    projection: Path,
    *,
    allowed: Callable[[], bool] = lambda: True,
) -> int:
    """Lay the snapshot over ``projection`` if it belongs to ``generation``; the file count."""
    with _locked(store_root):
        if not allowed():
            return 0
        try:
            snap_fd = _open_chain(store_root, DEV_DIR, AUTHOR_DIR, _segment(lineage))
        except OSError:
            return 0
        try:
            if _read_generation(snap_fd) != generation:
                return 0  # fail closed: a draft of another session is never restored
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


def clear_author_tree(store_root: Path, lineage: str) -> None:
    """Drop the snapshot of ``lineage``; raises ``OSError`` if it cannot be removed."""
    with _locked(store_root):
        final = snapshot_path(store_root, lineage)
        if final.is_symlink():
            final.unlink()
        elif os.path.lexists(final):
            shutil.rmtree(final)


__all__ = ["clear_author_tree", "restore_author_tree", "save_author_tree", "snapshot_path"]
