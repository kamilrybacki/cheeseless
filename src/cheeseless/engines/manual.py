"""Start nothing, and leave it to whoever drives cheeseless.

For an operator that has its own way to delegate: an agent that opens panes with its own tools,
or a person with a terminal.
"""

from __future__ import annotations

import math
import shlex
from collections.abc import Mapping

from cheeseless.engines.base import Engine, Job


class Manual(Engine):
    patience = math.inf  # tells cheeseless to show the operator what launch returned, and wait

    def launch(self, job: Job, places: Mapping[str, str]) -> str:
        return f"by hand: {shlex.join(job.command)}"
