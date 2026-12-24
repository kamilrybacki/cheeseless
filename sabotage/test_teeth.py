"""Take one protection away at a time, and expect the test for it to fail."""

from __future__ import annotations

import importlib
import os
import pkgutil
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import sabotage
from sabotage import Case

ROOT = Path(__file__).parents[1]
_MOST_MEMORY = 4 * 2**30  # bytes, for one process
CASES: list[Case] = [
    case
    for module in pkgutil.iter_modules(sabotage.__path__)
    if not module.name.startswith("test_")
    for case in importlib.import_module(f"sabotage.{module.name}").CASES
]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.what)
def test_somebody_notices(case: Case, tmp_path: Path) -> None:
    for name in ("src", "tests"):
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(ROOT / name, tmp_path / name, symlinks=True, ignore=ignore)
    for name in ("pyproject.toml", "README.md", "docs"):  # some tests read them
        (tmp_path / name).symlink_to(ROOT / name)
    broken = tmp_path / "src" / "cheeseless" / case.file
    text = broken.read_text()
    assert text.count(case.old) == 1, f"{case.file} has changed: bring this case up to date"
    broken.write_text(text.replace(case.old, case.new))
    env = {**os.environ, "PYTHONPATH": f"{tmp_path / 'src'}", "PYTHONDONTWRITEBYTECODE": "1"}
    pytest_ = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-n0"]
    done = subprocess.run(
        # Without its protection something may eat all the memory there is.
        ["prlimit", f"--data={_MOST_MEMORY}", *pytest_, case.test],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    printed = f"{done.stdout}\n{done.stderr}"
    if done.returncode == 0 and re.match(r"\d+ skipped", done.stdout.splitlines()[-1]):
        pytest.skip("the test for it cannot run on this machine")
    # Anything but a failed test is a broken case: no such test, a syntax error ... The guard at the
    # end of a test may find something as well, and that is an error for pytest.
    assert done.returncode == 1 and " failed" in done.stdout.splitlines()[-1], printed[-3000:]
    assert case.says in printed, printed[-3000:]
