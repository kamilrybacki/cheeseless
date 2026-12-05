"""RoleTailer: transcript records -> redacted, bounded, seq-numbered log entries (ADR 0031)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime

import pytest

from cheeseless.app.role_events import RoleTailer, TailRunner, replay
from cheeseless.domain import role_events as ev
from cheeseless.domain.role_log import Entry
from cheeseless.ports.store import StoreError
from cheeseless.ports.transcript import Record

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


class MemLog:
    def __init__(self, entries: Sequence[Entry] | None = None) -> None:
        self.entries: list[Entry] | None = list(entries) if entries is not None else None
        self.writes = 0

    def read(self, lineage: str, role: str) -> list[Entry] | None:
        return None if self.entries is None else list(self.entries)

    def replace(self, lineage: str, role: str, entries: Sequence[Entry]) -> None:
        self.entries, self.writes = list(entries), self.writes + 1


class FakeSource:
    def __init__(self, *batches: Sequence[Record], found: bool = True) -> None:
        self._batches = [list(b) for b in batches]
        self._found = found

    @property
    def found(self) -> bool:
        return self._found

    def poll(self) -> list[Record]:
        return self._batches.pop(0) if self._batches else []


def parse(record: str) -> list[ev.Draft]:
    if record == "boom":
        raise RuntimeError("parser bug with /secret/path")
    if record.startswith("msg:"):
        return [ev.message("assistant", record[4:])]
    return []


def tailer(source: FakeSource, log: MemLog, **kw: int) -> RoleTailer:
    return RoleTailer(source, parse, log, "lin-abc", ev.Role.CODER, lambda: NOW, **kw)


def events(log: MemLog) -> list[dict[str, object]]:
    return [json.loads(e.line) for e in (log.entries or [])]


def test_pump_appends_numbered_events_with_a_timestamp() -> None:
    log = MemLog()
    t = tailer(FakeSource(["msg:one", "msg:two"]), log)
    assert t.pump() == 2
    out = events(log)
    assert [e["seq"] for e in out] == [1, 2]
    assert out[0]["ts"] == "2026-01-02T03:04:05Z" and out[0]["role"] == "coder"


def test_nothing_new_means_no_write() -> None:
    log = MemLog()
    t = tailer(FakeSource(["ignored"]), log)
    assert t.pump() == 0 and log.writes == 0


def test_seq_continues_from_an_existing_log() -> None:
    old = ev.encode_event(
        ev.message("user", "hi"), seq=41, ts="2026-01-01T00:00:00Z", role=ev.Role.CODER
    )
    log = MemLog([Entry(41, old)])
    tailer(FakeSource(["msg:x"]), log).pump()
    assert [e["seq"] for e in events(log)] == [41, 42]


def test_secrets_are_redacted_before_they_reach_the_log() -> None:
    log = MemLog()
    tailer(FakeSource(["msg:key sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAA end"]), log).pump()
    assert "sk-ant" not in (log.entries or [])[0].line


def test_parser_crash_becomes_a_fixed_unknown_record_without_the_message() -> None:
    log = MemLog()
    tailer(FakeSource(["boom"]), log).pump()
    (only,) = events(log)
    assert only["kind"] == "status" and only["status"] == "unknown_record"
    assert "secret" not in json.dumps(only) and "parser bug" not in json.dumps(only)


def test_oversized_record_becomes_unknown_record_by_size_only() -> None:
    log = MemLog()
    tailer(FakeSource([5_000_000]), log).pump()
    (only,) = events(log)
    assert only["status"] == "unknown_record" and "5000000" in str(only["detail"])


def test_log_is_bounded_and_seq_keeps_rising_after_drops() -> None:
    log = MemLog()
    t = tailer(FakeSource(*[[f"msg:{i}"] for i in range(10)]), log, max_events=4)
    for _ in range(10):
        t.pump()
    assert [e["seq"] for e in events(log)] == [7, 8, 9, 10]


def test_finish_drains_then_reports_exited() -> None:
    log = MemLog()
    t = tailer(FakeSource(["msg:last"]), log)
    t.finish()
    out = events(log)
    assert [e["kind"] for e in out] == ["message", "status"]
    assert out[-1]["status"] == "exited"


def test_finish_without_any_transcript_reports_no_transcript() -> None:
    log = MemLog()
    tailer(FakeSource(found=False), log).finish()
    assert events(log)[-1]["status"] == "no_transcript"


def test_replay_returns_the_last_events_only() -> None:
    log = MemLog()
    tailer(FakeSource([f"msg:{i}" for i in range(6)]), log).pump()
    last = replay(log, "lin-abc", ev.Role.CODER, limit=2)
    assert last is not None and [e.seq for e in last] == [5, 6]
    assert replay(MemLog(), "lin-abc", ev.Role.CODER, limit=2) is None


class FakeTailer:
    """A tailer double that records calls and can fail on demand."""

    def __init__(
        self, pump_error: Exception | None = None, finish_error: Exception | None = None
    ) -> None:
        self.calls: list[str] = []
        self.pumped = threading.Event()
        self._pump_error = pump_error
        self._finish_error = finish_error

    def pump(self) -> int:
        self.calls.append("pump")
        self.pumped.set()
        if self._pump_error is not None:
            raise self._pump_error
        return 0

    def finish(self) -> None:
        self.calls.append("finish")
        if self._finish_error is not None:
            raise self._finish_error


def test_runner_pumps_in_the_background_and_finishes_once_after_the_last_pump() -> None:
    tailer = FakeTailer()
    runner = TailRunner(tailer, interval=0.01)
    runner.start()
    assert tailer.pumped.wait(5)
    runner.stop()
    runner.stop()  # idempotent
    assert tailer.calls[-1] == "finish"
    assert tailer.calls.count("finish") == 1
    assert "finish" not in tailer.calls[:-1]


@pytest.mark.parametrize("error", [StoreError("x"), OSError("x")])
def test_runner_survives_a_failing_pump_and_a_failing_finish(error: Exception) -> None:
    tailer = FakeTailer(pump_error=error, finish_error=error)
    runner = TailRunner(tailer, interval=0.01)
    runner.start()
    assert tailer.pumped.wait(5)
    runner.stop()  # must not raise
    assert tailer.calls[-1] == "finish"


def test_runner_stop_without_start_still_finishes() -> None:
    tailer = FakeTailer()
    TailRunner(tailer, interval=0.01).stop()
    assert tailer.calls == ["finish"]


def test_runner_survives_any_exception_so_cleanup_always_runs() -> None:
    tailer = FakeTailer(pump_error=RuntimeError("boom"), finish_error=RuntimeError("boom"))
    runner = TailRunner(tailer, interval=0.01)
    runner.start()
    assert tailer.pumped.wait(5)
    runner.stop()  # must not raise
    assert tailer.calls[-1] == "finish"


def test_runner_stop_does_not_hang_on_a_stuck_pump() -> None:
    release = threading.Event()

    class Stuck(FakeTailer):
        def pump(self) -> int:
            release.wait(10)
            return 0

    runner = TailRunner(Stuck(), interval=0.01, join_timeout=0.1)
    runner.start()
    started = time.monotonic()
    runner.stop()
    release.set()
    assert time.monotonic() - started < 2
