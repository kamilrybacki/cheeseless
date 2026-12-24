"""Run each role in its own Herdr pane, side by side, so that the operator can watch.

Started from a Herdr pane, a task gets a tab next to it. Started from anywhere else, it gets a
workspace of its own in the running session. The focus never moves, and only panes that carry
our label are used again: every Herdr session numbers its panes from one, so an id from an
earlier turn may by now belong to somebody else's pane.
"""

from __future__ import annotations

import json
import os
import shlex
import time
from collections.abc import Mapping
from contextlib import suppress
from typing import Any

from cheeseless.engines.base import Engine, EngineError, Job, ask

_SETTLE_SECONDS = 5


class Herdr(Engine):
    patience = 60  # the pane's shell reads its start-up files first

    def launch(self, job: Job, places: Mapping[str, str]) -> str:
        pane = _pane(job, places)
        # The leading space keeps the line out of the shell's history.
        _herdr("pane", "run", pane, " " + shlex.join(job.command))
        with suppress(EngineError):  # it was started; the rest is only what people see
            _wait(pane, busy=True)  # Herdr forgets an agent whose pane is at its prompt
            _report(pane, "report-agent", "--agent", job.role, "--state", "working")
            _report(pane, "report-metadata", "--title", job.title)
        return f"herdr {pane}"

    def finished(self, job: Job, place: str, ok: bool) -> None:
        pane = place.removeprefix("herdr ")
        with suppress(EngineError):
            _report(pane, "release-agent", "--agent", job.role)
            title = f"{job.title} ({'done' if ok else 'failed'})"
            _report(pane, "report-metadata", "--title", title)

    def attention(self, task: str, text: str) -> None:
        with suppress(EngineError):
            title = f"cheeseless {task}"
            _herdr("notification", "show", title, "--body", text, "--sound", "request")


def _pane(job: Job, places: Mapping[str, str]) -> str:
    """The role's pane from its last turn if it is free, else a new one beside the others."""
    label = f"cheeseless {job.task}"
    ours = {}
    for role, place in places.items():
        pane = _get(place.removeprefix("herdr "))
        if pane.get("label") == f"{label}: {role}":
            ours[role] = pane["pane_id"]
    if job.role in ours:
        with suppress(EngineError):  # closed while we waited for it
            if _wait(ours[job.role], busy=False):
                # People write to a pane as if an agent read it. "don't" leaves an open quote.
                _herdr("pane", "send-keys", ours[job.role], "ctrl+c")
                return str(ours[job.role])
    # The shell outlives the turn and is the operator's, so it opens where cheeseless works.
    settings = ("--cwd", os.getcwd(), "--no-focus")
    if ours:
        beside, direction = list(ours.values())[-1], "right" if len(ours) == 1 else "down"
        made = _herdr("pane", "split", beside, "--direction", direction, *settings)["pane"]
    elif here := _get(os.environ.get("HERDR_PANE_ID", "")):
        workspace = here["workspace_id"]
        tab = _herdr("tab", "create", "--workspace", workspace, "--label", label, *settings)
        made = tab["root_pane"]
    else:
        made = _herdr("workspace", "create", "--label", label, *settings)["root_pane"]
    _herdr("pane", "rename", made["pane_id"], f"{label}: {job.role}")
    return str(made["pane_id"])


def _get(pane: str) -> dict[str, Any]:
    """What Herdr knows about a pane, or nothing. It follows a pane that was moved elsewhere."""
    if pane:
        with suppress(EngineError):
            return dict(_herdr("pane", "get", pane)["pane"])
    return {}


def _wait(pane: str, *, busy: bool) -> bool:
    """Give the pane's shell a moment to start a command, or to get back to its prompt."""
    deadline = time.monotonic() + _SETTLE_SECONDS
    while True:
        info = _herdr("pane", "process-info", "--pane", pane)["process_info"]
        shell = info.get("shell_pid")
        if (info.get("foreground_process_group_id", shell) != shell) == busy:
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)


def _report(pane: str, what: str, *args: str) -> None:
    """Herdr ignores a report whose number is not higher than the last one."""
    _herdr("pane", what, pane, "--source", "cheeseless", "--seq", str(time.time_ns()), *args)


def _herdr(*args: str) -> dict[str, Any]:
    done = ask("herdr", *args)
    if done.returncode:
        raise EngineError(f"Herdr: {_reason(done.stderr)}")
    return dict(json.loads(done.stdout)["result"]) if done.stdout.strip() else {}


def _reason(text: str) -> str:
    try:
        return str(json.loads(text)["error"]["message"])
    except (ValueError, KeyError, TypeError):  # a usage error is plain text
        return text.strip()
