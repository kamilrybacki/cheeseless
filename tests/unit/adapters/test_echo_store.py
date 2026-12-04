"""Echo-hash persistence: hex only, mode 0600, malformed lines ignored (ADR 0007)."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from cheeseless.adapters.outbound.egress.echo_store import load_echo_hashes, save_echo_hashes


def test_missing_file_loads_as_empty(tmp_path: Path):
    assert load_echo_hashes(tmp_path / "absent" / "echo-hashes.txt") == frozenset()


def test_round_trip_preserves_hashes(tmp_path: Path):
    path = tmp_path / "echo-hashes.txt"
    hashes = frozenset({0, 1, 0xDEADBEEFCAFEF00D, 2**64 - 1})
    save_echo_hashes(path, hashes)
    assert load_echo_hashes(path) == hashes


def test_saved_file_is_mode_0600(tmp_path: Path):
    path = tmp_path / "echo-hashes.txt"
    save_echo_hashes(path, frozenset({42}))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_saved_file_holds_only_sixteen_hex_digits_per_line(tmp_path: Path):
    path = tmp_path / "echo-hashes.txt"
    save_echo_hashes(path, frozenset({0xABC, 0x1}))
    lines = path.read_text(encoding="ascii").splitlines()
    assert lines == ["0000000000000001", "0000000000000abc"]
    assert all(len(line) == 16 and set(line) <= set("0123456789abcdef") for line in lines)


def test_malformed_lines_are_ignored_on_load(tmp_path: Path):
    path = tmp_path / "echo-hashes.txt"
    path.write_text(
        "0000000000000abc\n"
        "not-hex-at-all!!\n"
        "abc\n"
        "\n"
        "00000000000000000000ff\n"
        'emit("zulu-yankee-tang")\n',
        encoding="utf-8",
    )
    assert load_echo_hashes(path) == frozenset({0xABC})


def test_save_replaces_an_existing_file_and_restores_mode_0600(tmp_path: Path):
    path = tmp_path / "echo-hashes.txt"
    path.write_text("0000000000000001\n", encoding="ascii")
    os.chmod(path, 0o644)
    save_echo_hashes(path, frozenset({2}))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert load_echo_hashes(path) == frozenset({2})


def test_save_creates_missing_parent_directories(tmp_path: Path):
    path = tmp_path / "nested" / "lineage" / "echo-hashes.txt"
    save_echo_hashes(path, frozenset({7}))
    assert load_echo_hashes(path) == frozenset({7})
