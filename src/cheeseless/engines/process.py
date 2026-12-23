"""Run each turn as a background process. The default, because it needs nothing installed."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Mapping

from cheeseless.engines.base import Engine, EngineError, Job

# The turn is a child of this short-lived helper, not of the caller. An agent that runs
# cheeseless often kills the whole process tree of a command that takes too long; the turn is
# no longer in that tree. It writes to the helper's stderr, which is the log.
_DETACH = (
    "import subprocess, sys;"
    "print(subprocess.Popen(sys.argv[1:], stdout=2, start_new_session=True).pid)"
)


class Process(Engine):
    patience = 15

    def launch(self, job: Job, places: Mapping[str, str]) -> str:
        with (job.directory / "console.log").open("ab") as log:
            helper = subprocess.run(
                [sys.executable, "-I", "-c", _DETACH, *job.command],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=log,
                cwd=job.directory,
            )
        if helper.returncode:
            raise EngineError(f"the turn could not be started, see {log.name}")
        return f"process {helper.stdout.decode().strip()}"
