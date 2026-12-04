"""``/proc/<pid>/stat`` parsing in the test helpers survives odd process names."""

from __future__ import annotations

import pytest

from tests.support import parent_of


@pytest.mark.parametrize(
    ("stat", "ppid"),
    [
        ("123 (python3) S 45 123 123 0", 45),
        ("123 (tmux: server) S 1 123 123 0", 1),
        ("123 (a) b) S 7 1 1 0", 7),
        ("123 (x", None),
        ("123 (x) S", None),
        ("123 (x) S abc", None),
    ],
)
def test_parent_of(stat: str, ppid: int | None) -> None:
    assert parent_of(stat) == ppid
