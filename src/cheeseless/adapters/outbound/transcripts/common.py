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


def _regular_files(directory: Path, suffix: str, prefix: str = "") -> Iterator[Path]:
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if name.startswith(prefix) and name.endswith(suffix):
            if entry.is_file(follow_symlinks=False):
                yield Path(entry.path)


def _subdirs(directory: Path) -> Iterator[Path]:
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return
    for entry in entries:
        if entry.is_dir(follow_symlinks=False):
            yield Path(entry.path)


def newest(paths: Iterator[Path]) -> Path | None:
    best: tuple[float, Path] | None = None
    for path in paths:
        try:
            mtime = path.lstat().st_mtime
        except OSError:
            continue
        if best is None or mtime > best[0]:
            best = (mtime, path)
    return best[1] if best else None


def _real_dirs(home: Path, *parts: str) -> Path | None:
    """``home/<parts...>`` only when every component is a real directory, never a symlink."""
    current = home
    for part in parts:
        current = current / part
        try:
            mode = current.lstat().st_mode
        except OSError:
            return None
        if not stat.S_ISDIR(mode):
            return None
    return current


def find_claude(home: Path) -> Path | None:
    """Newest ``<home>/.claude/projects/<project>/*.jsonl`` regular file."""
    root = _real_dirs(home, ".claude", "projects")
    if root is None:
        return None
    return newest(f for project in _subdirs(root) for f in _regular_files(project, ".jsonl"))


def find_codex(home: Path) -> Path | None:
    """Newest ``<home>/.codex/sessions/Y/M/D/rollout-*.jsonl`` regular file."""
    root = _real_dirs(home, ".codex", "sessions")
    if root is None:
        return None
    return newest(
        f
        for year in _subdirs(root)
        for month in _subdirs(year)
        for day in _subdirs(month)
        for f in _regular_files(day, ".jsonl", "rollout-")
    )
