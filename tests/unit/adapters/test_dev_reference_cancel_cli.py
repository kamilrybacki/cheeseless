"""``cheeseless dev-reference-cancel``: parser wiring and exit codes (ADR 0022)."""

import json
from pathlib import Path

import pytest

from cheeseless.adapters.inbound.cli.main import build_parser
from cheeseless.bootstrap import build_context
from cheeseless.bootstrap_reference import run_reference_cancel_command
from cheeseless.domain.reference_attempt import ReferenceAttempt, ReferenceMode, ReferenceState

S = ReferenceState


def _attempt(state: S) -> ReferenceAttempt:
    return ReferenceAttempt(
        attempt_id="att-1",
        session_id="0123456789abcdef0123456789abcdef",
        generation=0,
        spec_digest="a" * 64,
        mode=ReferenceMode.TUI,
        attached=False,
        state=state,
        lineage_id="toy",
    )


def _run(tmp_path: Path, *extra: str) -> int:
    argv = ["dev-reference-cancel", "--state-dir", str(tmp_path), "--lineage", "toy", *extra]
    return run_reference_cancel_command(build_parser().parse_args(argv))


def test_the_parser_requires_a_lineage() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["dev-reference-cancel"])
    args = build_parser().parse_args(["dev-reference-cancel", "--lineage", "toy"])
    assert (args.lineage, args.attempt, args.json) == ("toy", None, False)


def test_a_running_attempt_is_cancelled(
    toy_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(toy_repo)
    store = build_context(tmp_path).store
    store.save_reference_attempt(_attempt(S.RUNNING))
    assert _run(tmp_path, "--json") == 0
    assert json.loads(capsys.readouterr().out) == {"attempt_id": "att-1", "state": "cancelled"}
    assert store.reference_attempt("att-1").state is S.CANCELLED  # type: ignore[union-attr]


def test_a_terminal_attempt_exits_one_with_a_clear_message(
    toy_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(toy_repo)
    build_context(tmp_path).store.save_reference_attempt(_attempt(S.DONE))
    assert _run(tmp_path, "--attempt", "att-1") == 1
    assert "already done" in capsys.readouterr().err


def test_nothing_to_cancel_exits_one(
    toy_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(toy_repo)
    assert _run(tmp_path) == 1
    assert "no running reference attempt" in capsys.readouterr().err


def test_a_malformed_lineage_is_a_usage_error(
    toy_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(toy_repo)
    argv = ["dev-reference-cancel", "--state-dir", str(tmp_path), "--lineage", "../x"]
    assert run_reference_cancel_command(build_parser().parse_args(argv)) == 2


def test_a_stopping_attempt_exits_one_and_is_left_alone(
    toy_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(toy_repo)
    store = build_context(tmp_path).store
    store.save_reference_attempt(_attempt(S.STOPPING))
    assert _run(tmp_path) == 1
    assert "stopping" in capsys.readouterr().err
    assert store.reference_attempt("att-1").state is S.STOPPING  # type: ignore[union-attr]


def test_the_cli_never_touches_tmux(
    toy_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recorded pane id may name an unrelated pane after a tmux restart (ADR 0022)."""
    import cheeseless.bootstrap_reference as ref  # noqa: PLC0415

    monkeypatch.chdir(toy_repo)
    monkeypatch.setattr(
        ref.TmuxPanes, "__init__", lambda *a, **k: (_ for _ in ()).throw(AssertionError("tmux"))
    )
    store = build_context(tmp_path).store
    store.save_reference_attempt(_attempt(S.RUNNING))
    assert _run(tmp_path) == 0
