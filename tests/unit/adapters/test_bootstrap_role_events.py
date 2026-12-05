"""The role-events composition root: usage errors exit 2, the viewer never writes."""

import argparse
import json
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.store.role_log import FileRoleLog
from cheeseless.bootstrap import role_log_root
from cheeseless.bootstrap_role_events import MAX_INTERVAL_SECONDS, run_role_events_command
from cheeseless.domain.role_log import Entry


def _args(
    state_dir: Path | None = None,
    *,
    interval: float = 1.0,
    lineage: str = "demo",
    role: str = "coder",
    limit: int = 500,
    follow: bool = False,
) -> argparse.Namespace:
    return argparse.Namespace(
        state_dir=state_dir,
        lineage=lineage,
        role=role,
        interval=interval,
        limit=limit,
        follow=follow,
    )


@pytest.mark.parametrize(
    "interval", [0.0, -1.0, float("nan"), float("inf"), MAX_INTERVAL_SECONDS + 1]
)
def test_an_interval_outside_the_bounds_is_a_usage_error(
    interval: float, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_role_events_command(_args(interval=interval)) == 2
    assert "--interval" in capsys.readouterr().err


def test_a_negative_limit_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_role_events_command(_args(limit=-1)) == 2
    assert "--limit" in capsys.readouterr().err


@pytest.mark.parametrize("lineage", ["", "../x", "a/b", "x" * 200])
def test_a_bad_lineage_is_a_usage_error(lineage: str) -> None:
    assert run_role_events_command(_args(lineage=lineage)) == 2


def test_a_bad_role_is_a_usage_error() -> None:
    assert run_role_events_command(_args(role="author")) == 2


def test_a_missing_log_exits_3_and_creates_nothing(tmp_path: Path) -> None:
    state = tmp_path / "state"
    assert run_role_events_command(_args(state)) == 3
    assert not state.exists()


def test_prints_the_stored_log(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    body = json.dumps({"schema": "role-event-v1", "seq": 1, "kind": "status"})
    FileRoleLog(role_log_root(tmp_path)).replace("demo", "coder", [Entry(1, body)])
    assert run_role_events_command(_args(tmp_path)) == 0
    assert capsys.readouterr().out == body + "\n"


def test_roles_do_not_share_a_log(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    body = json.dumps({"schema": "role-event-v1", "seq": 1, "kind": "status"})
    FileRoleLog(role_log_root(tmp_path)).replace("demo", "test-writer", [Entry(1, body)])
    assert run_role_events_command(_args(tmp_path, role="coder")) == 3
    assert capsys.readouterr().out == ""
