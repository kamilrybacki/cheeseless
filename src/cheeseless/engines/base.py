"""What an engine is, for the built-in ones and for whoever writes another."""

from __future__ import annotations

import subprocess
from abc import abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

_ANSWER_SECONDS = 10


class EngineError(RuntimeError):
    """The turn was not started. The message tells the operator what to do about it."""


@dataclass(frozen=True, slots=True)
class Job:
    """One turn to start. ``command`` needs no particular environment, directory or terminal."""

    command: tuple[str, ...]
    title: str  # for people: "csv-export: coder, turn 2"
    task: str
    role: str
    directory: Path  # the turn's own directory: a safe place to start in, and for logs


class Engine(Protocol):
    """Where turns run. Subclass it and write ``launch``; everything else has a default."""

    # Seconds a turn may take to come alive before it counts as not started. ``math.inf`` means
    # that somebody else starts it, and that they have to be shown what ``launch`` returned.
    patience: float = 60

    @abstractmethod
    def launch(self, job: Job, places: Mapping[str, str]) -> str:
        """Start ``job.command``, do not wait for it, and say where it runs ("herdr w1:p4").

        ``places`` maps each role to what this returned for the role's last turn of the task,
        so that a pane can be used again. Raises :class:`EngineError` if nothing was started.
        """

    def finished(self, job: Job, place: str, ok: bool) -> None:
        """The turn is over. Only for what people see, so it must never raise."""
        return

    def attention(self, task: str, text: str) -> None:
        """The operator has to decide something. A courtesy as well: it must never raise."""
        return


def ask(*argv: str) -> subprocess.CompletedProcess[str]:
    """Run another program's own command line tool. Whether it succeeded is in the exit status."""
    try:
        return subprocess.run(
            [part.replace("\0", " ") for part in argv],  # agents write anything; argv takes no NUL
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_ANSWER_SECONDS,
        )
    except FileNotFoundError as exc:
        hint = "install it, or choose another engine in your cheeseless config"
        raise EngineError(f"{argv[0]} is not on PATH: {hint}") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EngineError(f"{argv[0]} did not answer: {exc}") from exc
