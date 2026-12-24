"""How to talk to an agent's CLI without a terminal.

One turn is one process: the prompt goes in on stdin, lines come out, the process exits. A
driver knows the flags that make its CLI behave like that and how to read what it prints.
:func:`locate` finds an installed CLI and what must be mounted for it to run inside a box.

Every flag and variable here was tried on Claude Code 2.1.357 and Codex 0.180.0.
"""

from __future__ import annotations

import base64
import json
import math
import os
import shlex
import shutil
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cheeseless.config import AgentConfig, ConfigError, kept_logins
from cheeseless.sandbox import BASE_PATH, WORK, Mount

_TEXT_LIMIT = 100_000


@dataclass(slots=True)
class Progress:
    """What the output said so far. ``over``: the CLI itself reported the end of the turn."""

    session: str = ""
    text: str = ""
    error: str = ""
    cost: float = 0.0
    over: bool = False


@dataclass(frozen=True, slots=True)
class Login:
    """A login that a CLI has on this machine, cut down to what one turn needs.

    It never holds what the CLI renews its login with. That works only once: an agent that used it
    would log the operator out.
    """

    env: Mapping[str, str] = field(default_factory=dict)
    files: Mapping[str, str] = field(default_factory=dict)  # by their path in HOME
    until: float = math.inf  # when it ends, in seconds since 1970


class Driver:
    """Runs anything that reads a prompt on stdin. What it prints is its answer; no sessions."""

    reports = False  # does the CLI say when a turn is over, or does only its exit status tell?
    login = "log in"  # how to get a login that agents can use
    renews: tuple[str, ...] = ()  # with these arguments the CLI renews a login that is about to end

    def borrow(self) -> Login | None:
        """The login that this CLI has on this machine, if there is one."""
        return None

    def argv(self, agent: AgentConfig, session: str, *, alone: bool = False) -> list[str]:
        """The command line of one turn. The prompt goes to stdin.

        ``alone``: take no orders from the project. The test writer works like that, because a coder
        of an earlier task may have left instructions there, or commands that would run right next
        to the hidden tests.
        """
        return [*agent.command, *agent.args]

    def env(self, given: Mapping[str, str]) -> dict[str, str]:
        """The variables of the CLI, made from the operator's."""
        return dict(given)

    def read(self, line: str, progress: Progress) -> str:
        """Take in a line of output, whatever it is. Returns what people should see, or ""."""
        progress.text = f"{progress.text}{line}\n"[-_TEXT_LIMIT:]
        return short(line)


def clean(text: str) -> str:
    """``text`` as it may be shown: with control codes, an agent could take over a terminal."""
    return "".join(c if c.isprintable() or c in "\n\t" else " " for c in text)


def short(text: str) -> str:
    """One clean line."""
    line = " ".join(clean(text[:1000]).split())
    return line if len(line) <= 200 else f"{line[:199]}…"


def _get[T: (str, float, list[Any], dict[str, Any])](data: object, kind: type[T], *path: str) -> T:
    """``data[a][b]`` if it is there and of this kind, otherwise an empty one. Never fails."""
    for key in path:
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, kind) else kind()


class _Events(Driver):
    """A CLI that prints one JSON object per line."""

    reports = True

    def read(self, line: str, progress: Progress) -> str:
        try:
            return short(self.event(_get(json.loads(line, parse_int=float), dict), progress))
        except (ValueError, RecursionError):  # a warning is worth showing, half an event is not
            return "" if line.lstrip().startswith("{") else short(line)

    def event(self, event: dict[str, Any], progress: Progress) -> str:
        raise NotImplementedError


def _saved(cli: str) -> dict[str, Any]:
    """What ``cli`` has written down when somebody logged in."""
    try:
        return _get(json.loads(kept_logins()[cli].expanduser().read_text()), dict)
    except (OSError, ValueError):
        return {}


class _Claude(_Events):
    login = "start `claude` in a terminal and log in"
    renews = ("auth", "status")
    # The first two go around the box's allowlist. The others outlive the turn or leave /work:
    # while one of them runs, ``claude -p`` does not exit, however finished its turn is.
    _denied = "WebSearch,WebFetch,Monitor,ScheduleWakeup,CronCreate,Workflow,EnterWorktree"
    _quiet = {
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",  # updates, telemetry, error reports
        "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
    }

    def argv(self, agent: AgentConfig, session: str, *, alone: bool = False) -> list[str]:
        argv = [*agent.command, "-p", "--output-format", "stream-json", "--verbose"]
        argv += ["--permission-mode", "bypassPermissions", "--strict-mcp-config"]
        argv += ["--disallowedTools", self._denied]
        argv += ["--setting-sources", "user"] if alone else []  # no hooks, skills or CLAUDE.md
        argv += ["--model", agent.model] if agent.model else []
        return [*argv, *(["--resume", session] if session else []), *agent.args]

    def borrow(self) -> Login | None:
        saved = _get(_saved("claude"), dict, "claudeAiOauth")
        token, until = _get(saved, str, "accessToken"), saved.get("expiresAt")
        if not token:
            return None
        ends = until / 1000 if isinstance(until, int | float) else math.inf
        return Login(env={"CLAUDE_CODE_OAUTH_TOKEN": token}, until=ends)

    def env(self, given: Mapping[str, str]) -> dict[str, str]:
        """Given both credentials the CLI takes the API key, which is billed by the token."""
        spared = "ANTHROPIC_API_KEY" if "CLAUDE_CODE_OAUTH_TOKEN" in given else ""
        return {**self._quiet, **{k: v for k, v in given.items() if k != spared}}

    def event(self, event: dict[str, Any], progress: Progress) -> str:
        progress.session = _get(event, str, "session_id") or progress.session
        kind = event.get("type")
        if kind == "result":
            errors = [_get(event, str, "result"), *_get(event, list, "errors"), "unknown error"]
            progress.over = True
            progress.text = errors[0] or progress.text
            progress.error = next(str(e) for e in errors if e) if event.get("is_error") else ""
            # Not total_cost_usd: that counts from the start of the session, over all its turns.
            spent = _get(event, dict, "model_usage_since_last_result")
            progress.cost += sum(_get(used, float, "costUSD") for used in spent.values())
        elif kind == "assistant":
            blocks = _get(event, list, "message", "content")
            said = "\n".join(filter(None, (_get(b, str, "text") for b in blocks)))
            if said and not event.get("parent_tool_use_id"):
                progress.text = said
            return " ".join([said, *(_call(b) for b in blocks if _get(b, str, "name"))])
        elif event.get("subtype") == "api_retry":
            return f"no answer from the API ({_get(event, str, 'error')}), trying again"
        return ""


def _call(block: object) -> str:
    """A tool call the way a person would write it down: ``$ pytest -q``, ``edit src/app.py``."""
    if command := _get(block, str, "input", "command"):
        return f"$ {command}"
    keys = ("file_path", "pattern", "path", "description")
    about = filter(None, (_get(block, str, "input", key) for key in keys))
    return " ".join([_get(block, str, "name").lower(), *about]).replace(f"{WORK}/", "")


class _Codex(_Events):
    """With a ChatGPT login, a box does not reach auth.openai.com: once its token has expired, Codex
    would ask there for a new one dozens of times, and it has nothing to get one with."""

    login = "run `codex login`"
    renews = ("doctor",)
    # By default it fetches plugins from GitHub and feature gates at every start, and offers
    # the agent the connectors of the operator's ChatGPT account.
    _quiet = (
        *("--web-search", "disabled", "--disable", "plugins", "--disable", "apps"),
        *("--disable", "statsig_gates", "-c", "analytics.enabled=false"),
    )

    def borrow(self) -> Login | None:
        saved = _saved("codex")
        token = _get(saved, str, "tokens", "access_token")
        if not (token or _get(saved, str, "OPENAI_API_KEY")):
            return None
        if token:  # Codex insists on having the field
            saved["tokens"]["refresh_token"] = ""
        return Login(files={".codex/auth.json": json.dumps(saved)}, until=_expiry(token))

    def argv(self, agent: AgentConfig, session: str, *, alone: bool = False) -> list[str]:
        argv = [*agent.command, "exec", "--json", "--skip-git-repo-check"]
        argv += ["--dangerously-bypass-approvals-and-sandbox", *self._quiet]
        argv += ["-c", "project_doc_max_bytes=0"] if alone else []  # no AGENTS.md
        argv += ["--model", agent.model] if agent.model else []
        return [*argv, *agent.args, *(["resume", session] if session else [])]

    def event(self, event: dict[str, Any], progress: Progress) -> str:
        item = event.get("item")
        match event.get("type"), _get(item, str, "type"):
            case "thread.started", _:
                progress.session = _get(event, str, "thread_id")
            case "turn.completed", _:
                progress.over, progress.error = True, ""
            case "turn.failed", _:
                progress.over = True
                progress.error = _get(event, str, "error", "message") or "unknown error"
                if "401" in progress.error:
                    renew = "a ChatGPT login that expired is renewed by running `codex` once here"
                    progress.error += f". The key or login was not accepted; {renew}"
            case "error", _:  # often only a lost connection that is about to be picked up again
                progress.error = _get(event, str, "message")
                return progress.error
            case "item.started", "command_execution":
                command = _get(item, str, "command")  # "/bin/bash -lc 'make test'"
                words = shlex.split(command)
                return f"$ {words[-1] if words[1:2] in (['-lc'], ['-c']) else command}"
            case "item.completed", "file_change":
                paths = (_get(change, str, "path") for change in _get(item, list, "changes"))
                return f"edit {', '.join(paths)}".replace(f"{WORK}/", "")
            case "item.completed", "agent_message":
                progress.text = _get(item, str, "text")
                return progress.text
        return ""


def _expiry(token: str) -> float:
    """When a JSON web token ends, as it says itself."""
    try:
        claims = json.loads(base64.urlsafe_b64decode(f"{token.split('.')[1]}=="))
        return float(claims["exp"])
    except (IndexError, KeyError, TypeError, ValueError):
        return math.inf


_DRIVERS = {"claude": _Claude(), "codex": _Codex(), "command": Driver()}


def driver(name: str) -> Driver:
    if name not in _DRIVERS:
        raise ConfigError(f"unknown driver {name!r}: use one of {', '.join(_DRIVERS)}")
    return _DRIVERS[name]


@dataclass(frozen=True, slots=True)
class Located:
    """An installed CLI as a box sees it: everything has the same path as on the host."""

    argv0: str
    mounts: tuple[Mount, ...] = ()
    path: tuple[str, ...] = ()


def locate(command: str, mounted: Iterable[str] = ()) -> Located:
    """Find ``command`` on PATH and work out what a box needs to run it.

    ``mounted`` are host paths the box has anyway. Nothing is worked out below them, which is
    how an operator helps with an installation that is not understood here.
    """
    there = [Path(p).expanduser().absolute() for p in ("/usr", "/bin", "/sbin", *mounted)]
    file, path = _which(command, "install it, or give its full path in `command`"), []
    if not _below(file, there):
        file = file.resolve()
    needed = _needs(file, there)
    if interpreter := _interpreter(file):
        found = _which(interpreter, f"{file} runs with it")
        needed += _needs(found, there)
        if "/" not in interpreter and str(found.parent) not in BASE_PATH.split(":"):
            path = [str(found.parent)]
    for root in needed:
        if Path.home().resolve().is_relative_to(root.resolve()):
            raise ConfigError(
                f"{file} would need all of {root} inside the box: move it to a directory of its "
                "own, or list the files it needs in `mounts` for this agent"
            )
    mounts = tuple(Mount(root.resolve(), str(root)) for root in dict.fromkeys(needed))
    return Located(str(file), mounts, tuple(path))


def _which(command: str, hint: str) -> Path:
    if found := shutil.which(os.path.expanduser(command)):
        return Path(found).absolute()
    raise ConfigError(f"{command} is not on PATH: {hint}")


def _below(file: Path, roots: Iterable[Path]) -> bool:
    return any(file.is_relative_to(root) for root in roots)


def _needs(file: Path, there: Sequence[Path]) -> list[Path]:
    """The directories ``file`` cannot run without: a package tree, a Python, or just its own.
    A link needs its target as well, at the very path it names."""
    prefix, packages = file.parent.parent, [p for p in file.parents if p.name == "node_modules"]
    if _below(file, there):
        needed = []
    elif packages:
        needed = packages[-1:]
    elif (prefix / "pyvenv.cfg").exists():
        needed = [prefix]
    elif any(prefix.glob("lib/python3*/os.py")):  # not all of it: it may be ~/.local
        needed = [prefix / "bin", prefix / "lib"]
    else:
        needed = [file.parent]
    if file.is_symlink():
        target = os.path.normpath(file.parent.resolve() / file.readlink())
        needed += _needs(Path(target), there)
    return needed


def _interpreter(file: Path) -> str:
    """What a script's first line says it runs with: a path, a name to look up, or ""."""
    with file.open("rb") as handle:
        first = handle.readline(4096).decode(errors="replace")
    words = first[2:].split() if first.startswith("#!") else []
    words = [w for w in words if Path(w).name != "env" and not w.startswith("-") and "=" not in w]
    return words[0] if words else ""
