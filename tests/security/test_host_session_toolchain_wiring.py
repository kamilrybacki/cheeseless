"""ADR 0024 through ``host_session``: the sandbox's toolchain reaches only the implementer.

``host_session`` reads ``getattr(ctx.sandbox, "toolchain", None)`` inside the argv builder it
hands to the agent launcher. The launcher is replaced by a probe that runs that real builder
and records the argv, so nothing is started.
"""

import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from cheeseless import bootstrap
from cheeseless.adapters.outbound.git.repository import GitRepository
from cheeseless.adapters.outbound.runner.pytest_runner import PytestRunner
from cheeseless.adapters.outbound.sandbox.bwrap import BwrapSandbox
from cheeseless.adapters.outbound.store.file_store import FileStore, store_root
from cheeseless.app.freeze import commit, prepare
from cheeseless.bootstrap import host_session
from cheeseless.domain.toolchain import Mount, Toolchain
from tests.requirements import needs
from tests.toy import make_repo

pytestmark = needs(
    os.access("/usr/bin/bwrap", os.X_OK)
    and os.access("/usr/bin/git", os.X_OK)
    and os.access("/usr/bin/python3", os.X_OK),
    "bwrap, git and a system python are required",
)

TOOLCHAIN = Toolchain(
    name="t",
    mounts=(Mount("/srv/tc/bin", "/opt/toolchain/bin"),),
    path=("/opt/toolchain/bin",),
    env=(("UV_OFFLINE", "1"),),
)


class _Launched(Exception):
    """Raised by the probe once the agent launch is reached."""


class _SandboxWith(BwrapSandbox):
    """A real bwrap sandbox whose ``toolchain`` is whatever the test says."""

    def __init__(self, toolchain: Toolchain | None) -> None:
        super().__init__()
        self._offered = toolchain

    @property
    def toolchain(self) -> Toolchain | None:
        return self._offered


class _SandboxWithout(BwrapSandbox):
    """A sandbox that does not expose ``toolchain`` at all."""

    @property
    def toolchain(self) -> Toolchain | None:
        raise AttributeError("toolchain")


@pytest.fixture
def argv(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []

    def launch(build_argv: Callable[[int], list[str]], _fds: Any, **_kwargs: Any) -> None:
        seen[:] = build_argv(13)
        raise _Launched

    monkeypatch.setattr(bootstrap, "_launch_agent", launch)
    return seen


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sandbox: BwrapSandbox, role: str) -> None:
    monkeypatch.delenv("CHEESELESS_TOOLCHAIN", raising=False)
    repo = GitRepository.discover(make_repo(tmp_path / "repo"))
    state = tmp_path / "state"
    store = FileStore(store_root(repo.common_dir(), state))
    commit(prepare(repo, PytestRunner(), BwrapSandbox()), store)
    real = bootstrap.build_context

    def build(state_dir: Path | None = None, cwd: Path | None = None) -> Any:
        return replace(real(state_dir, cwd), sandbox=sandbox)

    monkeypatch.setattr(bootstrap, "build_context", build)
    with pytest.raises(_Launched):
        with host_session(
            state_dir=state,
            cwd=repo.root,
            task_id=store.active_task_id(),
            projection_dir=tmp_path / "projection",
            socket_dir=tmp_path / "sockets",
            agent_command=["/bin/true"],
            role=role,
        ):
            pass


def _has_toolchain(argv: list[str]) -> bool:
    return any("/opt/toolchain" in a or "/srv/tc/bin" in a or a == "UV_OFFLINE" for a in argv)


def test_the_implementer_launch_receives_the_sandbox_toolchain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    _run(tmp_path, monkeypatch, _SandboxWith(TOOLCHAIN), "implementer")
    binds = [(argv[i + 1], argv[i + 2]) for i, a in enumerate(argv) if a == "--ro-bind"]
    assert ("/srv/tc/bin", "/opt/toolchain/bin") in binds
    env = {argv[i + 1]: argv[i + 2] for i, a in enumerate(argv) if a == "--setenv"}
    assert env["UV_OFFLINE"] == "1"
    assert env["PATH"].split(":")[0] == "/opt/toolchain/bin"


@pytest.mark.parametrize("sandbox", [_SandboxWith(None), _SandboxWithout()], ids=["none", "absent"])
def test_a_sandbox_without_a_toolchain_gives_the_implementer_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], sandbox: BwrapSandbox
) -> None:
    _run(tmp_path, monkeypatch, sandbox, "implementer")
    assert argv  # the launch was reached
    assert not _has_toolchain(argv)


@pytest.mark.parametrize("role", ["author", "reference"])
def test_other_roles_get_no_toolchain_even_when_the_sandbox_has_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], role: str
) -> None:
    _run(tmp_path, monkeypatch, _SandboxWith(TOOLCHAIN), role)
    assert argv
    assert not _has_toolchain(argv)
