"""ADR 0020: an operator toolchain is mounted into build and candidate runs (real bwrap)."""

import os
import subprocess
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.sandbox.bwrap import BwrapSandbox
from cheeseless.domain.toolchain import Mount, Toolchain
from tests.requirements import needs

pytestmark = needs(
    os.access("/usr/bin/bwrap", os.X_OK) and os.access("/usr/bin/python3", os.X_OK),
    "bwrap and python3 are required",
)

SCRIPT = "#!/bin/sh\necho toolchain-says-$TOOL_MODE\n"


@pytest.fixture
def parts(tmp_path: Path) -> tuple[Toolchain, Path, Path]:
    tools = tmp_path / "tools" / "bin"
    tools.mkdir(parents=True)
    (tools / "mytool").write_text(SCRIPT)
    (tools / "mytool").chmod(0o755)
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "seed").write_text("seed")
    work = tmp_path / "work"
    work.mkdir()
    tc = Toolchain(
        name="t",
        mounts=(
            Mount(str(tools), "/opt/toolchain/bin"),
            Mount(str(cache), "/opt/toolchain/cache", "overlay"),
        ),
        path=("/opt/toolchain/bin",),
        env=(("TOOL_MODE", "offline"),),
    )
    return tc, work, cache


def test_candidate_runs_toolchain_from_path_and_cannot_write_ro(
    parts: tuple[Toolchain, Path, Path],
) -> None:
    tc, work, cache = parts
    sandbox = BwrapSandbox(toolchain=tc)
    with sandbox.scratch() as scratch:
        launcher = sandbox.launcher(work, (), scratch)
        run = subprocess.run(  # noqa: S603
            [*launcher, "mytool"], capture_output=True, text=True, timeout=60, check=False
        )
        assert run.stdout.strip() == "toolchain-says-offline", run.stderr
        probe = (
            "import os;"
            "\ntry: open('/opt/toolchain/bin/new','w').write('x'); print('WROTE')"
            "\nexcept OSError: print('RO')"
            "\nopen('/opt/toolchain/cache/scribble','w').write('x'); print('OVERLAY-WRITE-OK')"
        )
        run = subprocess.run(  # noqa: S603
            [*launcher, "python3", "-c", probe],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert run.stdout.split() == ["RO", "OVERLAY-WRITE-OK"], run.stderr
    assert not (cache / "scribble").exists()
    assert not (Path(tc.mounts[0].host) / "new").exists()


def test_build_step_sees_the_toolchain(parts: tuple[Toolchain, Path, Path]) -> None:
    tc, work, _ = parts
    out = BwrapSandbox(toolchain=tc).build(work, [["sh", "-c", "mytool > built.txt"]], env=())
    assert out.ok
    assert (work / "built.txt").read_text().strip() == "toolchain-says-offline"


def test_without_toolchain_the_tool_is_absent(parts: tuple[Toolchain, Path, Path]) -> None:
    _, work, _ = parts
    out = BwrapSandbox().build(work, [["sh", "-c", "mytool"]], env=())
    assert not out.ok
