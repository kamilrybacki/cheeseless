"""Persistence of echo-exemption hashes (ADR 0007).

The file holds one 16-hex-digit k-gram hash per line and nothing else: no bytes,
no fingerprint text, no literal forms. Several proxies may share one file, so every
save takes an exclusive ``flock`` on a sibling lock file, merges the on-disk set with
the caller's set (a learned hash is never dropped), and writes a unique temp file
(0600, fsync) that is atomically replaced. A reader never sees a half-written set.

Every path is opened with ``O_NOFOLLOW`` and checked with ``lstat``/``fstat``: the
directory, the data file and the lock file must be owned by this user and must not
be group- or other-writable. A load that fails these checks returns an empty set (no
exemptions, fail closed). A save that fails them raises ``EchoStoreUnsafe`` and never
writes through a symlink.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_HASH_LINE = re.compile(r"[0-9a-f]{16}")
_FILE_MODE = 0o600
_DIR_MODE = 0o700
_UNSAFE_WRITE = stat.S_IWGRP | stat.S_IWOTH
_NOFOLLOW = os.O_NOFOLLOW


class EchoStoreUnsafe(OSError):
    """The echo store is a symlink, not owned by this user, or group/other-writable."""


def load_echo_hashes(path: Path) -> frozenset[int]:
    """The stored hashes; a missing file is an empty set, malformed lines are skipped.

    An unsafe store (symlink, foreign owner, group/other-writable) loads as empty so
    that no exemption is ever granted from a file this user cannot vouch for.
    """
    try:
        return _read_strict(path)
    except EchoStoreUnsafe:
        return frozenset()


def save_echo_hashes(path: Path, hashes: frozenset[int]) -> frozenset[int]:
    """Merge ``hashes`` into ``path`` under a lock and return the stored union, mode 0600.

    Raises ``EchoStoreUnsafe`` (an ``OSError``) instead of writing into an unsafe store.
    """
    _ensure_directory(path.parent)
    with _exclusive(path):
        merged = _read_strict(path) | hashes
        _write_atomic(path, merged)
    return merged


def _verify(info: os.stat_result, *, directory: bool, label: str) -> None:
    kind_ok = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    owned = info.st_uid == os.getuid()
    if not kind_ok or not owned or info.st_mode & _UNSAFE_WRITE:
        expected = "directory" if directory else "regular file"
        raise EchoStoreUnsafe(f"echo store {label} is not a private {expected} owned by this user")


def _ensure_directory(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True, mode=_DIR_MODE)
    _verify(os.lstat(directory), directory=True, label="directory")


def _read_strict(path: Path) -> frozenset[int]:
    try:
        _verify(os.lstat(path.parent), directory=True, label="directory")
    except FileNotFoundError:
        return frozenset()
    try:
        fd = os.open(path, os.O_RDONLY | _NOFOLLOW)
    except FileNotFoundError:
        return frozenset()
    except OSError as exc:
        raise EchoStoreUnsafe(f"echo store file cannot be opened safely: {exc.errno}") from exc
    with os.fdopen(fd, "rb") as handle:
        _verify(os.fstat(handle.fileno()), directory=False, label="file")
        text = handle.read().decode("ascii", "replace")
    return frozenset(int(line, 16) for line in text.splitlines() if _HASH_LINE.fullmatch(line))


@contextmanager
def _exclusive(path: Path) -> Iterator[None]:
    """Hold an exclusive advisory lock on ``<path>.lock`` for the duration of the block."""
    lock_path = path.with_name(f"{path.name}.lock")
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | _NOFOLLOW, _FILE_MODE)
    except OSError as exc:
        raise EchoStoreUnsafe(f"echo store lock cannot be opened safely: {exc.errno}") from exc
    try:
        _verify(os.fstat(fd), directory=False, label="lock file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _write_atomic(path: Path, hashes: frozenset[int]) -> None:
    body = "".join(f"{value:016x}\n" for value in sorted(hashes)).encode("ascii")
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), _FILE_MODE)
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp)
        raise
