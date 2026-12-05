"""A launcher carries its own launch profile: egress, mounts, seeds, env and credentials.

Two fake vendors (a claude-like and a codex-like launcher) prove each session gets only its
own profile. Credential values are canaries: they may be read at launch, never printed.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cheeseless import bootstrap, bootstrap_dev
from cheeseless.adapters.inbound.cli.main import build_parser, split_agent_argv
from cheeseless.adapters.outbound.config.launchers import TomlLauncherCatalog
from cheeseless.app.dev_flow import PhaseStart
from cheeseless.domain.launcher import LauncherError, LauncherProfileError
from cheeseless.session_options import SessionOptionError

CLAUDE_SECRET = "CANARY-CLAUDE-TOKEN-9f2a"  # noqa: S105
CODEX_SECRET = "CANARY-CODEX-KEY-41bc"  # noqa: S105


def parse(*argv: str):
    head, agent = split_agent_argv(list(argv))
    return build_parser().parse_args(head), agent


class FakeHost:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    @contextlib.contextmanager
    def __call__(self, **kwargs: Any) -> Iterator[dict[str, Any]]:
        self.calls.append(kwargs)
        yield {"agent_proc": SimpleNamespace(wait=lambda: 0)}


def _policy(tmp_path: Path, name: str, host: str) -> Path:
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps({"allowed_hosts": [host]}))
    return path


@pytest.fixture
def catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    claude_policy = _policy(tmp_path, "claude", "api.anthropic.com")
    codex_policy = _policy(tmp_path, "codex", "api.openai.com")
    config = tmp_path / "cfg"
    config.mkdir(mode=0o700)
    toml = config / "launchers.toml"
    toml.write_text(
        f"""
[launchers.claude-like]
command = ["claude"]
model = "claude-x"
egress_policy = "{claude_policy}"
ro = ["/opt/claude"]
home_seed = [".claude.json=/seed/claude.json"]
credential_env = ["CLAUDE_CODE_OAUTH_TOKEN"]
[launchers.claude-like.env]
CLAUDE_FLAG = "1"

[launchers.codex-like]
command = ["codex"]
model = "gpt-x"
egress_policy = "{codex_policy}"
ro = ["/opt/codex"]
credential_env = ["OPENAI_API_KEY"]
[launchers.codex-like.env]
CODEX_FLAG = "1"
"""
    )
    toml.chmod(0o600)
    monkeypatch.setattr(bootstrap, "_launcher_catalog", lambda repo: TomlLauncherCatalog(toml))
    monkeypatch.setattr(bootstrap.GitRepository, "discover", staticmethod(lambda cwd: None))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", CLAUDE_SECRET)
    monkeypatch.setenv("OPENAI_API_KEY", CODEX_SECRET)
    return toml


def _plan(*argv: str):
    args, agent = parse(*argv)
    return bootstrap.resolve_cli_plan(args, agent)


def test_each_launcher_gets_only_its_own_profile(catalog: Path) -> None:
    _, _, claude = _plan("dev", "--lineage", "l", "--launcher", "claude-like")
    _, _, codex = _plan("dev", "--lineage", "l", "--launcher", "codex-like")
    assert claude.egress_policy.allowed_hosts == frozenset({"api.anthropic.com"})
    assert codex.egress_policy.allowed_hosts == frozenset({"api.openai.com"})
    assert claude.extra_read_only == (Path("/opt/claude"),)
    assert codex.extra_read_only == (Path("/opt/codex"),)
    assert dict(claude.extra_env) == {"CLAUDE_FLAG": "1"}
    assert dict(codex.extra_env) == {"CODEX_FLAG": "1"}
    assert claude.credential_env == ("CLAUDE_CODE_OAUTH_TOKEN",)
    assert codex.credential_env == ("OPENAI_API_KEY",)
    assert dict(claude.home_seed) == {".claude.json": Path("/seed/claude.json")}
    assert dict(codex.home_seed) == {}


def test_profile_options_carry_no_credential_value(catalog: Path) -> None:
    _, _, options = _plan("dev", "--lineage", "l", "--launcher", "claude-like")
    assert CLAUDE_SECRET not in repr(options)
    assert CODEX_SECRET not in repr(options)


def test_flags_append_or_override_the_profile(catalog: Path, tmp_path: Path) -> None:
    other = _policy(tmp_path, "other", "other.example.test")
    _, _, options = _plan(
        "dev",
        *("--lineage", "l", "--launcher", "claude-like"),
        *("--ro", "/opt/extra", "--ro", "/opt/claude"),
        *("--env", "CLAUDE_FLAG=2", "--env", "MORE=3"),
        *("--egress-policy", str(other)),
    )
    assert options.egress_policy.allowed_hosts == frozenset({"other.example.test"})
    assert options.extra_read_only == (Path("/opt/claude"), Path("/opt/extra"))
    assert dict(options.extra_env) == {"CLAUDE_FLAG": "2", "MORE": "3"}
    assert options.credential_env == ("CLAUDE_CODE_OAUTH_TOKEN",)


def test_a_bare_command_has_only_the_flags(catalog: Path) -> None:
    command, model, options = _plan("dev", "--lineage", "l", "--", "claude")
    assert command == ["claude"] and model == ""
    assert not options.given


@pytest.mark.parametrize("panes", [False, True])
def test_dev_sessions_use_the_launchers_own_profile(
    panes: bool, catalog: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeHost()
    monkeypatch.setattr(bootstrap_dev, "host_session", fake)
    monkeypatch.setattr(bootstrap_dev, "panes_event_line", lambda *a, **k: "panes")
    state = SimpleNamespace(phase=SimpleNamespace(value="spec"))
    start = PhaseStart(
        role="author", dev_lineage="demo", session=None, spec_digest=None, reference=False
    )
    store = SimpleNamespace(dev_state=lambda lineage: None)
    monkeypatch.setattr(
        bootstrap_dev, "_preflight", lambda args, agent: ("demo", state, start, store)
    )
    for name in ("claude-like", "codex-like"):
        args, agent = parse(
            "dev", *("--lineage", "demo", "--launcher", name), *(["--panes"] if panes else [])
        )
        assert bootstrap_dev.run_dev_command(args, agent) == 0
    claude, codex = fake.calls
    assert claude["credential_env"] == ("CLAUDE_CODE_OAUTH_TOKEN",)
    assert codex["credential_env"] == ("OPENAI_API_KEY",)
    assert claude["extra_read_only"] == (Path("/opt/claude"),)
    assert codex["extra_read_only"] == (Path("/opt/codex"),)
    assert "CLAUDE_FLAG" not in dict(codex["extra_env"])
    assert "CODEX_FLAG" not in dict(claude["extra_env"])


# -- refusals -----------------------------------------------------------------


@pytest.mark.parametrize("name", ["claude-like", "codex-like"])
def test_a_missing_credential_is_exit_2_naming_the_variable(
    name: str,
    catalog: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    var = "CLAUDE_CODE_OAUTH_TOKEN" if name == "claude-like" else "OPENAI_API_KEY"
    monkeypatch.delenv(var)
    state = SimpleNamespace(phase=SimpleNamespace(value="spec"))
    start = PhaseStart(
        role="author", dev_lineage="demo", session=None, spec_digest=None, reference=False
    )
    store = SimpleNamespace(dev_state=lambda lineage: None)
    monkeypatch.setattr(
        bootstrap_dev, "_preflight", lambda args, agent: ("demo", state, start, store)
    )
    monkeypatch.setattr(bootstrap_dev, "host_session", lambda **k: pytest.fail("launched"))
    assert bootstrap.main(["dev", "--lineage", "demo", "--launcher", name]) == 2
    err = capsys.readouterr().err
    assert var in err and name in err
    assert CLAUDE_SECRET not in err and CODEX_SECRET not in err


def test_an_empty_credential_counts_as_missing(
    catalog: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with pytest.raises(LauncherProfileError, match="OPENAI_API_KEY"):
        _plan("dev", "--lineage", "l", "--launcher", "codex-like")


def _write(tmp_path: Path, body: str) -> TomlLauncherCatalog:
    config = tmp_path / "bad"
    config.mkdir(mode=0o700, exist_ok=True)
    path = config / "launchers.toml"
    path.write_text(body)
    path.chmod(0o600)
    return TomlLauncherCatalog(path)


@pytest.mark.parametrize(
    ("body", "key"),
    [
        ('command=["x"]\nmodel="m"\nbogus="1"', "bogus"),
        ('command=["x"]\nmodel="m"\nro="/opt"', "ro"),
        ('command=["x"]\nmodel="m"\nro=["rel/path"]', "ro"),
        ('command=["x"]\nmodel="m"\nenv={A=1}', "env"),
        ('command=["x"]\nmodel="m"\ncredential_env=["bad name"]', "credential_env"),
        ('command=["x"]\nmodel="m"\ncredential_env=["A","A"]', "credential_env"),
        ('command=["x"]\nmodel="m"\negress_policy="relative.json"', "egress_policy"),
    ],
)
def test_a_bad_profile_is_refused_naming_launcher_and_key(
    body: str, key: str, tmp_path: Path
) -> None:
    catalog = _write(tmp_path, f"[launchers.bad]\n{body}\n")
    launcher = catalog.get("bad")  # lazy: the file still loads
    assert launcher is not None and launcher.profile_error
    with pytest.raises(LauncherProfileError) as err:
        bootstrap.launcher_options(launcher, {})
    assert "'bad'" in str(err.value) and key in str(err.value)


def test_one_bad_profile_does_not_break_another_launcher(tmp_path: Path) -> None:
    catalog = _write(
        tmp_path,
        '[launchers.bad]\ncommand=["x"]\nmodel="m"\nbogus="1"\n'
        '[launchers.good]\ncommand=["y"]\nmodel="m"\n',
    )
    good = catalog.get("good")
    assert good is not None and good.profile_error is None
    bootstrap.launcher_options(good, {})
    bad = catalog.get("bad")
    assert bad is not None and "bogus" in (bad.profile_error or "")


@pytest.mark.parametrize("name", ["SHELLOPTS", "BASH_ENV", "PS4", "ENV", "BASHOPTS"])
def test_shell_control_env_is_refused_in_a_profile(name: str, tmp_path: Path) -> None:
    catalog = _write(
        tmp_path, f'[launchers.bad]\ncommand=["x"]\nmodel="m"\nenv={{{name}="xtrace"}}\n'
    )
    bad = catalog.get("bad")
    assert bad is not None
    with pytest.raises(LauncherProfileError, match="invalid env") as err:
        bootstrap.launcher_options(bad, {})
    assert "xtrace" not in str(err.value)


def test_a_huge_credential_is_a_clean_error_without_the_value() -> None:
    secret = "S" * 40000
    with pytest.raises(SessionOptionError) as err:
        bootstrap._credential_payload(("TOK",), {"TOK": secret})
    assert "S" * 20 not in str(err.value)


def test_a_large_payload_is_written_fully_through_the_memfd() -> None:
    value = "v" * 30000
    fd = bootstrap._credential_pipe(("TOK",), {"TOK": value})
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        data = b""
        while chunk := os.read(fd, 65536):
            data += chunk
    finally:
        os.close(fd)
    assert value.encode() in data


def test_the_prelude_disables_tracing_and_hides_stderr() -> None:
    assert "set +x" in bootstrap._CREDENTIAL_PRELUDE
    assert "2>/dev/null" in bootstrap._CREDENTIAL_PRELUDE


@pytest.mark.parametrize(
    ("body", "key"),
    [
        ('env={PATH="/evil"}', "env"),
        ('env={HTTPS_PROXY="x"}', "env"),
        ('home_seed=["no-equals"]', "home_seed"),
        ('egress_policy="/nonexistent/policy.json"', "egress_policy"),
        ('credential_env=["HOME"]', "credential_env"),
    ],
)
def test_a_semantically_bad_profile_is_exit_2_without_values(
    body: str,
    key: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    catalog = _write(tmp_path, f'[launchers.bad]\ncommand=["x"]\nmodel="m"\n{body}\n')
    monkeypatch.setattr(bootstrap, "_launcher_catalog", lambda repo: catalog)
    monkeypatch.setattr(bootstrap.GitRepository, "discover", staticmethod(lambda cwd: None))
    assert bootstrap.main(["dev", "--lineage", "demo", "--launcher", "bad"]) == 2
    err = capsys.readouterr().err
    assert "'bad'" in err and key in err
    assert "/evil" not in err and "/nonexistent" not in err


def test_a_profile_error_is_a_launcher_error(tmp_path: Path) -> None:
    assert issubclass(LauncherProfileError, LauncherError)
    assert issubclass(SessionOptionError, Exception)


# -- credential pass-through ----------------------------------------------------


def test_credentials_travel_through_a_pipe_never_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "tok'en with $quote")
    fd = bootstrap._credential_pipe(("CLAUDE_CODE_OAUTH_TOKEN",), os.environ)
    try:
        payload = os.read(fd, 4096).decode()
        wrapped = bootstrap._with_credentials(["claude", "--x"], fd)
    finally:
        os.close(fd)
    assert "tok" not in " ".join(wrapped)
    assert wrapped[-2:] == ["claude", "--x"]
    # The prelude's own shell sources exactly this payload; the value survives quoting.
    import subprocess  # noqa: PLC0415

    script = payload + 'printf %s "$CLAUDE_CODE_OAUTH_TOKEN"'
    out = subprocess.run(["sh", "-c", script], capture_output=True, text=True, check=True)  # noqa: S603, S607
    assert out.stdout == "tok'en with $quote"


def test_a_missing_credential_pipe_error_names_only_the_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(Exception, match="OPENAI_API_KEY"):
        bootstrap._credential_pipe(("OPENAI_API_KEY",), os.environ)


def test_the_prelude_execs_the_command_with_the_variable_set() -> None:
    import subprocess  # noqa: PLC0415

    monkey = {"PATH": os.environ["PATH"], "TOK": CODEX_SECRET}
    fd = bootstrap._credential_pipe(("TOK",), monkey)
    try:
        argv = bootstrap._with_credentials(["sh", "-c", 'printf %s "$TOK"'], fd)
        out = subprocess.run(  # noqa: S603
            argv,
            capture_output=True,
            text=True,
            check=True,
            pass_fds=(fd,),
            env={"PATH": monkey["PATH"]},
        )
    finally:
        os.close(fd)
    assert out.stdout == CODEX_SECRET
    assert CODEX_SECRET not in " ".join(argv)


# -- review follow-ups: blocked flag, signals, credential timing -----------------


def _stub_preflight(monkeypatch: pytest.MonkeyPatch, *, reference: bool = False) -> None:
    state = SimpleNamespace(phase=SimpleNamespace(value="spec"))
    start = PhaseStart(
        role="author", dev_lineage="demo", session=None, spec_digest=None, reference=reference
    )
    store = SimpleNamespace(dev_state=lambda lineage: None)
    monkeypatch.setattr(
        bootstrap_dev, "_preflight", lambda args, agent: ("demo", state, start, store)
    )


@pytest.mark.parametrize("panes", [False, True])
def test_a_blocked_egress_makes_dev_fail_even_at_agent_status_0(
    panes: bool,
    catalog: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    blocked = threading.Event()
    blocked.set()

    @contextlib.contextmanager
    def host(**kwargs: Any) -> Iterator[dict[str, Any]]:
        yield {"agent_proc": SimpleNamespace(wait=lambda: 0), "blocked": blocked}

    monkeypatch.setattr(bootstrap_dev, "host_session", host)
    monkeypatch.setattr(bootstrap_dev, "panes_event_line", lambda *a, **k: "panes")
    _stub_preflight(monkeypatch)
    argv = ["dev", "--lineage", "demo", "--launcher", "claude-like"] + (
        ["--panes"] if panes else []
    )
    assert bootstrap.main(argv) == 1
    assert "blocked" in capsys.readouterr().err


def test_a_signal_during_the_wait_is_cleaned_up_and_exits_128_plus(
    catalog: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cleaned: list[bool] = []

    @contextlib.contextmanager
    def host(**kwargs: Any) -> Iterator[dict[str, Any]]:
        try:
            yield {"agent_proc": SimpleNamespace(wait=lambda: os.kill(os.getpid(), 15) or 0)}
        finally:
            cleaned.append(True)

    monkeypatch.setattr(bootstrap_dev, "host_session", host)
    _stub_preflight(monkeypatch)
    rc = bootstrap.main(["dev", "--lineage", "demo", "--launcher", "claude-like"])
    assert rc == 128 + 15 and cleaned == [True]
    assert "terminated by signal" in capsys.readouterr().err


def test_the_tests_phase_does_not_check_credentials(
    catalog: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    _stub_preflight(monkeypatch, reference=True)
    monkeypatch.setattr(bootstrap_dev, "host_session", lambda **k: pytest.fail("launched"))
    monkeypatch.setattr(bootstrap_dev, "_tests_phase", lambda *a, **k: 0)
    rc = bootstrap.main(["dev", "--lineage", "demo", "--launcher", "claude-like"])
    assert rc == 0


@pytest.mark.parametrize("name", ["SHELLOPTS", "BASH_ENV", "PS4"])
def test_cli_shell_control_env_is_exit_2(
    name: str, catalog: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = bootstrap.main(["dev", "--lineage", "demo", "--env", f"{name}=xtrace", "--", "claude"])
    assert rc == 2
    assert "xtrace" not in capsys.readouterr().err


def test_merge_keeps_the_launcher_only_delivery_keys() -> None:
    profile = bootstrap.LaunchOptions(
        initial_prompt="argv", trust="claude-json", permissions="claude-bypass"
    )
    merged = bootstrap.merge_launch_options(profile, bootstrap.LaunchOptions())
    assert (merged.initial_prompt, merged.trust, merged.permissions) == (
        "argv",
        "claude-json",
        "claude-bypass",
    )
    assert merged.host_kwargs()["permission_profile"] == "claude-bypass"


def test_transcript_key_is_a_known_format(tmp_path: Path) -> None:
    catalog = _write(
        tmp_path, '[launchers.bad]\ncommand=["x"]\nmodel="m"\ntranscript="claude-jsonl"'
    )
    assert catalog.get("bad").profile.transcript == "claude-jsonl"
    options = bootstrap.launcher_options(catalog.get("bad"), check_credentials=False)
    assert options.transcript == "claude-jsonl"
    assert options.host_kwargs()["transcript_format"] == "claude-jsonl"


def test_transcript_key_defaults_off_and_rejects_unknown(tmp_path: Path) -> None:
    catalog = _write(tmp_path, '[launchers.bad]\ncommand=["x"]\nmodel="m"')
    assert catalog.get("bad").profile.transcript is None
    assert "transcript_format" not in bootstrap.LaunchOptions().host_kwargs()
    bad = _write(tmp_path, '[launchers.bad]\ncommand=["x"]\nmodel="m"\ntranscript="vim-undo"')
    assert "transcript" in (bad.get("bad").profile_error or "")


def test_merge_keeps_the_transcript_key() -> None:
    merged = bootstrap.merge_launch_options(
        bootstrap.LaunchOptions(transcript="codex-rollout"), bootstrap.LaunchOptions()
    )
    assert merged.transcript == "codex-rollout"
