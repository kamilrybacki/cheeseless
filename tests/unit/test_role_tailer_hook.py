"""``host_session``'s role-event hook: when it runs, and that stop drains before teardown."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.store.role_log import FileRoleLog
from cheeseless.bootstrap import _start_role_tailer, role_log_root
from cheeseless.domain.session_role import SessionRole

LINEAGE = "lin-0123456789ab"


def _lineage() -> str:
    from cheeseless.domain import ids  # noqa: PLC0415

    for candidate in (LINEAGE, "a" * 12, "0" * 12):
        try:
            return ids.lineage_id(candidate)
        except ValueError:
            continue
    raise AssertionError("no valid lineage fixture")


def _write_transcript(home: Path, records: list[dict[str, object]]) -> None:
    folder = home / ".claude" / "projects" / "p"
    folder.mkdir(parents=True)
    body = "".join(json.dumps(r) + "\n" for r in records)
    (folder / "s.jsonl").write_text(body, encoding="utf-8")


def _log_lines(state: Path, role: str) -> list[dict[str, object]]:
    entries = FileRoleLog(role_log_root(state)).read(_lineage(), role)
    assert entries is not None
    return [json.loads(e.line) for e in entries]


@pytest.mark.parametrize(
    ("fmt", "lineage", "role"),
    [
        (None, "x", SessionRole.AUTHOR),
        ("claude-jsonl", None, SessionRole.AUTHOR),
        ("claude-jsonl", "x", SessionRole.REFERENCE),
    ],
)
def test_no_tailer_without_format_lineage_or_a_viewable_role(
    tmp_path: Path, fmt: str | None, lineage: str | None, role: SessionRole
) -> None:
    runner = _start_role_tailer(
        transcript_format=fmt,
        pane_lineage=_lineage() if lineage else None,
        bound=role,
        home=tmp_path / "home",
        state_home=tmp_path / "state",
    )
    assert runner is None
    assert not (tmp_path / "state").exists()


def test_stop_drains_the_transcript_and_closes_with_exited(tmp_path: Path) -> None:
    home, state = tmp_path / "home", tmp_path / "state"
    home.mkdir()
    _write_transcript(
        home,
        [{"type": "assistant", "message": {"content": [{"type": "text", "text": "hello"}]}}],
    )
    runner = _start_role_tailer(
        transcript_format="claude-jsonl",
        pane_lineage=_lineage(),
        bound=SessionRole.IMPLEMENTER,
        home=home,
        state_home=state,
    )
    assert runner is not None
    runner.stop()
    runner.stop()
    events = _log_lines(state, "coder")
    assert [e["kind"] for e in events] == ["message", "status"]
    assert events[-1]["status"] == "exited"
    assert events[0]["role"] == "coder"
    assert [e["seq"] for e in events] == [1, 2]


def test_an_unreadable_role_log_costs_the_view_not_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cheeseless import bootstrap  # noqa: PLC0415
    from cheeseless.ports.store import StoreError  # noqa: PLC0415

    def broken(self: object, lineage: str, role: str) -> None:
        raise StoreError("unreadable")

    monkeypatch.setattr(bootstrap.FileRoleLog, "read", broken)
    runner = _start_role_tailer(
        transcript_format="claude-jsonl",
        pane_lineage=_lineage(),
        bound=SessionRole.IMPLEMENTER,
        home=tmp_path / "home",
        state_home=tmp_path / "state",
    )
    assert runner is None
