"""Keep the dev author's working tree across a stop and ``cheeseless dev --resume``.

The author projection is a throwaway directory, so work the author had not yet committed
(a half-written contract above all) vanished with it. ``save_author_tree`` copies the
agent-visible tree to ``<store root>/dev/author/<lineage>/`` when the session ends, and
``restore_author_tree`` lays it over the fresh projection of the next author session of the
same lineage (ADR 0013).

Only the author's own tree is ever stored here, keyed by lineage, in the trusted store that
no sandbox mounts. Nothing reads it back for an implementer: the coder's projection is built
from the frozen tree alone, so it can never see this directory or the author's drafts. The copy
follows the rules of ``preserve`` (no symlinks, regular files only, private modes, size caps),
and the restore re-checks every path so a planted symlink cannot redirect a write out of the
projection. Content is never read into memory, logged or returned. Deletions are not replayed:
a file the author removed from the baseline tree reappears with the baseline.
"""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from cheeseless.app.preserve import _DIR_MODE, DEV_DIR, _copy_tree, _segment

AUTHOR_DIR = "author"


def snapshot_path(store_root: Path, lineage: str) -> Path:
    return store_root / DEV_DIR / AUTHOR_DIR / _segment(lineage)


def _mkdirs(*paths: Path) -> None:
    for path in paths:
        try:
            path.mkdir(mode=_DIR_MODE)
        except FileExistsError:
            pass


def save_author_tree(projection: Path, store_root: Path, lineage: str) -> int | None:
    """Replace the stored snapshot of ``lineage``; the file count, or ``None`` if no tree."""
    if projection.is_symlink() or not projection.is_dir():
        return None
    final = snapshot_path(store_root, lineage)
    _mkdirs(store_root / DEV_DIR, final.parent)
    fresh = final.with_name(final.name + ".new")
    shutil.rmtree(fresh, ignore_errors=True)
    fresh.mkdir(mode=_DIR_MODE)
    try:
        files, _skipped = _copy_tree(projection, fresh)
        old = final.with_name(final.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        if os.path.lexists(final):
            os.rename(final, old)
        os.rename(fresh, final)
        shutil.rmtree(old, ignore_errors=True)
    except OSError:
        shutil.rmtree(fresh, ignore_errors=True)
        raise
    return files


def _real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except OSError:
        return False


def _write_file(source: Path, target: Path, mode: int) -> None:
    try:
        if stat.S_ISLNK(target.lstat().st_mode):
            target.unlink()
    except FileNotFoundError:
        pass
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    fd = os.open(target, flags, 0o600)
    with os.fdopen(fd, "wb") as out, source.open("rb") as src:
        shutil.copyfileobj(src, out)
    os.chmod(target, mode & 0o700 | 0o600)


def restore_author_tree(store_root: Path, lineage: str, projection: Path) -> int:
    """Lay the stored snapshot over ``projection``; the number of files restored."""
    source = snapshot_path(store_root, lineage)
    if not _real_dir(source) or not _real_dir(projection):
        return 0
    restored = 0
    for current, dirs, names in os.walk(source, followlinks=False):
        here = Path(current)
        dest = projection / here.relative_to(source)
        if not _real_dir(dest):
            # A symlink or a file where a directory belongs: skip the whole subtree.
            dirs[:] = []
            continue
        for name in sorted(dirs):
            if (here / name).is_symlink():
                continue
            if not os.path.lexists(dest / name):
                (dest / name).mkdir(mode=_DIR_MODE)
        dirs[:] = [d for d in sorted(dirs) if not (here / d).is_symlink()]
        for name in sorted(names):
            info = (here / name).lstat()
            if not stat.S_ISREG(info.st_mode):
                continue
            _write_file(here / name, dest / name, stat.S_IMODE(info.st_mode))
            restored += 1
    return restored


__all__ = ["restore_author_tree", "save_author_tree", "snapshot_path"]
