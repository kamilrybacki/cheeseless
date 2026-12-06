"""The operator pane's terminal rules (ADR 0033).

`cheeseless operator-pane` is meant to run inside a terminal that a host application owns and
shows to a person. This module holds what makes that safe to hand over: the process needs a
real terminal on stdin and stdout that is also its controlling terminal, it reads nothing from
its argv, and the only free text it accepts is a plain name. The code challenge itself stays
ADR 0017's: it is asked by the presence port on ``/dev/tty`` and nothing here can answer it.

This module starts no process and opens no socket. A pane that decides and exits cannot hand
its terminal to an agent.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable

BANNER = (
    "cheeseless operator pane: the decision below is yours. An agent cannot make it for you.\n"
    "Type the code only if you are looking at this terminal and mean to confirm.\n"
)
ACTOR_PROMPT = "your name (recorded with the approval): "
_ACTOR = re.compile(r"[A-Za-z0-9._@-]{1,64}")


class OperatorPaneRefused(Exception):
    """The pane will not run here. Nothing was asked and nothing was decided."""


def _controlling_pgrp(fd: int) -> int:
    try:
        return os.tcgetpgrp(fd)  # ENOTTY unless fd is this session's controlling terminal
    except OSError as exc:
        raise OperatorPaneRefused(
            "stdin and stdout must be the controlling terminal of this pane"
        ) from exc


def require_operator_terminal() -> None:
    """Refuse unless stdin and stdout are one terminal and it is the controlling terminal.

    The code prompt is written to ``/dev/tty``. Requiring that it is the very terminal the
    operator reads (stdout) and types into (stdin) closes the case where a prompt is shown
    in one place while a pipe or another terminal feeds the process.
    """
    for fd in (0, 1):
        if not os.isatty(fd):
            raise OperatorPaneRefused("stdin and stdout must be a terminal")
    try:
        same = os.ttyname(0) == os.ttyname(1)
    except OSError as exc:
        raise OperatorPaneRefused("could not identify the terminal") from exc
    if not same:
        raise OperatorPaneRefused("stdin and stdout are different terminals")
    if _controlling_pgrp(0) != os.getpgrp() or _controlling_pgrp(1) != os.getpgrp():
        raise OperatorPaneRefused("the pane is not the foreground job of its terminal")


def ask_actor(read: Callable[[str], str] = input) -> str:
    """The name to record, typed by the operator in the pane. A name, not a payload."""
    try:
        typed = read(ACTOR_PROMPT).strip()
    except (EOFError, KeyboardInterrupt, OSError) as exc:
        raise OperatorPaneRefused("no name was typed") from exc
    if _ACTOR.fullmatch(typed) is None:
        raise OperatorPaneRefused("the name must be 1-64 of letters, digits and . _ @ -")
    return typed


__all__ = [
    "ACTOR_PROMPT",
    "BANNER",
    "OperatorPaneRefused",
    "ask_actor",
    "require_operator_terminal",
]
