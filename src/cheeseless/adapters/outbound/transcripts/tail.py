"""Incremental reader of one transcript file (ADR 0031).

Each poll re-finds the transcript (a harness may start a new session file), opens it with
``O_NOFOLLOW`` and checks it is a regular file, then reads at most ``MAX_READ_BYTES`` of new
data. Only complete lines are returned. A record larger than ``MAX_RECORD_BYTES`` is never
buffered: it is skipped and reported by size only, so a hostile or runaway transcript cannot
grow host memory.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path

from cheeseless.ports.transcript import Record

MAX_RECORD_BYTES = 1024 * 1024
MAX_READ_BYTES = 1024 * 1024


class FileTail:
    def __init__(self, home: Path, find: Callable[[Path], Path | None]) -> None:
        self._home = home
        self._find = find
        self._path: Path | None = None
        self._offset = 0
        self._buffer = b""
        self._skipped = 0  # bytes of an oversized record discarded so far; 0 = not skipping
        self._found = False

    @property
    def found(self) -> bool:
        return self._found

    def poll(self) -> list[Record]:
        path = self._find(self._home)
        if path is None:
            return []
        if path != self._path:
            self._path, self._offset, self._buffer, self._skipped = path, 0, b"", 0
        data = self._read_new(path)
        if data is None:
            return []
        self._found = True
        return self._split(data)

    def _read_new(self, path: Path) -> bytes | None:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError:
            return None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return None
            if info.st_size < self._offset:  # truncated or replaced: start over
                self._offset, self._buffer, self._skipped = 0, b"", 0
            os.lseek(fd, self._offset, os.SEEK_SET)
            data = os.read(fd, MAX_READ_BYTES)
        except OSError:
            return None
        finally:
            os.close(fd)
        self._offset += len(data)
        return data

    def _split(self, data: bytes) -> list[Record]:
        out: list[Record] = []
        pieces = data.split(b"\n")
        last = len(pieces) - 1
        for index, piece in enumerate(pieces):
            complete = index < last
            record = self._feed(piece, complete)
            if record is not None:
                out.append(record)
        return out

    def _feed(self, piece: bytes, complete: bool) -> Record | None:
        if self._skipped:
            self._skipped += len(piece)
            return self._finish_skip() if complete else None
        line = self._buffer + piece
        if len(line) > MAX_RECORD_BYTES:
            self._buffer, self._skipped = b"", len(line)
            return self._finish_skip() if complete else None
        if not complete:
            self._buffer = line
            return None
        self._buffer = b""
        text = line.decode("utf-8", "replace").strip()
        return text or None

    def _finish_skip(self) -> int:
        size, self._skipped = self._skipped, 0
        return size
