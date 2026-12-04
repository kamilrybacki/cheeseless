"""ADR 0024: only the implementer's sandbox gets the operator toolchain, read-only."""

from __future__ import annotations

import os
from pathlib import Path

from cheeseless import bootstrap
from cheeseless.adapters.outbound.sandbox import profiles
from cheeseless.adapters.outbound.sandbox.bwrap import BwrapSandbox
from cheeseless.domain.session_role import SessionRole
from cheeseless.domain.toolchain import Mount, Toolchain

TOOLCHAIN = Toolchain(
    name="t",
    mounts=(
        Mount("/srv/tc/bin", "/opt/toolchain/bin"),
        Mount("/srv/tc/cache", "/opt/toolchain/cache", "overlay"),
    ),
    path=("/opt/toolchain/bin",),
    env=(("UV_OFFLINE", "1"),),
)


def _pairs(argv: list[str], flag: str) -> list[tuple[str, str]]:
    return [(argv[i + 1], argv[i + 2]) for i, a in enumerate(argv) if a == flag]


def _env(argv: list[str]) -> dict[str, str]:
    return dict(_pairs(argv, "--setenv"))


def _agent(tmp_path: Path, toolchain: Toolchain | None) -> list[str]:
    proj = tmp_path / "proj"
    (proj / "acceptance").mkdir(parents=True, exist_ok=True)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    fd = profiles.open_acceptance(proj)
    try:
        return profiles.agent(
            bwrap="bwrap",
            projection=proj,
            home=home,
            sockets=[],
            read_only=[],
            acceptance_fd=fd,
            acceptance_mode="ro",
            env=[("PATH", "/usr/bin")],
            command=["true"],
            seccomp_fd=3,
            toolchain=toolchain,
        )
    finally:
        os.close(fd)


def test_the_agent_gets_the_toolchain_mounts_and_env(tmp_path: Path) -> None:
    argv = _agent(tmp_path, TOOLCHAIN)
    assert ("/srv/tc/bin", "/opt/toolchain/bin") in _pairs(argv, "--ro-bind")
    assert ("/srv/tc/cache", "--tmp-overlay") in _pairs(argv, "--overlay-src")
    assert "/opt/toolchain/cache" in argv
    env = _env(argv)
    assert env["UV_OFFLINE"] == "1"
    assert env["PATH"].split(":")[0] == "/opt/toolchain/bin"


def test_the_agent_without_a_toolchain_is_unchanged(tmp_path: Path) -> None:
    argv = _agent(tmp_path, None)
    assert not any("/opt/toolchain" in a for a in argv)
    assert "UV_OFFLINE" not in _env(argv)


def test_the_toolchain_adds_no_acceptance_or_writable_path(tmp_path: Path) -> None:
    plain = _agent(tmp_path, None)
    with_tc = _agent(tmp_path, TOOLCHAIN)
    added_binds = set(_pairs(with_tc, "--bind")) - set(_pairs(plain, "--bind"))
    assert added_binds == set()
    ro_added = set(_pairs(with_tc, "--ro-bind")) - set(_pairs(plain, "--ro-bind"))
    assert ro_added == {("/srv/tc/bin", "/opt/toolchain/bin")}
    assert not any("acceptance" in a for pair in ro_added for a in pair)


def _session(role: SessionRole, toolchain: Toolchain | None) -> list[str]:
    return bootstrap._session_argv(
        role,
        bwrap="bwrap",
        projection=Path("projection"),
        home=Path("home"),
        sockets=[Path("sock/verifier.sock"), Path("egress/egress.sock")],
        read_only=[Path("runtime")],
        acceptance_fd=11,
        acceptance_mode="ro",
        pinned_read_only=(),
        env=(("PATH", "/usr/bin"),),
        command=["true"],
        seccomp_fd=12,
        info_fd=13,
        toolchain=toolchain,
    )


def test_only_the_implementer_session_receives_the_toolchain() -> None:
    assert "/opt/toolchain/bin" in _session(SessionRole.IMPLEMENTER, TOOLCHAIN)
    for role in SessionRole:
        if role is SessionRole.IMPLEMENTER:
            continue
        argv = _session(role, TOOLCHAIN)
        assert not any("/opt/toolchain" in a for a in argv), role


def test_the_sandbox_exposes_its_toolchain(tmp_path: Path) -> None:
    assert BwrapSandbox(toolchain=None).toolchain is None
    (tmp_path / "bin").mkdir()
    real = Toolchain(
        name="t",
        mounts=(Mount(str(tmp_path / "bin"), "/opt/toolchain/bin"),),
        path=("/opt/toolchain/bin",),
        env=(),
    )
    assert BwrapSandbox(toolchain=real).toolchain is real
