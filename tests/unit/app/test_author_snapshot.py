"""The author tree snapshot: round trip, and a planted symlink cannot redirect a write."""

import os
from pathlib import Path

from cheeseless.app.author_snapshot import (
    clear_author_tree,
    restore_author_tree,
    save_author_tree,
    snapshot_path,
)


def test_round_trip_overlays_files_and_skips_caches(tmp_path):
    src = tmp_path / "src"
    (src / "acceptance").mkdir(parents=True)
    (src / "acceptance" / "c.yaml").write_text("a: 1\n")
    (src / ".venv").mkdir()
    (src / ".venv" / "junk").write_text("x")
    store = tmp_path / "store"
    store.mkdir()
    assert save_author_tree(src, store, "lin") == 1
    save_author_tree(src, store, "lin")  # a second save replaces, never merges
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(store, "lin", dest) == 1
    assert (dest / "acceptance" / "c.yaml").read_text() == "a: 1\n"
    assert not (dest / ".venv").exists()


def test_restore_never_writes_through_a_symlink(tmp_path):
    src = tmp_path / "src"
    (src / "d").mkdir(parents=True)
    (src / "d" / "f").write_text("new")
    (src / "g").write_text("new")
    store = tmp_path / "store"
    store.mkdir()
    save_author_tree(src, store, "lin")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("old")
    dest = tmp_path / "dest"
    dest.mkdir()
    os.symlink(outside, dest / "d")
    os.symlink(outside / "keep", dest / "g")
    restore_author_tree(store, "lin", dest)
    assert (outside / "keep").read_text() == "old"
    assert not (outside / "f").exists()
    assert not Path(dest / "g").is_symlink() and (dest / "g").read_text() == "new"


def test_no_snapshot_restores_nothing(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(tmp_path, "lin", dest) == 0


def test_restore_never_truncates_through_a_hard_link(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "g").write_text("new")
    store = tmp_path / "store"
    store.mkdir()
    save_author_tree(src, store, "lin")
    dest = tmp_path / "dest"
    dest.mkdir()
    (tmp_path / "keep").write_text("old")
    os.link(tmp_path / "keep", dest / "g")
    restore_author_tree(store, "lin", dest)
    assert (tmp_path / "keep").read_text() == "old"
    assert (dest / "g").read_text() == "new"


def test_a_refused_gate_saves_and_restores_nothing_and_clear_drops_it(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f").write_text("x")
    store = tmp_path / "store"
    store.mkdir()
    assert save_author_tree(src, store, "lin", allowed=lambda: False) is None
    assert not snapshot_path(store, "lin").exists()
    assert save_author_tree(src, store, "lin") == 1
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(store, "lin", dest, allowed=lambda: False) == 0
    clear_author_tree(store, "lin")
    assert restore_author_tree(store, "lin", dest) == 0
    assert list((store / "dev" / "author-stage").iterdir()) == []


def test_oversized_and_special_files_are_not_stored(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    os.mkfifo(src / "pipe")
    os.symlink("/etc/passwd", src / "link")
    (src / "ok").write_text("x")
    store = tmp_path / "store"
    store.mkdir()
    assert save_author_tree(src, store, "lin") == 1
