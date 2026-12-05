"""Host-only ``role-events`` output: the stored role-event-v1 lines, oldest first (ADR 0031).

Read-only by construction: the only port it touches is ``RoleLogReader``, which has no write
method. The lines were encoded, redacted and bounded when the host tailer stored them, so
this viewer prints them verbatim and never parses a transcript.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import TextIO

from cheeseless.domain.role_log import Entry, after, next_seq, tail
from cheeseless.ports.role_log import RoleLogReader
from cheeseless.ports.store import StoreError

DEFAULT_LIMIT = 500
EXIT_OK = 0
EXIT_ERROR_LINE = 1
EXIT_NO_LOG = 3
EXIT_INTERRUPTED = 130
_ERROR_LINE = "cheeseless role-events: cannot read the role log\n"
_FINAL_STATUSES = frozenset({"exited", "no_transcript"})


def run_role_events(
    port: RoleLogReader,
    lineage: str,
    role: str,
    *,
    follow: bool,
    interval: float,
    out: TextIO,
    err: TextIO,
    sleep: Callable[[float], None],
    limit: int = DEFAULT_LIMIT,
    max_polls: int | None = None,
) -> int:
    """Print the role's events and return the exit code.

    Without ``follow`` the newest ``limit`` events are printed: exit 3 (and no output) when
    no log exists yet, 0 otherwise. With ``follow`` the viewer waits for the log, replays the
    newest ``limit`` events, then prints every later event as it is stored; it exits 0 once
    the stream ends (an ``exited`` or ``no_transcript`` status) and 1 if the log vanishes
    after it was seen. ``max_polls`` bounds the polls (tests only).

    A closed pipe exits 0 and an interrupt exits 130, both silently. Any store, OS or value
    error becomes one fixed stderr line and exit 1: no message or path is ever printed.
    """
    try:
        if follow:
            return _follow(port, lineage, role, interval, out, err, sleep, limit, max_polls)
        entries = port.read(lineage, role)
        if entries is None:
            return EXIT_NO_LOG
        _emit(out, tail(entries, limit))
        return EXIT_OK
    except BrokenPipeError:
        return EXIT_OK
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    except (OSError, ValueError, StoreError):
        return _fixed_error(err)


def _follow(
    port: RoleLogReader,
    lineage: str,
    role: str,
    interval: float,
    out: TextIO,
    err: TextIO,
    sleep: Callable[[float], None],
    limit: int,
    max_polls: int | None,
) -> int:
    last = 0
    seen = False
    polls = 0
    while max_polls is None or polls < max_polls:
        polls += 1
        entries = port.read(lineage, role)
        if entries is None and seen:
            return _fixed_error(err)  # the log was seen and is gone: never keep waiting
        if entries is not None:
            if next_seq(entries) - 1 < last:
                last = 0  # the counter restarted, so this is a new log: show it from its start
            fresh = after(entries, last) if seen else tail(entries, limit)
            seen = True
            _emit(out, fresh)
            last = max(last, entries[-1].seq) if entries else last
            if fresh and _is_final(fresh[-1]):
                return EXIT_OK
        sleep(interval)
    return EXIT_OK


def _is_final(entry: Entry) -> bool:
    try:
        body = json.loads(entry.line)
    except ValueError:
        return False
    return (
        isinstance(body, dict)
        and body.get("kind") == "status"
        and body.get("status") in _FINAL_STATUSES
    )


def _emit(out: TextIO, entries: Sequence[Entry]) -> None:
    for entry in entries:
        out.write(entry.line + "\n")
    out.flush()


def _fixed_error(err: TextIO) -> int:
    try:
        err.write(_ERROR_LINE)
        err.flush()
    except OSError:
        pass  # stderr itself is broken; the exit code is all that is left to report
    return EXIT_ERROR_LINE
