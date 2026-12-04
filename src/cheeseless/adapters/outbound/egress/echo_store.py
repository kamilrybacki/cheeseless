"""Persistence of echo-exemption hashes (ADR 0007).

The file holds one 16-hex-digit k-gram hash per line and nothing else: no bytes,
no fingerprint text, no literal forms. It is written 0600 via a temp file and an
atomic replace, so a reader never sees a half-written set.
"""

from __future__ import annotations

import os
import re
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


def save_echo_hashes(path: Path, hashes: frozenset[int]) -> None:
    """Atomically replace ``path`` with the hex form of ``hashes``, mode 0600."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=_DIR_MODE)
    body = "".join(f"{value:016x}\n" for value in sorted(hashes)).encode("ascii")
    temp = path.with_name(f"{path.name}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, _FILE_MODE)
    with os.fdopen(fd, "wb") as handle:
        os.fchmod(handle.fileno(), _FILE_MODE)
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
