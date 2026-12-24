"""Does anybody notice when a protection is gone?

A test for a protection is worth something only if it fails without it. Every :class:`Case` takes
one protection out of a copy of cheeseless, and ``test_teeth.py`` checks that the test which is for
it fails. This takes a while, so it is not part of the usual run: ``uv run pytest sabotage -n 4``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    what: str  # the protection that is taken away, in a few words
    file: str  # below src/cheeseless
    old: str  # stands there exactly once
    new: str
    test: str  # the test that has to fail, as pytest names it
    says: str = ""  # found in what pytest prints, so that it fails for the right reason
