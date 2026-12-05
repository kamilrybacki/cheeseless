"""Shared pieces of the transcript adapters (ADR 0031): JSON decoding, unknown-record
drafts and the symlink-safe transcript finder. Nothing here reads outside a given HOME."""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cheeseless.domain.role_events import Draft, status, valid_ts

_KIND_CHARS = re.compile(r"[^A-Za-z0-9_.-]")
_KIND_MAX = 32


@dataclass(frozen=True, slots=True)
class TranscriptFormat:
    """One harness's transcript layout: how to find the file and how to read a record."""

    name: str
    parse: Callable[[str], list[Draft]]
    find: Callable[[Path], Path | None]


def decode(record: str) -> dict[str, Any] | None:
    try:
        value = json.loads(record)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def unknown(record: str, kind: object) -> list[Draft]:
    """A status draft that names only the record kind and its byte size, never content."""
    label = _KIND_CHARS.sub("", kind)[:_KIND_MAX] if isinstance(kind, str) else ""
    detail = f"type={label or 'unknown'} size={len(record.encode('utf-8', 'replace'))}"
    return [status("unknown_record", detail)]


def stamp(record: dict[str, Any]) -> str | None:
    value = record.get("timestamp")
    return value if valid_ts(value) else None


def text_of(value: object) -> str:
    return value if isinstance(value, str) else ""


MAX_DIR_ENTRIES = 1000  # directory entries examined per directory
MAX_TOTAL_ENTRIES = 20000  # entries examined per find, across all directories
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _open_child(parent_fd: int, name: str) -> int | None:
    """Open ``name`` under ``parent_fd`` as a directory, refusing a symlink at that component."""
    try:
        return os.open(name, _DIR_FLAGS, dir_fd=parent_fd)
    except OSError:
        return None


def open_dir_chain(home: Path, parts: tuple[str, ...]) -> int | None:
    """An fd for ``home/<parts...>``, opened one component at a time with ``O_NOFOLLOW``.

    ``home`` itself is the trusted root. The caller closes the returned fd.
    """
    try:
        fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return None
    for part in parts:
        child = _open_child(fd, part)
        os.close(fd)
        if child is None:
            return None
        fd = child
    return fd


def open_regular_file(home: Path, parts: tuple[str, ...]) -> int | None:
    """Read-only fd for the file ``home/<parts...>``, no symlink followed at any component."""
    dir_fd = open_dir_chain(home, parts[:-1])
    if dir_fd is None:
        return None
    try:
        return os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd
        )
    except OSError:
        return None
    finally:
        os.close(dir_fd)


def _entries(fd: int, budget: list[int]) -> Iterator[os.DirEntry[str]]:
    """At most ``MAX_DIR_ENTRIES`` entries of the directory ``fd`` (and the shared budget)."""
    try:
        with os.scandir(fd) as scan:
            for index, entry in enumerate(scan):
                if index >= MAX_DIR_ENTRIES or budget[0] <= 0:
                    return
                budget[0] -= 1
                yield entry
    except OSError:
        return


def _candidates(
    fd: int, trail: tuple[str, ...], levels: int, suffix: str, prefix: str, budget: list[int]
) -> Iterator[tuple[tuple[str, ...], float]]:
    """Regular files ``levels`` real directories below ``fd`` as (path parts, mtime)."""
    for entry in _entries(fd, budget):
        name = entry.name
        if levels:
            if not entry.is_dir(follow_symlinks=False):
                continue
            child = _open_child(fd, name)
            if child is None:
                continue
            try:
                yield from _candidates(child, (*trail, name), levels - 1, suffix, prefix, budget)
            finally:
                os.close(child)
        elif name.startswith(prefix) and name.endswith(suffix):
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield (*trail, name), info.st_mtime


def _newest(
    home: Path, root: tuple[str, ...], levels: int, suffix: str, prefix: str = ""
) -> Path | None:
    fd = open_dir_chain(home, root)
    if fd is None:
        return None
    best: tuple[float, tuple[str, ...]] | None = None
    try:
        for parts, mtime in _candidates(fd, root, levels, suffix, prefix, [MAX_TOTAL_ENTRIES]):
            if best is None or mtime > best[0]:
                best = (mtime, parts)
    finally:
        os.close(fd)
    return home.joinpath(*best[1]) if best else None


def find_claude(home: Path) -> Path | None:
    """Newest ``<home>/.claude/projects/<project>/*.jsonl`` regular file."""
    return _newest(home, (".claude", "projects"), 1, ".jsonl")


def find_codex(home: Path) -> Path | None:
    """Newest ``<home>/.codex/sessions/Y/M/D/rollout-*.jsonl`` regular file."""
    return _newest(home, (".codex", "sessions"), 3, ".jsonl", "rollout-")
