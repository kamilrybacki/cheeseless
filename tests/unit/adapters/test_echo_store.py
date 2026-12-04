"""Echo-hash persistence: hex only, mode 0600, malformed lines ignored (ADR 0007)."""

from __future__ import annotations

import os
import stat
import threading
from pathlib import Path

import pytest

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


def test_save_unions_with_existing_file_and_restores_mode_0600(tmp_path: Path):
    path = tmp_path / "echo-hashes.txt"
    path.write_text("0000000000000001\n", encoding="ascii")
    os.chmod(path, 0o644)
    save_echo_hashes(path, frozenset({2}))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert load_echo_hashes(path) == frozenset({1, 2})


def test_two_proxies_with_stale_sets_keep_both_learned_hashes(tmp_path: Path):
    # Both proxies load before either saves, so each in-memory set is stale.
    path = tmp_path / "echo-hashes.txt"
    first_seed = load_echo_hashes(path)
    second_seed = load_echo_hashes(path)
    save_echo_hashes(path, first_seed | {1})
    save_echo_hashes(path, second_seed | {2})
    assert load_echo_hashes(path) == frozenset({1, 2})


def test_concurrent_writers_never_lose_a_learned_hash(tmp_path: Path):
    path = tmp_path / "echo-hashes.txt"
    writers, rounds = 8, 25

    def write(worker: int) -> None:
        for step in range(rounds):
            save_echo_hashes(path, frozenset({worker * 1000 + step}))

    threads = [threading.Thread(target=write, args=(worker,)) for worker in range(writers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    expected = frozenset(
        worker * 1000 + step for worker in range(writers) for step in range(rounds)
    )
    assert load_echo_hashes(path) == expected


def test_save_creates_missing_parent_directories(tmp_path: Path):
    path = tmp_path / "nested" / "lineage" / "echo-hashes.txt"
    save_echo_hashes(path, frozenset({7}))
    assert load_echo_hashes(path) == frozenset({7})


def test_symlinked_data_file_is_ignored_on_load(tmp_path: Path):
    # Finding 5: reads must not follow a symlink into someone else's file.
    real = tmp_path / "elsewhere.txt"
    real.write_text(f"{42:016x}\n")
    store = tmp_path / "store"
    store.mkdir(mode=0o700)
    link = store / "echo-hashes.txt"
    link.symlink_to(real)
    assert load_echo_hashes(link) == frozenset()


def test_group_writable_store_directory_loads_as_empty(tmp_path: Path):
    path = tmp_path / "store" / "echo-hashes.txt"
    save_echo_hashes(path, frozenset({42}))
    os.chmod(path.parent, 0o770)  # noqa: S103 - deliberately group-writable fixture
    assert load_echo_hashes(path) == frozenset()


def test_group_writable_store_directory_refuses_save(tmp_path: Path):
    from cheeseless.adapters.outbound.egress.echo_store import EchoStoreUnsafe

    path = tmp_path / "store" / "echo-hashes.txt"
    save_echo_hashes(path, frozenset({42}))
    os.chmod(path.parent, 0o770)  # noqa: S103 - deliberately group-writable fixture
    with pytest.raises(EchoStoreUnsafe):
        save_echo_hashes(path, frozenset({7}))


def test_symlinked_lock_file_refuses_save_and_never_writes_through(tmp_path: Path):
    from cheeseless.adapters.outbound.egress.echo_store import EchoStoreUnsafe

    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"")
    store = tmp_path / "store"
    store.mkdir(mode=0o700)
    (store / "echo-hashes.txt.lock").symlink_to(victim)
    with pytest.raises(EchoStoreUnsafe):
        save_echo_hashes(store / "echo-hashes.txt", frozenset({42}))
    assert victim.read_bytes() == b""
