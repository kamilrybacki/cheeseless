"""The author tree snapshot: round trip, and a planted symlink cannot redirect a write."""

import os
from pathlib import Path

import pytest

from cheeseless.app.author_snapshot import (
    clear_author_tree,
    restore_author_tree,
    save_author_tree,
    snapshot_path,
)

GEN = "a" * 32
OTHER = "b" * 32


def test_round_trip_overlays_files_and_skips_caches(tmp_path):
    src = tmp_path / "src"
    (src / "acceptance").mkdir(parents=True)
    (src / "acceptance" / "c.yaml").write_text("a: 1\n")
    (src / ".venv").mkdir()
    (src / ".venv" / "junk").write_text("x")
    store = tmp_path / "store"
    store.mkdir()
    assert save_author_tree(src, store, "lin", GEN) == 1
    save_author_tree(src, store, "lin", GEN)  # a second save replaces, never merges
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(store, "lin", GEN, dest) == 1
    assert (dest / "acceptance" / "c.yaml").read_text() == "a: 1\n"
    assert not (dest / ".venv").exists()


def test_restore_never_writes_through_a_symlink(tmp_path):
    src = tmp_path / "src"
    (src / "d").mkdir(parents=True)
    (src / "d" / "f").write_text("new")
    (src / "g").write_text("new")
    store = tmp_path / "store"
    store.mkdir()
    save_author_tree(src, store, "lin", GEN)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("old")
    dest = tmp_path / "dest"
    dest.mkdir()
    os.symlink(outside, dest / "d")
    os.symlink(outside / "keep", dest / "g")
    restore_author_tree(store, "lin", GEN, dest)
    assert (outside / "keep").read_text() == "old"
    assert not (outside / "f").exists()
    assert not Path(dest / "g").is_symlink() and (dest / "g").read_text() == "new"


def test_no_snapshot_restores_nothing(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(tmp_path, "lin", GEN, dest) == 0


def test_restore_never_truncates_through_a_hard_link(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "g").write_text("new")
    store = tmp_path / "store"
    store.mkdir()
    save_author_tree(src, store, "lin", GEN)
    dest = tmp_path / "dest"
    dest.mkdir()
    (tmp_path / "keep").write_text("old")
    os.link(tmp_path / "keep", dest / "g")
    restore_author_tree(store, "lin", GEN, dest)
    assert (tmp_path / "keep").read_text() == "old"
    assert (dest / "g").read_text() == "new"


def test_a_refused_gate_saves_and_restores_nothing_and_clear_drops_it(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f").write_text("x")
    store = tmp_path / "store"
    store.mkdir()
    assert save_author_tree(src, store, "lin", GEN, allowed=lambda: False) is None
    assert not snapshot_path(store, "lin").exists()
    assert save_author_tree(src, store, "lin", GEN) == 1
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(store, "lin", GEN, dest, allowed=lambda: False) == 0
    clear_author_tree(store, "lin")
    assert restore_author_tree(store, "lin", GEN, dest) == 0
    assert list((store / "dev" / "author-stage").iterdir()) == []


def test_oversized_and_special_files_are_not_stored(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    os.mkfifo(src / "pipe")
    os.symlink("/etc/passwd", src / "link")
    (src / "ok").write_text("x")
    store = tmp_path / "store"
    store.mkdir()
    assert save_author_tree(src, store, "lin", GEN) == 1


def test_a_generation_mismatch_restores_and_saves_nothing(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f").write_text("x")
    store = tmp_path / "store"
    store.mkdir()
    assert save_author_tree(src, store, "lin", GEN) == 1
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(store, "lin", OTHER, dest) == 0
    assert not (dest / "f").exists()
    assert save_author_tree(src, store, "lin", "") is None
    assert save_author_tree(src, store, "lin", "../x") is None


def test_a_new_generation_save_replaces_the_old_draft(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f").write_text("x")
    store = tmp_path / "store"
    store.mkdir()
    save_author_tree(src, store, "lin", GEN)
    save_author_tree(src, store, "lin", OTHER)
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(store, "lin", GEN, dest) == 0
    assert restore_author_tree(store, "lin", OTHER, dest) == 1


def test_a_hard_linked_source_file_is_not_stored(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (tmp_path / "secret").write_text("TRUSTED")
    os.link(tmp_path / "secret", src / "linked")
    (src / "ok").write_text("x")
    store = tmp_path / "store"
    store.mkdir()
    assert save_author_tree(src, store, "lin", GEN) == 1
    dest = tmp_path / "dest"
    dest.mkdir()
    restore_author_tree(store, "lin", GEN, dest)
    assert not (dest / "linked").exists()
    assert (dest / "ok").read_text() == "x"


def test_a_failed_publish_keeps_the_last_good_snapshot(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f").write_text("old")
    store = tmp_path / "store"
    store.mkdir()
    save_author_tree(src, store, "lin", GEN)
    (src / "f").write_text("new")
    real = os.rename

    def flaky(a, b, *args, **kw):
        if Path(str(a)).name.startswith("s-") and not kw:
            raise OSError("boom")
        return real(a, b, *args, **kw)

    monkeypatch.setattr(os, "rename", flaky)
    with pytest.raises(OSError):
        save_author_tree(src, store, "lin", GEN)
    monkeypatch.setattr(os, "rename", real)
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(store, "lin", GEN, dest) == 1
    assert (dest / "f").read_text() == "old"


def test_a_staging_write_failure_aborts_the_save_and_keeps_the_last_good_snapshot(
    tmp_path, monkeypatch
):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a").write_text("old-a")
    (src / "b").write_text("old-b")
    store = tmp_path / "store"
    store.mkdir()
    save_author_tree(src, store, "lin", GEN)
    (src / "a").write_text("new-a")
    (src / "b").write_text("new-b")
    real = os.write
    calls = []

    def flaky(fd, data):
        calls.append(fd)
        if len(calls) == 2:  # the second staged file fails to write
            raise OSError(28, "no space left")
        return real(fd, data)

    monkeypatch.setattr(os, "write", flaky)
    with pytest.raises(OSError):
        save_author_tree(src, store, "lin", GEN)
    monkeypatch.setattr(os, "write", real)
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(store, "lin", GEN, dest) == 2
    assert (dest / "a").read_text() == "old-a"
    assert (dest / "b").read_text() == "old-b"


def test_a_staging_rename_failure_aborts_the_save(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a").write_text("x")
    store = tmp_path / "store"
    store.mkdir()
    real = os.rename

    def flaky(a, b, *args, **kw):
        if str(a).startswith(".chz-"):
            raise OSError(5, "io error")
        return real(a, b, *args, **kw)

    monkeypatch.setattr(os, "rename", flaky)
    with pytest.raises(OSError):
        save_author_tree(src, store, "lin", GEN)
    assert not snapshot_path(store, "lin").exists()


def test_a_swap_that_died_between_its_two_renames_is_recovered_by_restore(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f").write_text("kept")
    store = tmp_path / "store"
    store.mkdir()
    save_author_tree(src, store, "lin", GEN)
    # Simulate the crash: the live snapshot was moved aside and the new one never arrived.
    final = snapshot_path(store, "lin")
    aside = store / "dev" / "author-stage" / "old-lin"
    os.rename(final, aside)
    dest = tmp_path / "dest"
    dest.mkdir()
    assert restore_author_tree(store, "lin", GEN, dest) == 1
    assert (dest / "f").read_text() == "kept"
    assert final.exists() and not aside.exists()


def test_a_stale_view_clears_nothing(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f").write_text("newer")
    store = tmp_path / "store"
    store.mkdir()
    save_author_tree(src, store, "lin", GEN)
    clear_author_tree(store, "lin", allowed=lambda: False)
    assert snapshot_path(store, "lin").exists()
    clear_author_tree(store, "lin", allowed=lambda: True)
    assert not snapshot_path(store, "lin").exists()
