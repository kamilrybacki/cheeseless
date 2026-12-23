"""Where a turn's process runs.

cheeseless prepares one self-contained command line per turn. An engine starts it somewhere and
returns. Whether the turn is alive, what came out of it and how to stop it is read from the
turn's directory, so none of that is an engine's business and all engines behave the same.
"""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import cast

from cheeseless.config import EngineConfig
from cheeseless.engines.base import Engine, EngineError, Job, ask
from cheeseless.engines.command import Command
from cheeseless.engines.herdr import Herdr
from cheeseless.engines.manual import Manual
from cheeseless.engines.process import Process
from cheeseless.engines.tmux import Tmux

__all__ = ["Engine", "EngineError", "Job", "ask", "load"]

_GROUP = "cheeseless.engines"
_WITHOUT_OPTIONS: dict[str, type[Engine]] = {
    "process": Process,
    "herdr": Herdr,
    "tmux": Tmux,
    "manual": Manual,
}


def load(config: EngineConfig) -> Engine:
    """The configured engine: a built-in one, or one that an installed package registered."""
    name, options = config.name, config.options
    if name == "command":
        return Command(options)
    if name in _WITHOUT_OPTIONS:
        if options:
            raise EngineError(f"engine {name!r} has no options, so remove {', '.join(options)}")
        return _WITHOUT_OPTIONS[name]()
    installed = {point.name: point for point in entry_points(group=_GROUP)}
    if name not in installed:
        known = ", ".join([*_WITHOUT_OPTIONS, "command", *installed])
        raise EngineError(f"unknown engine {name!r}: use one of {known}")
    return cast(Engine, installed[name].load()(options))
