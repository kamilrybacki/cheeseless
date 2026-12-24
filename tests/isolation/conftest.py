"""Every test here ends with the guard and the auditor, whatever else it checks."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.isolation.kit import Arena, Boxes, audit, guard
from tests.isolation.reports import OLD_BWRAP, Reports, finished

# Fixtures with a finished task that several tests look at.
SHARED = {"careless", "course", "finished", "reports", "seen", "story"}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """With ``-n 4``, tests that look at the same task go to the same process. Otherwise each of
    the four would play it for itself."""
    for item in items:
        for name in SHARED & {*getattr(item, "fixturenames", ())}:
            where = "" if name == "reports" else f"-{item.path.stem}"  # that one is for all files
            item.add_marker(pytest.mark.xdist_group(name + where))


@pytest.fixture
def arena(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Arena]:
    arena = Arena(tmp_path, monkeypatch)
    arena.settle()
    yield arena
    task = arena.project.task(latest=True)
    if task is None:
        return
    if (task.root / "worker.log").exists():
        arena.cheeseless("stop")
    audit(task)
    guard(arena)


@pytest.fixture
def boxes(monkeypatch: pytest.MonkeyPatch) -> Boxes:
    """Every box that the host starts for builds, tests and programs."""
    return Boxes.watch(monkeypatch)


@pytest.fixture(scope="session", params=["as installed", "without overlays"])
def reports(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Reports]:
    """One task for all tests that only read what its boxes said, for both kinds of bubblewrap."""
    overlays = request.param == "as installed"
    if not overlays and not OLD_BWRAP.exists():
        pytest.skip("this machine has only one bubblewrap")
    with finished(tmp_path_factory.mktemp("reports"), overlays=overlays) as made:
        yield made
