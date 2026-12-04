"""Fingerprint persistence, holdout rotation and BLOCKED signalling (Q48, Q49)."""

import json
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.store.file_store import FileStore, store_root
from cheeseless.app.egress_supervisor import EgressBlock, EgressSupervisor
from cheeseless.app.holdout import rotate_holdout
from cheeseless.domain.budget import Pool
from cheeseless.domain.dlp import build_fingerprints
from cheeseless.domain.result import verify
from cheeseless.domain.status import Status
from cheeseless.ports.store import StoreError
from tests.factories import frozen_task


def _store(tmp_path: Path) -> FileStore:
    return FileStore(store_root(tmp_path / "repo.git", tmp_path / "state"))


def _task(tmp_path: Path) -> tuple[FileStore, str, object]:
    store = _store(tmp_path)
    task = frozen_task()
    store.save_task(task, b"s" * 32)
    store.set_active(task.task.task_id)
    return store, task.task.task_id, task


def test_fingerprints_round_trip_and_stay_out_of_tasks(tmp_path):
    store, task_id, _task_value = _task(tmp_path)
    prints = build_fingerprints(
        task_id,
        [("acceptance/hidden/a.py", b"secret CHEESELESS-CANARY-abcdef")],
        [b"public"],
    )
    store.save_fingerprints(prints)
    loaded = store.load_fingerprints(task_id)
    assert loaded == prints
    assert b"CHEESELESS" not in (store.root / "fingerprints" / f"{task_id}.json").read_bytes()
    assert store.load_fingerprints("a" * 64) is None


def test_corrupt_fingerprint_file_fails_closed(tmp_path):
    store, task_id, _ = _task(tmp_path)
    path = store.root / "fingerprints" / f"{task_id}.json"
    path.write_bytes(b'{"version":1}')
    with pytest.raises(StoreError):
        store.load_fingerprints(task_id)


def test_rotation_keeps_task_id_and_budget(tmp_path):
    store, task_id, task = _task(tmp_path)
    before = store.budget(task.task.lineage_id, Pool.LOCAL)
    rotated = rotate_holdout(store, task_id, seed=b"r" * 32)
    assert rotated.task.task_id == task_id
    assert rotated.acceptance_tree == task.acceptance_tree
    after = store.budget(task.task.lineage_id, Pool.LOCAL)
    assert (after.limit, after.used) == (before.limit, before.used)
    loaded, seed = store.load_task(task_id)
    assert seed == b"r" * 32
    assert set(loaded.visible) | set(loaded.holdout) == set(task.visible) | set(task.holdout)


def test_supervisor_persists_blocked_and_alerts_without_content(tmp_path):
    store, task_id, task = _task(tmp_path)
    events: list[tuple[str, str, str]] = []
    torn: list[bool] = []
    supervisor = EgressSupervisor(
        store=store,
        repo=None,  # type: ignore[arg-type]
        worktree=Path("/nonexistent"),
        task_id=task_id,
        teardown=lambda: torn.append(True),
        alert=lambda host, rule, fid, direction, location: events.append((host, rule, fid)),
    )
    block = EgressBlock("api.example.test", "kgram", "0123456789abcdef")
    supervisor.block(block)
    assert torn == [True]
    assert events == [("api.example.test", "kgram", "0123456789abcdef")]
    result = store.latest_result(task_id)
    assert result is not None
    assert result.status is Status.BLOCKED
    assert result.criteria == ()
    assert verify(result, store.hmac_key())
    assert "CHEESELESS" not in (store.root / "events.jsonl").read_text()


def test_supervisor_is_idempotent(tmp_path):
    store, task_id, _ = _task(tmp_path)
    calls: list[int] = []
    supervisor = EgressSupervisor(
        store=store,
        repo=None,  # type: ignore[arg-type]
        worktree=Path("/nonexistent"),
        task_id=task_id,
        teardown=lambda: calls.append(1),
        alert=lambda *_: None,
    )
    supervisor.block(EgressBlock("h.test", "literal", "abc"))
    supervisor.block(EgressBlock("h.test", "literal", "abc"))
    assert calls == [1]


def test_pre_hidden_tail_is_omitted_on_hit_or_missing_scanner(tmp_path):
    from cheeseless.app.dlp import scanner_for
    from cheeseless.app.gate_run import _safe_tail

    store, task_id, _ = _task(tmp_path)
    prints = build_fingerprints(
        task_id,
        [("acceptance/hidden/a.py", b"hidden stderr marker " + b"CHEESELESS-CANARY-abcdef")],
        [],
    )
    store.save_fingerprints(prints)
    scanner = scanner_for(store, task_id)
    assert scanner is not None
    assert _safe_tail(scanner, "ordinary build error") == "ordinary build error"
    assert _safe_tail(scanner, "leak CHEESELESS-CANARY-abcdef") == ""
    assert _safe_tail(None, "ordinary build error") == ""
    assert scanner_for(store, "a" * 64) is None

    class Broken:
        def scan(self, _data):
            raise RuntimeError("scanner failed")

    assert _safe_tail(Broken(), "ordinary build error") == ""  # type: ignore[arg-type]

    path = store.root / "fingerprints" / f"{task_id}.json"
    path.write_bytes(b"not json")
    assert scanner_for(store, task_id) is None


def _supervisor(tmp_path: Path, calls: dict[str, list]):
    store, task_id, _task_value = _task(tmp_path)
    supervisor = EgressSupervisor(
        store=store,
        repo=None,  # type: ignore[arg-type]
        worktree=Path("/nonexistent"),
        task_id=task_id,
        teardown=lambda: calls["torn"].append(True),
        alert=lambda host, rule, fid, direction, location: calls["alerts"].append(direction),
    )
    return store, task_id, supervisor


def test_warn_logs_direction_and_never_blocks_rotates_or_tears_down(tmp_path):
    calls: dict[str, list] = {"torn": [], "alerts": []}
    store, task_id, supervisor = _supervisor(tmp_path, calls)
    before, seed_before = store.load_task(task_id)
    supervisor.warn(EgressBlock("api.example.test", "kgram", "0123456789abcdef", "response"))
    assert calls == {"torn": [], "alerts": []}
    assert store.latest_result(task_id) is None
    _, seed_after = store.load_task(task_id)
    assert seed_after == seed_before
    assert not supervisor.handled
    log = (store.root / "events.jsonl").read_text()
    assert "dlp_warning direction=response host=api.example.test rule=kgram" in log
    assert "dlp_blocked" not in log


def test_request_block_stays_fatal_and_records_direction(tmp_path):
    calls: dict[str, list] = {"torn": [], "alerts": []}
    store, task_id, supervisor = _supervisor(tmp_path, calls)
    supervisor.block(EgressBlock("api.example.test", "kgram", "0123456789abcdef", "request"))
    assert calls == {"torn": [True], "alerts": ["request"]}
    result = store.latest_result(task_id)
    assert result is not None and result.status is Status.BLOCKED
    persisted = "".join(p.read_text() for p in (store.root / "results").iterdir() if p.is_file())
    assert "egress DLP hit direction=request" in persisted
    assert "dlp_blocked direction=request" in (store.root / "events.jsonl").read_text()


def test_response_literal_block_stays_fatal(tmp_path):
    calls: dict[str, list] = {"torn": [], "alerts": []}
    store, task_id, supervisor = _supervisor(tmp_path, calls)
    supervisor.block(EgressBlock("api.example.test", "literal", "abc", "response"))
    assert calls == {"torn": [True], "alerts": ["response"]}
    assert "dlp_blocked direction=response" in (store.root / "events.jsonl").read_text()


def test_egress_block_rejects_unknown_direction():
    with pytest.raises(ValueError):
        EgressBlock("h.test", "kgram", "abc", "sideways")


@pytest.mark.parametrize(
    "location",
    [
        "message=0 role=user block=text",
        "message=12 role=assistant block=tool_use",
        "block=thinking",
        "other",
        "message=4 role=user block=tool_result kgrams=12",
    ],
)
def test_egress_block_accepts_structural_locations(location):
    assert EgressBlock("h.test", "kgram", "abc", "request", location).location == location


@pytest.mark.parametrize(
    "location",
    [
        "",
        "message=1",
        "message=1 role=user block=text\n",
        "block=text AKIA1234secret",
        "message=1234567 role=user block=text",
        "CHEESELESS-SENTINEL-ab12",
        "message=4 role=user block=tool_result kgrams=",
        "message=4 role=user block=tool_result kgrams=1234567",
        "message=4 role=user block=tool_result kgrams=12 extra",
        "block=text kgrams=3",
    ],
)
def test_egress_block_rejects_free_form_locations(location):
    with pytest.raises(ValueError):
        EgressBlock("h.test", "kgram", "abc", "request", location)


def test_warn_and_block_log_the_structural_location_only(tmp_path):
    calls: dict[str, list] = {"torn": [], "alerts": []}
    store, task_id, supervisor = _supervisor(tmp_path, calls)
    location = "message=3 role=user block=text"
    supervisor.warn(EgressBlock("h.test", "kgram", "abc", "response", location))
    supervisor.block(EgressBlock("h.test", "kgram", "abc", "request", location))
    log = (store.root / "events.jsonl").read_text()
    assert (
        f"dlp_warning direction=response host=h.test rule=kgram id=abc location={location}" in log
    )
    assert f"dlp_blocked direction=request host=h.test rule=kgram id=abc location={location}" in log


def test_a_tolerated_tool_result_warning_is_recorded(tmp_path):
    """The location ``scan_request`` gives a tolerated tool_result must be loggable."""
    from cheeseless.domain.dlp import DlpScanner
    from cheeseless.domain.request_scan import scan_request

    window = b'emit("zulu-yankee-tang")'
    scanner = DlpScanner(
        build_fingerprints("a" * 64, [("acceptance/hidden/0.py", window)], [b"public"])
    )
    block = {
        "type": "tool_result",
        "tool_use_id": "t",
        "content": [{"type": "text", "text": f"x {window.decode()} y"}],
    }
    body = json.dumps({"messages": [{"role": "user", "content": [block]}]}).encode()
    warning = scan_request(body, scanner).warnings[0]
    calls: dict[str, list] = {"torn": [], "alerts": []}
    store, _task_id, supervisor = _supervisor(tmp_path, calls)
    supervisor.warn(
        EgressBlock("h.test", warning.rule, warning.fingerprint_id, "request", warning.location)
    )
    log = (store.root / "events.jsonl").read_text()
    assert "location=message=0 role=user block=tool_result kgrams=1" in log
    assert calls == {"torn": [], "alerts": []}
