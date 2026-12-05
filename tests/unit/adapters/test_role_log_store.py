"""FileRoleLog: private modes, atomic replace, no symlinks, read-only reads (ADR 0031)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.store.role_log import FileRoleLog
from cheeseless.domain.role_log import Entry
from cheeseless.ports.store import StoreError

LINEAGE = "lin-abc"


def entry(seq: int) -> Entry:
    return Entry(seq, json.dumps({"schema": "role-event-v1", "seq": seq}, separators=(",", ":")))


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "state" / "cheeseless" / "role-events"


def test_missing_log_reads_as_none_and_creates_nothing(root: Path, tmp_path: Path) -> None:
    assert FileRoleLog(root).read(LINEAGE, "coder") is None
    assert not (tmp_path / "state").exists()


def test_replace_then_read_round_trips_with_private_modes(root: Path, tmp_path: Path) -> None:
    (tmp_path / "state").mkdir()
    store = FileRoleLog(root)
    store.replace(LINEAGE, "coder", [entry(1), entry(2)])
    assert store.read(LINEAGE, "coder") == [entry(1), entry(2)]
    log = root / LINEAGE / "coder.ndjson"
    assert mode(log) == 0o600
    assert mode(root) == 0o700 and mode(root / LINEAGE) == 0o700
    store.replace(LINEAGE, "coder", [entry(5)])
    assert store.read(LINEAGE, "coder") == [entry(5)]
    assert [p.name for p in (root / LINEAGE).iterdir()] == ["coder.ndjson"]  # no temp left over


def test_roles_are_separate_files(root: Path, tmp_path: Path) -> None:
    (tmp_path / "state").mkdir()
    store = FileRoleLog(root)
    store.replace(LINEAGE, "coder", [entry(1)])
    store.replace(LINEAGE, "test-writer", [entry(1), entry(2)])
    assert len(store.read(LINEAGE, "coder") or []) == 1
    assert len(store.read(LINEAGE, "test-writer") or []) == 2


@pytest.mark.parametrize("lineage", ["../x", "a/b", "", "LIN ABC"])
def test_bad_lineage_is_rejected_before_touching_disk(root: Path, lineage: str) -> None:
    with pytest.raises(ValueError):
        FileRoleLog(root).read(lineage, "coder")


def test_bad_role_is_rejected(root: Path) -> None:
    with pytest.raises(ValueError):
        FileRoleLog(root).read(LINEAGE, "reference")


def test_symlinked_log_is_refused(root: Path, tmp_path: Path) -> None:
    (tmp_path / "state").mkdir()
    store = FileRoleLog(root)
    store.replace(LINEAGE, "coder", [entry(1)])
    log = root / LINEAGE / "coder.ndjson"
    decoy = tmp_path / "decoy.ndjson"
    decoy.write_text(entry(9).line + "\n")
    log.unlink()
    log.symlink_to(decoy)
    with pytest.raises(StoreError):
        store.read(LINEAGE, "coder")


def test_group_readable_directory_is_refused_for_writes(root: Path, tmp_path: Path) -> None:
    (tmp_path / "state").mkdir()
    store = FileRoleLog(root)
    store.replace(LINEAGE, "coder", [entry(1)])
    os.chmod(root / LINEAGE, 0o750)  # noqa: S103 - the test needs a lax mode
    with pytest.raises(StoreError):
        store.replace(LINEAGE, "coder", [entry(2)])


def test_tampered_lines_are_skipped_on_read(root: Path, tmp_path: Path) -> None:
    (tmp_path / "state").mkdir()
    store = FileRoleLog(root)
    store.replace(LINEAGE, "coder", [entry(1)])
    with (root / LINEAGE / "coder.ndjson").open("a") as handle:
        handle.write("garbage\n")
    assert store.read(LINEAGE, "coder") == [entry(1)]
