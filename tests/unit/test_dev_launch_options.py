"""`dev` and `dev-reference` take the same launch options as `session`.

Without them a real agent cannot run in the sandbox: no binary on PATH, no credentials in
HOME and a deny-all egress. The host is faked here; the real launch is covered elsewhere.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cheeseless import bootstrap_dev
from cheeseless.adapters.inbound.cli.main import build_parser, split_agent_argv
from cheeseless.app.dev_flow import PhaseStart
from cheeseless.bootstrap import main
from cheeseless.session_options import SessionOptionError

SECRET_ENV = "CANARY-ENV-VALUE-31ab"  # noqa: S105
SECRET_SEED = "CANARY-SEED-REL-77cd"  # noqa: S105


def parse(*argv: str):
    head, agent = split_agent_argv(list(argv))
    return build_parser().parse_args(head), agent


class FakeHost:
    """Stands in for ``host_session``: records its kwargs and hands back a fake agent."""

    def __init__(self, status: int = 0) -> None:
        self.calls: list[dict[str, Any]] = []
        self.status = status

    @contextlib.contextmanager
    def __call__(self, **kwargs: Any) -> Iterator[dict[str, Any]]:
        self.calls.append(kwargs)
        yield {"agent_proc": SimpleNamespace(wait=lambda: self.status)}


def _start(role: str) -> PhaseStart:
    lineage = "demo" if role == "author" else None
    return PhaseStart(
        role=role, dev_lineage=lineage, session=None, spec_digest=None, reference=False
    )


@pytest.fixture
def policy(tmp_path: Path) -> Path:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"allowed_hosts": ["api.example.test"]}))
    return path


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> FakeHost:
    fake = FakeHost()
    monkeypatch.setattr(bootstrap_dev, "host_session", fake)
    monkeypatch.setattr(bootstrap_dev, "panes_event_line", lambda *a, **k: "panes")
    return fake


def _preflight(monkeypatch: pytest.MonkeyPatch, role: str = "author") -> None:
    store = SimpleNamespace(dev_state=lambda lineage: None)
    state = SimpleNamespace(phase=SimpleNamespace(value="spec"))
    monkeypatch.setattr(
        bootstrap_dev, "_preflight", lambda args, agent: ("demo", state, _start(role), store)
    )


# -- parser -------------------------------------------------------------------


@pytest.mark.parametrize("command", ["dev", "dev-reference"])
def test_parser_accepts_the_launch_options(command: str) -> None:
    extra = ("--lineage", "l") + (("--spec-digest", "a" * 64) if command == "dev-reference" else ())
    args, agent = parse(
        command,
        *extra,
        "--egress-policy",
        "p.toml",
        "--ro",
        "/opt/a",
        "--ro",
        "/opt/b",
        "--home-seed",
        ".claude.json=/x/c.json",
        "--env",
        "K=V",
        "--",
        "claude",
    )
    assert args.egress_policy == Path("p.toml")
    assert args.ro == [Path("/opt/a"), Path("/opt/b")]
    assert args.home_seed == [".claude.json=/x/c.json"]
    assert args.env == ["K=V"]
    assert agent == ["claude"]


def test_parser_defaults_to_no_options() -> None:
    args, _ = parse("dev", "--lineage", "l")
    assert args.egress_policy is None and args.ro == [] and args.home_seed == [] and args.env == []


# -- wiring -------------------------------------------------------------------


@pytest.mark.parametrize("panes", [True, False])
def test_dev_passes_the_options_to_the_host(
    panes: bool, host: FakeHost, policy: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _preflight(monkeypatch)
    seed = tmp_path / "seed.json"
    seed.write_text("{}")
    ro = tmp_path / "bin"
    ro.mkdir()
    argv = ["--egress-policy", str(policy), "--ro", str(ro), "--home-seed", f".c.json={seed}"]
    argv += ["--env", "FOO=bar"] + (["--panes"] if panes else [])
    args, agent = parse("dev", "--lineage", "demo", *argv, "--", "claude")
    assert bootstrap_dev.run_dev_command(args, agent) == 0
    (call,) = host.calls
    assert call["egress_policy"].allowed_hosts == frozenset({"api.example.test"})
    assert call["extra_read_only"] == (ro,)
    assert dict(call["home_seed"]) == {".c.json": seed}
    assert dict(call["extra_env"]) == {"FOO": "bar"}
    assert call["dev_lineage"] == "demo"  # still only the author


def test_dev_without_options_passes_none_of_them(
    host: FakeHost, monkeypatch: pytest.MonkeyPatch
) -> None:
    _preflight(monkeypatch)
    args, agent = parse("dev", "--lineage", "demo", "--", "claude")
    assert bootstrap_dev.run_dev_command(args, agent) == 0
    (call,) = host.calls
    for key in ("egress_policy", "extra_read_only", "home_seed", "extra_env"):
        assert key not in call


def test_the_implementer_gets_the_options_but_no_dev_lineage(
    host: FakeHost, policy: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _preflight(monkeypatch, "implementer")
    monkeypatch.setattr(bootstrap_dev, "_implement_report", lambda *a: "")
    args, agent = parse("dev", "--lineage", "demo", "--egress-policy", str(policy), "--", "claude")
    assert bootstrap_dev.run_dev_command(args, agent) == 0
    (call,) = host.calls
    assert call["dev_lineage"] is None
    assert call["egress_policy"] is not None


def test_dev_reference_passes_the_options_to_the_host(
    monkeypatch: pytest.MonkeyPatch, policy: Path
) -> None:
    from cheeseless import bootstrap_reference as ref  # noqa: PLC0415

    seen: dict[str, Any] = {}

    def fake_run(**kwargs: Any) -> Any:
        seen.update(kwargs)
        raise RuntimeError("stop here")

    monkeypatch.setattr(ref, "run_reference_attempt", fake_run)
    args, agent = parse(
        "dev-reference",
        *("--lineage", "l", "--spec-digest", "a" * 64),
        *("--egress-policy", str(policy), "--env", "FOO=bar"),
        "--",
        "claude",
    )
    assert ref.run_reference_command(args, agent) == 2
    options = seen["options"]
    assert options.egress_policy is not None
    assert dict(options.extra_env) == {"FOO": "bar"}


# -- refusals -----------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        ["--home-seed", "no-equals-sign"],
        ["--env", "PATH=/evil"],
        ["--env", "HTTPS_PROXY=http://x"],
        ["--env", "novalue"],
        ["--egress-policy", "/nonexistent/policy.json"],
    ],
)
@pytest.mark.parametrize("command", ["dev", "dev-reference"])
def test_invalid_options_exit_2_before_any_launch(
    command: str,
    bad: list[str],
    host: FakeHost,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        bootstrap_dev, "_preflight", lambda *a: pytest.fail("validated after preflight")
    )
    extra = ["--spec-digest", "a" * 64] if command == "dev-reference" else []
    assert main([command, "--lineage", "demo", *extra, *bad, "--", "claude"]) == 2
    assert not host.calls
    assert f"{command}:" in capsys.readouterr().err


def test_a_refused_ro_path_exits_2(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def refuse(**kwargs: Any) -> Any:
        raise SessionOptionError("extra read-only path does not exist")

    monkeypatch.setattr(bootstrap_dev, "host_session", refuse)
    _preflight(monkeypatch)
    args, agent = parse("dev", "--lineage", "demo", "--ro", str(tmp_path / "nope"), "--", "x")
    assert bootstrap_dev.run_dev_command(args, agent) == 2


# -- exit status --------------------------------------------------------------


@pytest.mark.parametrize("panes", [True, False])
def test_a_failing_agent_is_reported_by_status_only(
    panes: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(bootstrap_dev, "host_session", FakeHost(status=127))
    monkeypatch.setattr(bootstrap_dev, "panes_event_line", lambda *a, **k: "panes")
    _preflight(monkeypatch)
    args, agent = parse("dev", "--lineage", "demo", *(["--panes"] if panes else []), "--", "x")
    assert bootstrap_dev.run_dev_command(args, agent) == 1
    assert "dev: the agent exited with status 127" in capsys.readouterr().err


def test_a_clean_agent_exit_is_silent(
    host: FakeHost, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _preflight(monkeypatch)
    args, agent = parse("dev", "--lineage", "demo", "--", "x")
    assert bootstrap_dev.run_dev_command(args, agent) == 0
    assert "exited with status" not in capsys.readouterr().err


# -- no option value in any output stream --------------------------------------


def test_no_option_value_reaches_dev_or_dev_events_output(
    host: FakeHost,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """ADR 0019: the event schema is closed. Option values belong to the launch, not a stream."""
    seed = tmp_path / "seed.json"
    seed.write_text("{}")
    _preflight(monkeypatch)
    args, agent = parse(
        "dev",
        *("--lineage", "demo", "--env", f"TOKEN_X={SECRET_ENV}", "--json"),
        *("--home-seed", f"{SECRET_SEED}={seed}", "--ro", str(tmp_path)),
        "--",
        "x",
    )
    assert bootstrap_dev.run_dev_command(args, agent) == 0
    main(["dev-events", "--lineage", "demo", "--once", "--state-dir", str(tmp_path / "state")])
    seen = capsys.readouterr()
    for value in (SECRET_ENV, SECRET_SEED, str(seed), str(tmp_path)):
        assert value not in seen.out + seen.err


# -- first prompt wiring (view-only agents) --------------------------------------


def _options(**kw: Any) -> Any:
    from cheeseless.bootstrap import LaunchOptions  # noqa: PLC0415

    return LaunchOptions(**kw)


@pytest.mark.parametrize(
    ("role", "asked", "expected"),
    [
        ("implementer", "argv", True),
        ("implementer", None, False),
        ("author", "argv", False),
    ],
)
def test_only_a_paned_implementer_with_a_launcher_key_gets_a_first_prompt(
    role: str, asked: str | None, expected: bool
) -> None:
    got = bootstrap_dev._coder_first_prompt(role, _options(initial_prompt=asked))
    assert (got is not None) is expected
    if expected:
        assert "gate_run" in got


def test_the_paned_implementer_receives_prompt_and_delivery_kwargs(
    host: FakeHost,
) -> None:
    start = _start("implementer")
    options = _options(initial_prompt="argv", trust="claude-json", permissions="claude-bypass")
    args, _ = parse("dev", "--lineage", "demo", "--panes", "--", "x")
    status, _ = bootstrap_dev._run_paned_session(args, start, ["x"], "demo", "m", options)
    assert status == 0
    (call,) = host.calls
    assert "gate_run" in call["first_prompt"]
    assert call["prompt_delivery"] == "argv"
    assert call["trust_profile"] == "claude-json"
    assert call["permission_profile"] == "claude-bypass"


def test_a_launcher_without_the_keys_passes_none_of_them(host: FakeHost) -> None:
    args, _ = parse("dev", "--lineage", "demo", "--panes", "--", "x")
    bootstrap_dev._run_paned_session(args, _start("implementer"), ["x"], "demo", "m", _options())
    (call,) = host.calls
    assert call["first_prompt"] is None
    assert "prompt_delivery" not in call
    assert "trust_profile" not in call
    assert "permission_profile" not in call


def test_reference_first_prompt_follows_the_launcher_key() -> None:
    from cheeseless import bootstrap_reference as ref  # noqa: PLC0415
    from cheeseless.domain.contract import Contract  # noqa: PLC0415
    from cheeseless.domain.task import Criterion  # noqa: PLC0415

    contract = Contract(
        lineage_id="l",
        criteria=(Criterion(id="c1", description="d"),),
        run=("r",),
        env=(),
        spec="SPEC-BODY",
    )
    assert ref._first_prompt(None, contract) is None
    assert ref._first_prompt(_options(), contract) is None
    text = ref._first_prompt(_options(initial_prompt="argv"), contract)
    assert text is not None and "SPEC-BODY" in text and "reference_done" in text
    headless = ref._first_prompt(_options(initial_prompt="argv"), contract, headless=True)
    assert headless is not None and "SPEC-BODY" in headless and "reference_done" not in headless
    assert ref._first_prompt(_options(), contract, headless=True) is None
