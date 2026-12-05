"""File-backed role event log: ``<root>/<lineage>/<role>.ndjson``, files 0600, dirs 0700.

``root`` is ``<state>/cheeseless/role-events``: inside the state dir, never in a sandbox
mount. Reads refuse symlinks and non-regular files; writes are atomic replacements. Reading
never creates anything, so the CLI viewer stays read-only.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from cheeseless.adapters.outbound.store import _fs
from cheeseless.domain import ids, role_log
from cheeseless.domain.role_events import Role
from cheeseless.domain.role_log import Entry
from cheeseless.ports.store import StoreError


class FileRoleLog:
    def __init__(self, root: Path) -> None:
        self._root = root

    def _path(self, lineage: str, role: str) -> Path:
        return self._root / ids.lineage_id(lineage) / f"{Role(role).value}.ndjson"

    def read(self, lineage: str, role: str) -> list[Entry] | None:
        raw = _fs.read_bytes(self._path(lineage, role))
        if raw is None:
            return None
        return role_log.parse_entries(raw.decode("utf-8", "replace"))

    def replace(self, lineage: str, role: str, entries: Sequence[Entry]) -> None:
        path = self._path(lineage, role)
        self._ensure_dirs(path.parent)
        _fs.write_atomic(path, role_log.render(entries).encode("utf-8"))

    def _ensure_dirs(self, leaf: Path) -> None:
        parent = self._root.parent  # <state>/cheeseless
        try:
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as exc:
            raise StoreError(f"cannot create {parent}: {exc}") from exc
        if not parent.is_dir():
            raise StoreError(f"not a directory: {parent}")
        _fs.ensure_private_dir(self._root)
        _fs.ensure_private_dir(leaf)
        if leaf.stat().st_uid != os.geteuid():  # defence in depth; ensure_private_dir checks too
            raise StoreError("role log directory is owned by another user")
