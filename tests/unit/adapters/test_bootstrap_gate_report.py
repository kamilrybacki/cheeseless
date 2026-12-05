"""The gate-report composition root: usage errors exit 2 with a fixed message."""

import argparse
from pathlib import Path

import pytest

from cheeseless.bootstrap_gate_report import run_gate_report_command


def _args(lineage: str = "demo") -> argparse.Namespace:
    return argparse.Namespace(lineage=lineage, state_dir=None)


def test_a_bad_lineage_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_gate_report_command(_args("../x")) == 2
    assert "gate-report" in capsys.readouterr().err


def test_outside_a_git_repository_prints_a_fixed_message_and_exits_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert run_gate_report_command(_args()) == 2
    err = capsys.readouterr().err
    assert "not inside a git repository" in err
    assert str(tmp_path) not in err
