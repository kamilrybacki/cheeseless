"""Keep the implementer's work when a DLP teardown is about to delete the projection.

The projection is a throwaway directory. A fatal DLP hit kills the agent and the host
removes the projection, so hours of work vanish. ``preserve_projection`` copies the agent
visible working tree to ``<store root>/dev/preserved/<lineage>/<timestamp>/`` first.

The copy never follows a symlink and skips every non-regular file, so a hostile tree
cannot reach outside the projection. Directories are 0700 and files lose their group and
other bits. It copies tree content only: nothing here reads, logs or returns file bytes.
It is deliberately NOT restored automatically (see ADR 0007): the tree may hold the very
bytes that tripped the filter, and putting them back would re-create the kill loop.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

PRESERVED_DIR = "preserved"
DEV_DIR = "dev"
# Never copied: environments, caches and the throwaway repository the projection was born with.
EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".cache",
    }
)
FILE_BYTES_LIMIT = 8 * 1024 * 1024
TOTAL_BYTES_LIMIT = 256 * 1024 * 1024
_DIR_MODE = 0o700
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]")


@dataclass(frozen=True, slots=True)
class Preserved:
    path: Path
    files: int
    skipped: int


def _segment(value: str) -> str:
    """One path segment from an arbitrary lineage id; never empty, never a traversal."""
    cleaned = _SAFE_NAME.sub("_", value).lstrip(".")
    return cleaned[:128] or "unknown"


def _new_destination(root: Path, lineage: str, now: datetime) -> Path:
    parent = root / DEV_DIR / PRESERVED_DIR / _segment(lineage)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    for step in range(100):
        name = stamp if step == 0 else f"{stamp}-{step}"
        target = parent / name
        for ancestor in (root / DEV_DIR, root / DEV_DIR / PRESERVED_DIR, parent):
            try:
                ancestor.mkdir(mode=_DIR_MODE)
            except FileExistsError:
                pass
        try:
            target.mkdir(mode=_DIR_MODE)
        except FileExistsError:
            continue
        return target
    raise FileExistsError("no free preservation directory name")


def _copy_tree(source: Path, dest: Path) -> tuple[int, int]:
    files = skipped = total = 0
    for current, dirs, names in os.walk(source, followlinks=False):
        here = Path(current)
        rel = here.relative_to(source)
        # os.walk lists symlinked directories in ``dirs``; they are skipped, not entered.
        keep = []
        for name in sorted(dirs):
            path = here / name
            if name in EXCLUDED_DIRS or path.is_symlink():
                skipped += 0 if name in EXCLUDED_DIRS else 1
                continue
            keep.append(name)
            (dest / rel / name).mkdir(mode=_DIR_MODE, exist_ok=True)
        dirs[:] = keep
        for name in sorted(names):
            path = here / name
            try:
                info = path.lstat()
            except OSError:
                skipped += 1
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_size > FILE_BYTES_LIMIT:
                skipped += 1
                continue
            if total + info.st_size > TOTAL_BYTES_LIMIT:
                skipped += 1
                continue
            target = dest / rel / name
            try:
                shutil.copyfile(path, target, follow_symlinks=False)
                os.chmod(target, stat.S_IMODE(info.st_mode) & 0o700 | 0o600)
            except OSError:
                skipped += 1
                continue
            total += info.st_size
            files += 1
    return files, skipped


def preserve_projection(
    projection: Path,
    store_root: Path,
    lineage: str,
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Preserved | None:
    """Copy ``projection`` under the store; ``None`` when there is nothing to keep."""
    if projection.is_symlink() or not projection.is_dir():
        return None
    destination = _new_destination(store_root, lineage, now())
    files, skipped = _copy_tree(projection, destination)
    return Preserved(destination, files, skipped)


__all__ = ["Preserved", "preserve_projection"]
