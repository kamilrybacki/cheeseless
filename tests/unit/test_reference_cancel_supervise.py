"""A live ``dev-reference`` host notices a cancel from another process and stops its sandbox."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

from cheeseless import bootstrap_reference as ref
from cheeseless.adapters.outbound.store.file_store import FileStore
from cheeseless.app.reference_run import cancel_reference
from cheeseless.domain.reference_attempt import ReferenceAttempt, ReferenceMode, ReferenceState

S = ReferenceState


def _attempt(mode: ReferenceMode) -> ReferenceAttempt:
    return ReferenceAttempt(
        attempt_id="att-1",
        session_id="0123456789abcdef0123456789abcdef",
        generation=0,
        spec_digest="a" * 64,
        mode=mode,
        attached=False,
        state=S.RUNNING,
        lineage_id="toy",
    )


class Proc:
    """A sandbox that never exits by itself; ``terminated`` records the host's stop."""

    def __init__(self) -> None:
        self.terminated = False

    def poll(self) -> int | None:
        return -15 if self.terminated else None

    def wait(self, timeout: float | None = None) -> int:
        if self.terminated:
            return -15
        import subprocess  # noqa: PLC0415

        raise subprocess.TimeoutExpired("sandbox", timeout or 0)


def _cancel_soon(store: FileStore) -> threading.Timer:
    timer = threading.Timer(
        0.2, lambda: cancel_reference(store, "toy", "att-1", close_pane=lambda pane: None)
    )
    timer.start()
    return timer


def _terminate_marks(monkeypatch) -> None:
    monkeypatch.setattr(ref, "_terminate", lambda proc: setattr(proc, "terminated", True))


def test_a_tui_host_stops_its_sandbox_when_the_record_is_cancelled(
    tmp_path: Path, monkeypatch
) -> None:
    _terminate_marks(monkeypatch)
    store = FileStore(tmp_path / "state")
    attempt = store.save_reference_attempt(_attempt(ReferenceMode.TUI))
    proc = Proc()
    timer = _cancel_soon(store)
    final, tree, _, problem = ref._supervise_tui(
        store,
        None,
        "HEAD",
        attempt,
        proc,
        tmp_path,
        threading.Event(),
        __import__("time").monotonic() + 30,
    )
    timer.join()
    assert proc.terminated
    assert final.state is S.CANCELLED and tree is None
    assert problem == "the attempt was cancelled"


def test_a_headless_host_stops_its_sandbox_when_the_record_is_cancelled(
    tmp_path: Path, monkeypatch
) -> None:
    _terminate_marks(monkeypatch)
    store = FileStore(tmp_path / "state")
    attempt = store.save_reference_attempt(_attempt(ReferenceMode.HEADLESS))
    proc = Proc()
    timer = _cancel_soon(store)
    final, tree, _, problem = ref._supervise_headless(
        store, None, "HEAD", attempt, proc, tmp_path, __import__("time").monotonic() + 30
    )
    timer.join()
    assert proc.terminated
    assert final.state is S.CANCELLED and tree is None
    assert problem == "the attempt was cancelled"


def test_a_cancel_landing_in_stopping_beats_the_host_completion(
    tmp_path: Path, monkeypatch
) -> None:
    """reference_done moved the record to stopping, then the operator cancelled it.

    The host's sandbox exits; it must keep the cancelled record, publish no snapshot, and
    not raise (the repo is None, so any snapshot attempt would fail the test).
    """
    _terminate_marks(monkeypatch)
    store = FileStore(tmp_path / "state")
    stopping = replace(_attempt(ReferenceMode.TUI), state=S.STOPPING)
    attempt = store.save_reference_attempt(stopping)
    cancel_reference(store, "toy", "att-1", close_pane=lambda pane: None)
    proc = Proc()
    proc.terminated = True
    final, tree, _, problem = ref._supervise_tui(
        store,
        None,
        "HEAD",
        attempt,
        proc,
        tmp_path,
        threading.Event(),
        __import__("time").monotonic() + 30,
    )
    assert final.state is S.CANCELLED and tree is None
    assert problem == "the attempt was cancelled"
