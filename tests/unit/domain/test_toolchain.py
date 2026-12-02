"""Toolchain value type: shape checks only; host checks live with the sandbox adapter."""

import pytest

from cheeseless.domain.toolchain import Mount, Toolchain, ToolchainError

OK = Mount("/home/x/.local/bin", "/opt/toolchain/bin")


def _tc(**kw: object) -> Toolchain:
    base: dict[str, object] = {"name": "uv", "mounts": (OK,)}
    return Toolchain(**{**base, **kw})  # type: ignore[arg-type]


def test_valid_round_trip() -> None:
    tc = _tc(
        mounts=(OK, Mount("/c", "/opt/toolchain/cache", "overlay")),
        path=("/opt/toolchain/bin",),
        env=(("UV_OFFLINE", "1"),),
    )
    assert Toolchain.from_json(tc.to_json()) == tc


@pytest.mark.parametrize(
    "host",
    ["/", "/proc", "/sys/kernel", "/dev", "rel/path", "/a/../b", "/a/", "", "/a\x00b"],
)
def test_bad_host_refused(host: str) -> None:
    with pytest.raises(ToolchainError):
        Mount(host, "/opt/toolchain/x")


@pytest.mark.parametrize(
    "inside",
    ["/opt/toolchain", "/opt/toolchainx/a", "/usr/bin", "/opt/toolchain/../etc", "/w/abcd"],
)
def test_inside_must_be_below_root(inside: str) -> None:
    with pytest.raises(ToolchainError):
        Mount("/a", inside)


def test_mode_must_be_known() -> None:
    with pytest.raises(ToolchainError):
        Mount("/a", "/opt/toolchain/a", "rw")


def test_mounts_may_not_overlap_or_repeat() -> None:
    nested = Mount("/b", "/opt/toolchain/bin/sub")
    for other in (OK, nested):
        with pytest.raises(ToolchainError):
            _tc(mounts=(OK, other))


def test_needs_a_mount_and_a_good_name() -> None:
    with pytest.raises(ToolchainError):
        _tc(mounts=())
    with pytest.raises(ToolchainError):
        _tc(name="Bad Name")


@pytest.mark.parametrize(
    "entry", ["/usr/bin", "/opt/toolchain/other", "bin", "/opt/toolchain/bin:/x"]
)
def test_path_entries_must_be_inside_a_mount(entry: str) -> None:
    with pytest.raises(ToolchainError):
        _tc(path=(entry,))


@pytest.mark.parametrize(
    "env",
    [(("PATH", "/x"),), (("HOME", "/x"),), (("LD_PRELOAD", "x"),), (("a", "1"),), (("A", "x\ny"),)],
)
def test_env_rules_reused(env: tuple[tuple[str, str], ...]) -> None:
    with pytest.raises(ToolchainError):
        _tc(env=env)


def test_env_repeat_refused_and_path_hint() -> None:
    with pytest.raises(ToolchainError):
        _tc(env=(("A", "1"), ("A", "2")))
    with pytest.raises(ToolchainError, match="path"):
        _tc(env=(("PATH", "/x"),))


def test_from_json_rejects_garbage() -> None:
    for raw in ({}, {"name": "x", "mounts": "no", "path": [], "env": []}):
        with pytest.raises(ToolchainError):
            Toolchain.from_json(raw)
