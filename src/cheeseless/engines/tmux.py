"""Run each role in its own tmux window, so that the operator can watch.

Inside tmux the windows open in the operator's session. Elsewhere they get a session of their
own, which ``tmux attach -t cheeseless`` shows. A window stays open when its turn ends.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from contextlib import suppress

from cheeseless.engines.base import Engine, EngineError, Job, ask

_SESSION = "cheeseless"
_MARK = "@cheeseless"  # pane ids start over with every tmux server, so our panes carry a mark


class Tmux(Engine):
    patience = 30

    def launch(self, job: Job, places: Mapping[str, str]) -> str:
        pane = _pane(job, places.get(job.role, "").removeprefix("tmux "))
        # tmux starts these arguments itself, without a shell; -k ends what the last turn left.
        _tmux("respawn-pane", "-k", "-t", pane, "-c", _literal(str(job.directory)), *job.command)
        return f"tmux {pane}"

    def attention(self, task: str, text: str) -> None:
        line = " ".join(f"cheeseless {task}: {text}".split())[:300]  # tmux refuses long commands
        with suppress(EngineError):
            _tmux("display-message", "-d", "10000", _literal(line).replace("%", "%%"))


def _pane(job: Job, last: str) -> str:
    """The role's pane from its last turn, or one in a new window."""
    mark = f"{job.task} {job.role}"
    if last:
        with suppress(EngineError):
            if _tmux("display-message", "-p", "-t", last, f"#{{{_MARK}}}") == mark:
                return last
    window = ("-d", "-P", "-F", "#{pane_id}", "-n", mark, "cat")  # cat only holds the place
    if os.environ.get("TMUX"):
        pane = _tmux("new-window", *window)
    else:
        try:
            pane = _tmux("new-window", "-t", f"={_SESSION}:", *window)
        except EngineError:
            pane = _tmux("new-session", "-s", _SESSION, *window)
    _tmux("set-option", "-p", "-t", pane, "remain-on-exit", "on")
    _tmux("set-option", "-p", "-t", pane, _MARK, mark)
    return pane


def _literal(text: str) -> str:
    """tmux expands ``#{...}`` and even runs ``#(...)`` in arguments; this text is only text."""
    return text.replace("#", "##")


def _tmux(*args: str) -> str:
    """A ``;`` at the end of any argument would end the tmux command there."""
    done = ask("tmux", *(f"{a[:-1]}\\;" if a.endswith(";") else a for a in args))
    if done.returncode:
        raise EngineError(f"tmux {args[0]}: {done.stderr.strip()}")
    return done.stdout.strip()
