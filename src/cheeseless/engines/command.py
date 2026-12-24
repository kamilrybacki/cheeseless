"""Hand each turn to any launcher, described as a template in the config.

These names are replaced wherever they stand: ``{title}``, ``{task}``, ``{role}``,
``{directory}``, and ``{command}`` for the command line as one string, quoted for a shell. An
element that is exactly ``{command...}`` becomes the command line, one element per argument.
Everything else is passed on as it is, other braces included.
"""

from __future__ import annotations

import re
import shlex
import subprocess
from collections.abc import Mapping, Sequence
from contextlib import suppress
from itertools import pairwise
from pathlib import Path
from typing import Any

from cheeseless.engines.base import Engine, EngineError, Job, ask

_SETTLE_SECONDS = 3
_ARGUMENTS = "{command...}"


class Command(Engine):
    def __init__(self, options: Mapping[str, Any]) -> None:
        if unknown := sorted(set(options) - {"command", "attention"}):
            raise EngineError(f"engine 'command' does not know {', '.join(unknown)}")
        self._command = _template(options, "command")
        self._attention = _template(options, "attention")
        if _ARGUMENTS not in self._command and not any("{command}" in p for p in self._command):
            example = f'["xterm", "-e", "{_ARGUMENTS}"]'
            raise EngineError(f"engine 'command' needs a command to start turns with: {example}")
        pairs = pairwise(self._attention)
        if any(re.fullmatch(r"-\w*c", flag) and "{text}" in script for flag, script in pairs):
            raise EngineError(
                "engine 'command': {text} may contain what an agent wrote, so it cannot be part "
                'of a script. Use ["sh", "-c", "... \\"$1\\"", "sh", "{text}"]'
            )

    def launch(self, job: Job, places: Mapping[str, str]) -> str:
        values = {
            "title": job.title,
            "task": job.task,
            "role": job.role,
            "directory": str(job.directory),
            "command": shlex.join(job.command),
        }
        argv = _fill(self._command, values, job.command)
        with (job.directory / "launcher.log").open("w+", errors="replace") as log:
            try:
                code = subprocess.Popen(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    cwd=job.directory,
                    start_new_session=True,
                ).wait(_SETTLE_SECONDS)
            except OSError as exc:
                raise EngineError(f"cannot start {argv[0]}: {exc.strerror}") from exc
            except subprocess.TimeoutExpired:
                code = 0  # like xterm, it stays for as long as its window is open
            if code:
                log.seek(0)
                raise EngineError(f"{argv[0]} failed with status {code}: {log.read()[-500:]}")
        return Path(argv[0]).name

    def attention(self, task: str, text: str) -> None:
        if self._attention:
            with suppress(EngineError):
                ask(*_fill(self._attention, {"task": task, "text": text}))


def _template(options: Mapping[str, Any], name: str) -> list[str]:
    value = options.get(name, [])
    if not isinstance(value, list) or not all(isinstance(part, str) for part in value):
        raise EngineError(f"engine 'command': {name} must be a list of strings")
    return value


def _fill(
    template: Sequence[str], values: Mapping[str, str], command: Sequence[str] = ()
) -> list[str]:
    argv: list[str] = []
    for part in template:
        if part == _ARGUMENTS:
            argv += command
        else:
            argv.append(re.sub(r"\{(\w+)\}", lambda m: values.get(m[1], m[0]), part))
    return argv
