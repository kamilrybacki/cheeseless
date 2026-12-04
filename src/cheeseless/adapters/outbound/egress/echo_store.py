"""Persistence of echo-exemption hashes (ADR 0007).

The file holds one 16-hex-digit k-gram hash per line and nothing else: no bytes,
no fingerprint text, no literal forms. Several proxies may share one file, so every
save takes an exclusive ``flock`` on a sibling lock file, merges the on-disk set with
the caller's set (a learned hash is never dropped), and writes a unique temp file
(0600, fsync) that is atomically replaced. A reader never sees a half-written set.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_HASH_LINE = re.compile(r"[0-9a-f]{16}")
_FILE_MODE = 0o600
_DIR_MODE = 0o700


def load_echo_hashes(path: Path) -> frozenset[int]:
    """The stored hashes; a missing file is an empty set, malformed lines are skipped."""
    try:
        text = path.read_bytes().decode("ascii", "replace")
    except FileNotFoundError:
        return frozenset()
    hashes = {int(line, 16) for line in text.splitlines() if _HASH_LINE.fullmatch(line)}
    return frozenset(hashes)


def save_echo_hashes(path: Path, hashes: frozenset[int]) -> frozenset[int]:
    """Merge ``hashes`` into ``path`` under a lock and return the stored union, mode 0600."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=_DIR_MODE)
    with _exclusive(path):
        merged = load_echo_hashes(path) | hashes
        _write_atomic(path, merged)
    return merged


@contextmanager
def _exclusive(path: Path) -> Iterator[None]:
    """Hold an exclusive advisory lock on ``<path>.lock`` for the duration of the block."""
    lock_fd = os.open(path.with_name(f"{path.name}.lock"), os.O_RDWR | os.O_CREAT, _FILE_MODE)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(lock_fd)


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
