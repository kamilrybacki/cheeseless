"""The operator's commands as MCP tools, over stdio.

Both generations of the protocol are served: the one that opens with ``initialize``, and the
stateless one of 2026-07-28, where each request names its version and ``server/discover`` replaces
the handshake. Results carry what the newer one asks for; older clients ignore it.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
import threading
import traceback
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from cheeseless import __version__
from cheeseless.operator import Operator, OperatorError, Reply
from cheeseless.state import AGENTS

_STATELESS = "2026-07-28"
_WITH_HANDSHAKE = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_META = "io.modelcontextprotocol"
_WAIT, _LONGEST_WAIT = 45.0, 50.0  # some clients give up on a tool after 60 seconds
_INSTRUCTIONS = (
    "cheeseless has programs written by agents that never see the acceptance tests. You are its "
    "operator: call `guide` once before anything else, then do what the `Next:` line of each reply "
    "says."
)

Given = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Tool:
    about: str  # a model reads this with every request, so: when to use it, in few words
    run: Callable[[Operator, Given], Reply] | None  # None: only the guide, which needs no project
    takes: Mapping[str, dict[str, Any]] = field(default_factory=dict)
    needs: tuple[str, ...] = ()
    looks: bool = False  # changes nothing


def _text(about: str) -> dict[str, Any]:
    return {"type": "string", "description": about}


def _flag(about: str) -> dict[str, Any]:
    return {"type": "boolean", "description": about}


def _seconds(about: str) -> dict[str, Any]:
    return {
        "type": "number",
        "description": f"{about} (default {_WAIT:g}, at most {_LONGEST_WAIT:g})",
    }


def _wait(value: float = _WAIT) -> float:
    return min(float(value), _LONGEST_WAIT)


_ROLE = {"type": "string", "enum": list(AGENTS)}
TOOLS: dict[str, Tool] = {
    "contract": Tool(
        "Check the contract in acceptance/contract. Give the text of spec.md or criteria.yaml to "
        "write that file first. Use it before a task starts and whenever the contract changes.",
        lambda o, g: o.contract(g.get("spec", ""), g.get("criteria", "")),
        {"spec": _text("all of spec.md"), "criteria": _text("all of criteria.yaml")},
    ),
    "status": Tool(
        "Where the task stands and what to do next. Use it when you come back to a task.",
        lambda o, _g: o.status(),
        looks=True,
    ),
    "step": Tool(
        "Start the next stage: one agent's turn and the checks after it. The work goes on when "
        "this returns; then use wait.",
        lambda o, g: o.step(
            wait=_wait(g.get("wait", _WAIT)),
            everything=g.get("all", False),
            more=g.get("more", False),
        ),
        {
            "wait": _seconds("seconds to watch it"),
            "all": _flag("go on until the operator is needed"),
            "more": _flag("allow more turns after a limit was reached and the user agreed"),
        },
    ),
    "wait": Tool(
        "Watch the work that is going on. Call it again as long as the state is running.",
        lambda o, g: o.wait(_wait(g.get("seconds", _WAIT))),
        {"seconds": _seconds("how long")},
        looks=True,
    ),
    "tell": Tool(
        "Send a message to a role: the answer to its question, or what the user wants changed.",
        lambda o, g: o.tell(g["role"], g["text"], force=g.get("force", False)),
        {
            "role": _ROLE,
            "text": _text("the message"),
            "force": _flag("send it although it seems to quote hidden tests"),
        },
        ("role", "text"),
    ),
    "approve": Tool(
        "Lock the tests. Only after the user has seen the summary and said yes.",
        lambda o, g: o.approve(g.get("tests", ""), by=g["by"]),
        {
            "tests": _text("the id of the tests that the user has seen, from that reply"),
            "by": _text("the name of the person who said yes"),
        },
        ("by",),
    ),
    "assign": Tool(
        "Give a role to another agent, for example when a login or a quota has run out.",
        lambda o, g: o.assign(g["role"], g["agent"]),
        {"role": _ROLE, "agent": _text("its name in the settings, e.g. codex")},
        ("role", "agent"),
    ),
    "stop": Tool(
        "End the work that is going on. The task stays, and step continues it.",
        lambda o, _g: o.stop(),
    ),
    "log": Tool(
        "What happened so far, or one turn in full. Use it to find out why something failed.",
        lambda o, g: o.log(
            last=g.get("last", 20), turn=g.get("turn", 0), hidden=g.get("hidden", False)
        ),
        {
            "last": {"type": "integer", "description": "how many lines (default 20)"},
            "turn": {"type": "integer", "description": "one turn, by its number after #"},
            "hidden": _flag("include what is about the hidden tests; only if the user asks"),
        },
        looks=True,
    ),
    "guide": Tool(
        "How to be the operator, on one page. Read it before you use any other tool here.",
        None,
        looks=True,
    ),
}

# -- the same words for another reader ---------------------------------------------------------

_COMMAND = re.compile(r"([Rr]un )?`cheeseless ([a-z]+)([^`]*)`")
_IN_ORDER = {
    "tell": ("role", "text"),
    "assign": ("role", "agent"),
    "wait": ("seconds",),
    "approve": ("tests",),
}


def in_tool_terms(text: str) -> str:
    """Name tools where a text names commands: ``cheeseless step --more`` is ``step(more=true)``."""
    return _COMMAND.sub(_as_call, text)


def _as_call(found: re.Match[str]) -> str:
    run, name, rest = found.groups()
    if name not in TOOLS:
        return found[0]  # a command for a terminal, such as doctor
    try:
        args = ", ".join(f"{key}={value}" for key, value in _arguments(name, shlex.split(rest)))
    except (ValueError, LookupError, RuntimeError):
        return found[0]  # not one of ours: agents are quoted in replies, and write what they like
    verb = {"Run ": "Call ", "run ": "call "}.get(run, "")
    return f"{verb}`{name}({args})`" if args else f"{verb}`{name}`"


def _arguments(name: str, words: list[str]) -> Iterator[tuple[str, str]]:
    in_order = iter(_IN_ORDER.get(name, ()))
    while words:
        word = words.pop(0)
        key = "last" if word == "-n" else word[2:] if word.startswith("--") else next(in_order)
        kind = TOOLS[name].takes[key]["type"]
        if kind == "boolean":
            yield key, "true"
        else:
            value = words.pop(0) if word.startswith("-") else word
            yield key, value if value.isdigit() and kind != "string" else json.dumps(value)


def _all_in_tool_terms(value: Any) -> Any:
    if isinstance(value, str):
        return in_tool_terms(value)
    if isinstance(value, Mapping):
        return {key: _all_in_tool_terms(item) for key, item in value.items()}
    return [_all_in_tool_terms(item) for item in value] if isinstance(value, list) else value


# -- the protocol ------------------------------------------------------------------------------


class _Refused(Exception):
    def __init__(self, code: int, message: str, **data: Any) -> None:
        super().__init__(message)
        self.error = {"code": code, "message": message, **({"data": data} if data else {})}


class Server:
    """Serves the repository ``repo``; without one, each call has to name its repository.

    The second way is for one server behind a gateway that is used for several projects.
    """

    def __init__(self, repo: Path | None, out: TextIO) -> None:
        self._repo, self._out = repo, out
        self._writing = threading.Lock()

    def take(self, line: bytes) -> None:
        """Handle one message. Tool calls get a thread each: a long wait must not block others."""
        try:
            message = json.loads(line)
        except ValueError:
            self._send({"id": None, "error": {"code": -32700, "message": "not valid JSON"}})
            return
        if not isinstance(message, dict):
            return
        if message.get("method") == "tools/call":
            threading.Thread(target=self._answer, args=(message,), daemon=True).start()
        elif "method" in message and "id" in message:
            self._answer(message)

    def _answer(self, message: Mapping[str, Any]) -> None:
        params = message.get("params") or {}
        try:
            version = params.get("_meta", {}).get(f"{_META}/protocolVersion", _STATELESS)
            if version not in (_STATELESS, *_WITH_HANDSHAKE):
                known = [_STATELESS, *_WITH_HANDSHAKE]
                text = "Unsupported protocol version"
                raise _Refused(-32022, text, supported=known, requested=version)
            who = {"name": "cheeseless", "version": __version__}
            result = self._result(message["method"], params, who)
            answer = {"resultType": "complete", "_meta": {f"{_META}/serverInfo": who}, **result}
        except _Refused as exc:
            self._send({"id": message.get("id"), "error": exc.error})
        except Exception as exc:  # the server has to outlive whatever happens in one request
            traceback.print_exc()
            error = {"code": -32603, "message": f"cheeseless failed: {exc!r}"}
            self._send({"id": message.get("id"), "error": error})
        else:
            self._send({"id": message.get("id"), "result": answer})

    def _send(self, message: Mapping[str, Any]) -> None:
        with self._writing:
            self._out.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            self._out.flush()

    def _result(self, method: str, params: Given, who: Mapping[str, str]) -> dict[str, Any]:
        about = {"capabilities": {"tools": {}}, "instructions": _INSTRUCTIONS}
        cached = {"ttlMs": 3_600_000, "cacheScope": "private"}
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in _WITH_HANDSHAKE else _WITH_HANDSHAKE[0]
            return {"protocolVersion": version, "serverInfo": who, **about}
        if method == "server/discover":
            return {"supportedVersions": [_STATELESS, *_WITH_HANDSHAKE], **about, **cached}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [self._listed(name, tool) for name, tool in TOOLS.items()], **cached}
        if method == "tools/call":
            if params.get("name") not in TOOLS:
                raise _Refused(-32602, f"Unknown tool: {params.get('name')}")
            return self._call(TOOLS[params["name"]], params.get("arguments") or {})
        raise _Refused(-32601, f"Unknown method: {method}")

    def _names_repo(self, tool: Tool) -> bool:
        return self._repo is None and tool.run is not None

    def _takes(self, tool: Tool) -> dict[str, Any]:
        where = {"repo": _text("absolute path of the project's repository")}
        return {**(where if self._names_repo(tool) else {}), **tool.takes}

    def _needs(self, tool: Tool) -> list[str]:
        return [*(["repo"] if self._names_repo(tool) else []), *tool.needs]

    def _listed(self, name: str, tool: Tool) -> dict[str, Any]:
        schema: dict[str, Any] = {"type": "object", "properties": self._takes(tool)}
        schema |= {"required": self._needs(tool), "additionalProperties": False}
        listed = {"name": name, "description": tool.about, "inputSchema": schema}
        return {**listed, "annotations": {"readOnlyHint": True}} if tool.looks else listed

    def _call(self, tool: Tool, given: Given) -> dict[str, Any]:
        if tool.run is None:
            return {"content": _content(Path(__file__).with_name("guide.md").read_text("utf-8"))}
        given = {name: value for name, value in given.items() if value is not None}
        takes = self._takes(tool)
        try:
            if missing := [name for name in self._needs(tool) if name not in given]:
                raise OperatorError(f"missing: {', '.join(missing)}")
            if unknown := [name for name in given if name not in takes]:
                raise OperatorError(f"unknown: {', '.join(unknown)}")
            for name, value in given.items():
                _check(name, value, takes[name]["type"])
            reply = tool.run(Operator(self._repo or Path(given["repo"])), given)
        except OperatorError as exc:
            return {"content": _content(str(exc)), "isError": True}
        return {
            "content": _content(reply.text),
            "structuredContent": _all_in_tool_terms(reply.data),
        }


_KINDS: Mapping[str, tuple[tuple[type, ...], str]] = {
    "boolean": ((bool,), "true or false, without quotes"),
    "integer": ((int,), "a whole number, without quotes"),
    "number": ((int, float), "a number, without quotes"),
    "string": ((str,), "a text"),
}


def _check(name: str, value: object, kind: str) -> None:
    """Models do send ``"false"``, which would count as true: the hidden side would be shown."""
    types, wanted = _KINDS[kind]
    if not isinstance(value, types) or (isinstance(value, bool) and kind != "boolean"):
        raise OperatorError(f"Nothing was done: {name} must be {wanted}.")


def _content(text: str) -> list[dict[str, str]]:
    return [{"type": "text", "text": in_tool_terms(text)}]


def main(repo: Path | None) -> int:
    if repo is None:
        try:
            repo = Operator(Path.cwd()).project.repo
        except OperatorError:
            print("cheeseless: not in a repository, so each call has to name one", file=sys.stderr)
    server = Server(repo, sys.stdout)
    for line in sys.stdin.buffer:
        server.take(line)
    return 0
