"""Toolchain mounts in the build and candidate profiles, the host guard and the launch spec."""

import json
import shutil
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.sandbox import launch, profiles
from cheeseless.adapters.outbound.sandbox.bwrap import BwrapSandbox
from cheeseless.adapters.outbound.sandbox.toolchain import check_host
from cheeseless.domain.toolchain import Mount, Toolchain, ToolchainError
from cheeseless.ports.sandbox import SandboxError


def _pairs(argv: list[str], flag: str, arity: int) -> list[tuple[str, ...]]:
    return [tuple(argv[i + 1 : i + 1 + arity]) for i, a in enumerate(argv) if a == flag]


def _tc(host: Path, **kw: object) -> Toolchain:
    return Toolchain(
        name="t",
        mounts=(Mount(str(host), "/opt/toolchain/bin"),),
        path=("/opt/toolchain/bin",),
        env=(("TOOL_MODE", "offline"),),
        **kw,  # type: ignore[arg-type]
    )


def _candidate(
    tmp_path: Path, tc: Toolchain | None, env: tuple[tuple[str, str], ...] = ()
) -> list[str]:
    return profiles.candidate(
        bwrap="/usr/bin/bwrap",
        workdir=tmp_path / "w",
        upper=tmp_path / "u",
        work=tmp_path / "k",
        inside="/w/abcd",
        env=env,
        seccomp_fd=7,
        command=("x",),
        toolchain=tc,
    )


def _setenv(argv: list[str]) -> dict[str, str]:
    return dict(_pairs(argv, "--setenv", 2))  # type: ignore[arg-type]


def test_candidate_gets_ro_mount_before_workdir_and_path_prefix(tmp_path: Path) -> None:
    host = tmp_path / "tools"
    host.mkdir()
    argv = _candidate(tmp_path, _tc(host))
    ro = _pairs(argv, "--ro-bind", 2)
    assert (str(host), "/opt/toolchain/bin") in ro
    assert argv.index("--ro-bind") < argv.index("--overlay-src")
    env = _setenv(argv)
    assert env["PATH"] == f"/opt/toolchain/bin:{profiles.BASE_ENV['PATH']}"
    assert env["TOOL_MODE"] == "offline"
    assert "--unshare-net" in argv
    assert _pairs(argv, "--overlay", 3)[0][2] == "/w/abcd"


def test_toolchain_env_beats_contract_env(tmp_path: Path) -> None:
    host = tmp_path / "tools"
    host.mkdir()
    argv = _candidate(tmp_path, _tc(host), env=(("TOOL_MODE", "online"), ("OTHER", "1")))
    env = _setenv(argv)
    assert env["TOOL_MODE"] == "offline"
    assert env["OTHER"] == "1"


def test_overlay_mode_emits_tmp_overlay(tmp_path: Path) -> None:
    host = tmp_path / "cache"
    host.mkdir()
    tc = Toolchain(name="t", mounts=(Mount(str(host), "/opt/toolchain/cache", "overlay"),))
    argv = _candidate(tmp_path, tc)
    assert (str(host),) in _pairs(argv, "--overlay-src", 1)
    assert ("/opt/toolchain/cache",) in _pairs(argv, "--tmp-overlay", 1)
    assert (str(host), "/opt/toolchain/cache") not in _pairs(argv, "--ro-bind", 2)


def test_no_toolchain_changes_nothing(tmp_path: Path) -> None:
    argv = _candidate(tmp_path, None)
    assert _setenv(argv)["PATH"] == profiles.BASE_ENV["PATH"]
    assert not any(i.startswith("/opt/toolchain") for i in argv)


def test_build_profile_gets_the_toolchain(tmp_path: Path) -> None:
    host = tmp_path / "tools"
    host.mkdir()
    argv = profiles.build(
        bwrap="/usr/bin/bwrap",
        workdir=tmp_path / "w",
        inside="/w/abcd",
        env=(),
        seccomp_fd=5,
        command=("make",),
        toolchain=_tc(host),
    )
    assert (str(host), "/opt/toolchain/bin") in _pairs(argv, "--ro-bind", 2)
    assert _setenv(argv)["PATH"].startswith("/opt/toolchain/bin:")


def test_author_profile_has_no_toolchain_parameter() -> None:
    import inspect

    assert "toolchain" not in inspect.signature(profiles.author).parameters


@pytest.mark.parametrize(
    "make",
    [
        lambda tmp: tmp / "home",
        lambda tmp: tmp,
        lambda tmp: tmp / "store",
        lambda tmp: tmp / "store" / "inner",
        lambda tmp: tmp / "missing",
    ],
)
def test_host_guard_refuses(tmp_path: Path, make) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "store" / "inner").mkdir(parents=True)
    (tmp_path / "home").mkdir()
    tc = Toolchain(name="t", mounts=(Mount(str(make(tmp_path)), "/opt/toolchain/x"),))
    with pytest.raises(ToolchainError):
        check_host(tc, [tmp_path / "store"], home=str(tmp_path / "home"))


def test_host_guard_refuses_ancestor_of_home(tmp_path: Path) -> None:
    (tmp_path / "home" / "u").mkdir(parents=True)
    tc = Toolchain(name="t", mounts=(Mount(str(tmp_path / "home"), "/opt/toolchain/x"),))
    with pytest.raises(ToolchainError):
        check_host(tc, [], home=str(tmp_path / "home" / "u"))


@pytest.mark.parametrize("host", ["/", "/proc", "/dev", "/sys"])
def test_mount_refuses_root_and_reserved(host: str) -> None:
    with pytest.raises(ToolchainError):
        Mount(host, "/opt/toolchain/x")


def test_host_guard_refuses_symlink_to_protected(tmp_path: Path) -> None:
    (tmp_path / "store").mkdir()
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "store")
    tc = Toolchain(name="t", mounts=(Mount(str(link), "/opt/toolchain/x"),))
    with pytest.raises(ToolchainError):
        check_host(tc, [tmp_path / "store"])


def test_host_guard_allows_home_subdir(tmp_path: Path) -> None:
    (tmp_path / "home" / ".local").mkdir(parents=True)
    tc = Toolchain(name="t", mounts=(Mount(str(tmp_path / "home" / ".local"), "/opt/toolchain/x"),))
    check_host(tc, [tmp_path / "store"], home=str(tmp_path / "home"))


def test_launch_spec_round_trip(tmp_path: Path) -> None:
    host = tmp_path / "tools"
    host.mkdir()
    tc = _tc(host)
    spec = {
        "bwrap": "/usr/bin/bwrap",
        "workdir": str(tmp_path),
        "scratch": str(tmp_path),
        "env": [],
        "toolchain": tc.to_json(),
    }
    parsed = launch.parse([json.dumps(spec), "--", "true"])
    assert parsed.toolchain == tc
    spec.pop("toolchain")
    assert launch.parse([json.dumps(spec), "--", "true"]).toolchain is None


@pytest.mark.parametrize(
    "bad",
    ["x", 5, {"name": "t"}, {"name": "t", "mounts": [{"host": "/", "inside": "/opt/toolchain/a"}]}],
)
def test_launch_spec_rejects_bad_toolchain(tmp_path: Path, bad: object) -> None:
    spec = {"bwrap": "b", "workdir": "/w", "scratch": "/s", "env": [], "toolchain": bad}
    with pytest.raises(SandboxError):
        launch.parse([json.dumps(spec), "--", "true"])


def test_sandbox_fails_closed_on_bad_toolchain(tmp_path: Path) -> None:
    tc = Toolchain(name="t", mounts=(Mount(str(Path.home()), "/opt/toolchain/h"),))
    with pytest.raises(SandboxError):
        BwrapSandbox(toolchain=tc)


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap missing")
def test_launcher_embeds_toolchain(tmp_path: Path) -> None:
    host = tmp_path / "tools"
    host.mkdir()
    sandbox = BwrapSandbox(toolchain=_tc(host))
    argv = sandbox.launcher(tmp_path, (), tmp_path)
    spec = json.loads(argv[argv.index("--") - 1])
    assert spec["toolchain"]["mounts"][0][:2] == [str(host), "/opt/toolchain/bin"]
