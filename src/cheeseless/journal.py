"""The append-only log of one task: the only thing that has to survive a crash.

One line is one finished step with all its events, written and synced together. A step that
was interrupted leaves no line, or half a line that is dropped on the next open, so a resumed
run repeats it from the files on disk instead of trusting a half-recorded result.
"""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from cheeseless.state import Event


class JournalError(RuntimeError):
    """The journal is damaged in the middle, or another run holds it."""


def _private(path: str, flags: int) -> int:
    """An opener that creates a missing file for its owner only."""
    return os.open(path, flags | os.O_CREAT, 0o600)


class Journal:
    def __init__(self, path: Path) -> None:
        self.path = path

    def lines(self) -> Iterator[dict[str, Any]]:
        """Every complete line, oldest first."""
        if not self.path.exists():
            return
        raw = self.path.read_bytes()
        complete = raw[: raw.rfind(b"\n") + 1]
        for number, line in enumerate(complete.splitlines(), 1):
            try:
                entry = dict(json.loads(line))
                entry["events"] = [dict(event) for event in entry["events"]]
            except (ValueError, TypeError, KeyError) as exc:
                raise JournalError(
                    f"{self.path}: line {number} is damaged ({exc!r}). Delete it and every line "
                    "after it: the task then goes on from the last step that is left"
                ) from exc
            yield entry

    def events(self) -> list[Event]:
        return [event for line in self.lines() for event in line["events"]]

    def append(self, step: str, events: Sequence[Event]) -> dict[str, Any]:
        """Record one step. Processes that append at the same time wait for each other."""
        line = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "step": step,
            "events": list(events),
        }
        # surrogatepass: text may quote a file name that is not UTF-8, and must not stop the task.
        data = json.dumps(line, ensure_ascii=False).encode(errors="surrogatepass") + b"\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "r+b", opener=_private) as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.truncate(handle.read().rfind(b"\n") + 1)  # half a line left by a crash
            handle.seek(0, os.SEEK_END)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        return line


@contextmanager
def exclusive(path: Path) -> Iterator[TextIO]:
    """One run per task: hold the lock at ``path``, or raise :class:`JournalError`.

    The lock belongs to the open file, not to this process. A child that is handed the yielded
    file (``pass_fds``) holds it as well, and the kernel frees it when the last of them closes the
    file or dies. So leaving the context only closes the file: unlocking it would take the lock
    away from the child. Whoever hands it to a child writes that child's pid into the file, and
    only then there is one: who else holds it is nobody to be stopped.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "r+", opener=_private) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise JournalError(
                "another run of this task is active: wait for it, or stop it"
            ) from exc
        handle.truncate()
        yield handle
