"""Keeping the implementer's work before a DLP teardown removes the projection."""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime
from pathlib import Path

from cheeseless.app.preserve import preserve_projection

NOW = datetime(2026, 12, 4, 10, 30, 0, tzinfo=UTC)


def _projection(tmp_path: Path) -> Path:
    root = tmp_path / "projection"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "mod.py").write_text("x = 1\n")
    (root / "README.md").write_text("hello\n")
    for noisy in (".venv/lib", "__pycache__", ".pytest_cache", ".git/objects"):
        (root / noisy).mkdir(parents=True)
        (root / noisy / "junk.bin").write_text("junk")
    return root


def test_copies_tree_excluding_venv_and_caches_with_private_modes(tmp_path):
    projection = _projection(tmp_path)
    state = tmp_path / "state"
    state.mkdir()
    kept = preserve_projection(projection, state, "lineage-1", now=lambda: NOW)
    assert kept is not None
    assert kept.path == state / "dev" / "preserved" / "lineage-1" / "20261204T103000Z"
    assert (kept.path / "pkg" / "mod.py").read_text() == "x = 1\n"
    assert (kept.path / "README.md").exists()
    for name in (".venv", "__pycache__", ".pytest_cache", ".git"):
        assert not (kept.path / name).exists()
    assert kept.files == 2
    for directory in (
        state / "dev",
        state / "dev" / "preserved",
        kept.path.parent,
        kept.path,
        kept.path / "pkg",
    ):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((kept.path / "pkg" / "mod.py").stat().st_mode) & 0o077 == 0


def test_symlinks_are_not_followed(tmp_path):
    projection = _projection(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside")
    os.symlink(outside, projection / "linkdir")
    os.symlink(outside / "secret.txt", projection / "linkfile")
    state = tmp_path / "state"
    state.mkdir()
    kept = preserve_projection(projection, state, "lin", now=lambda: NOW)
    assert kept is not None
    assert not (kept.path / "linkdir").exists()
    assert not (kept.path / "linkfile").exists()
    assert kept.skipped >= 2


def test_same_second_gets_a_fresh_directory_and_lineage_is_sanitised(tmp_path):
    projection = _projection(tmp_path)
    state = tmp_path / "state"
    state.mkdir()
    first = preserve_projection(projection, state, "../evil/x", now=lambda: NOW)
    second = preserve_projection(projection, state, "../evil/x", now=lambda: NOW)
    assert first is not None and second is not None
    assert first.path != second.path
    for kept in (first, second):
        assert (state / "dev" / "preserved") in kept.path.parents


def test_missing_projection_returns_none(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    assert preserve_projection(tmp_path / "gone", state, "l", now=lambda: NOW) is None


def test_preserve_work_runs_before_removal_logs_path_only(tmp_path, capsys):
    from cheeseless.bootstrap import _preserve_work

    projection = _projection(tmp_path)
    events: list[tuple[str, str, str]] = []

    class Store:
        root = tmp_path / "state"

        def log_event(self, task_id: str, kind: str, message: str) -> None:
            events.append((task_id, kind, message))

    Store.root.mkdir()
    _preserve_work(Store(), "t" * 64, projection, "lineage-9", None)
    # The caller removes the projection only after this returns; the copy must already exist.
    import shutil

    shutil.rmtree(projection)
    saved = Store.root / "dev" / "preserved" / "lineage-9"
    copies = list(saved.iterdir())
    assert len(copies) == 1 and (copies[0] / "pkg" / "mod.py").exists()
    assert len(events) == 1 and events[0][1] == "egress"
    assert events[0][2].startswith(f"dlp_preserved path={copies[0]} files=2")
    err = capsys.readouterr().err
    assert str(copies[0]) in err and "not restored automatically" in err
    assert "mod.py" not in err and "x = 1" not in err
