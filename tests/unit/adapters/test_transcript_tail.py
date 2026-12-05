"""FileTail: incremental, bounded, symlink-safe reading of a transcript file (ADR 0031)."""

from __future__ import annotations

import os
from pathlib import Path

from cheeseless.adapters.outbound.transcripts.common import find_claude
from cheeseless.adapters.outbound.transcripts.tail import MAX_RECORD_BYTES, FileTail
from cheeseless.ports.transcript import Record


def session(home: Path, name: str = "s.jsonl") -> Path:
    directory = home / ".claude" / "projects" / "p"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / name


def tail(home: Path) -> FileTail:
    return FileTail(home, find_claude)


def drain(source: FileTail) -> list[Record]:
    """Poll until two consecutive polls are empty (reads are capped per poll)."""
    out: list[Record] = []
    quiet = 0
    while quiet < 2:
        got = source.poll()
        out.extend(got)
        quiet = 0 if got else quiet + 1
    return out


def test_nothing_found_until_a_transcript_appears(tmp_path: Path) -> None:
    source = tail(tmp_path)
    assert source.poll() == [] and not source.found
    session(tmp_path).write_text('{"a":1}\n')
    assert source.poll() == ['{"a":1}'] and source.found


def test_only_new_complete_lines_are_returned(tmp_path: Path) -> None:
    path = session(tmp_path)
    path.write_text('{"a":1}\n{"b":')
    source = tail(tmp_path)
    assert source.poll() == ['{"a":1}']
    assert source.poll() == []
    with path.open("a") as handle:
        handle.write('2}\n{"c":3}\n')
    assert source.poll() == ['{"b":2}', '{"c":3}']
    assert source.poll() == []


def test_blank_lines_are_skipped(tmp_path: Path) -> None:
    session(tmp_path).write_text('\n{"a":1}\n\n')
    assert tail(tmp_path).poll() == ['{"a":1}']


def test_truncated_file_restarts_from_the_top(tmp_path: Path) -> None:
    path = session(tmp_path)
    path.write_text('{"a":1}\n{"b":2}\n')
    source = tail(tmp_path)
    source.poll()
    path.write_text('{"c":3}\n')
    assert source.poll() == ['{"c":3}']


def test_a_newer_transcript_replaces_the_followed_one(tmp_path: Path) -> None:
    old = session(tmp_path, "old.jsonl")
    old.write_text('{"old":1}\n')
    os.utime(old, (1, 1))
    source = tail(tmp_path)
    assert source.poll() == ['{"old":1}']
    session(tmp_path, "new.jsonl").write_text('{"new":1}\n')
    assert source.poll() == ['{"new":1}']


def test_oversized_record_is_reported_by_size_only(tmp_path: Path) -> None:
    big = "x" * (MAX_RECORD_BYTES + 10)
    session(tmp_path).write_text(f'{{"a":1}}\n{big}\n{{"z":9}}\n')
    out = drain(tail(tmp_path))
    assert out[0] == '{"a":1}' and out[2] == '{"z":9}'
    assert isinstance(out[1], int) and out[1] > MAX_RECORD_BYTES


def test_oversized_partial_line_is_dropped_without_growing_memory(tmp_path: Path) -> None:
    path = session(tmp_path)
    path.write_text("y" * (MAX_RECORD_BYTES * 2))
    source = tail(tmp_path)
    assert drain(source) == []
    with path.open("a") as handle:
        handle.write('zz\n{"ok":1}\n')
    out = drain(source)
    assert isinstance(out[0], int) and out[1] == '{"ok":1}'


def test_symlinked_transcript_is_never_followed(tmp_path: Path) -> None:
    secret = tmp_path / "elsewhere.jsonl"
    secret.write_text('{"leak":1}\n')
    session(tmp_path).symlink_to(secret)
    source = tail(tmp_path)
    assert source.poll() == [] and not source.found


def test_swap_to_symlink_after_find_is_refused(tmp_path: Path) -> None:
    path = session(tmp_path)
    path.write_text('{"a":1}\n')
    secret = tmp_path / "elsewhere.jsonl"
    secret.write_text('{"leak":1}\n')
    source = FileTail(tmp_path, lambda _home: path)
    path.unlink()
    path.symlink_to(secret)
    assert source.poll() == []


def test_invalid_utf8_is_replaced_not_raised(tmp_path: Path) -> None:
    session(tmp_path).write_bytes(b'{"a":"\xff"}\n')
    assert tail(tmp_path).poll() == ['{"a":"�"}']


def test_replaced_transcript_with_a_larger_file_is_read_from_the_start(tmp_path: Path) -> None:
    path = session(tmp_path)
    path.write_text('{"a":1}\n')
    source = tail(tmp_path)
    assert source.poll() == ['{"a":1}']
    # Rename (not unlink) so the old inode stays allocated: ext4 may otherwise hand the same
    # inode number to the new file, and inode reuse is indistinguishable from appending.
    path.rename(path.with_name("previous.jsonl.old"))
    path.write_text('{"b":2}\n{"c":3}\n{"d":4}\n')  # new inode, larger than the old offset
    assert drain(source) == ['{"b":2}', '{"c":3}', '{"d":4}']


def test_directory_scan_is_capped_per_directory(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    from cheeseless.adapters.outbound.transcripts import common  # noqa: PLC0415

    monkeypatch.setattr(common, "MAX_DIR_ENTRIES", 3)
    directory = session(tmp_path).parent
    for index in range(10):
        (directory / f"{index}.jsonl").write_text("{}\n")
    seen: list[str] = []
    real = os.stat

    def spy(name, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        if isinstance(name, str) and name.endswith(".jsonl"):
            seen.append(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(os, "stat", spy)
    assert find_claude(tmp_path) is not None
    assert len(seen) <= 3


def test_component_swapped_for_a_symlink_is_refused_at_open(tmp_path: Path) -> None:
    from cheeseless.adapters.outbound.transcripts.common import open_regular_file  # noqa: PLC0415

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "s.jsonl").write_text("{}\n")
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "projects").symlink_to(outside)
    assert open_regular_file(home, (".claude", "projects", "s.jsonl")) is None
