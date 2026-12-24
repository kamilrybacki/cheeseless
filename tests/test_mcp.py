"""The MCP server, spoken to as clients of both protocol generations do."""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from cheeseless import cli, mcp, replies
from cheeseless.operator import Operator
from cheeseless.state import WRITER
from tests.e2e.world import CRITERIA, SPEC, World
from tests.test_operator import HOLD, ready_to_lock, settle


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    world = World(tmp_path, monkeypatch)
    settle(world)
    yield world
    if world.project.task():
        Operator(world.repo).stop()


class Client:
    """The least a client does: write a line, and find the answer by its id."""

    def __init__(self, repo: Path | None) -> None:
        self.out = io.StringIO()
        self.server = mcp.Server(repo, self.out)
        self.sent = 0

    def send(self, method: str, params: dict[str, Any] | None = None) -> int:
        self.sent += 1
        message = {"jsonrpc": "2.0", "id": self.sent, "method": method, "params": params or {}}
        self.server.take(json.dumps(message).encode())
        return self.sent

    def answers(self) -> dict[int, dict[str, Any]]:
        return {m["id"]: m for m in map(json.loads, self.out.getvalue().splitlines())}

    def ask(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        number = self.send(method, params)
        while number not in self.answers():
            time.sleep(0.01)
        return self.answers()[number]

    def call(self, name: str, **given: Any) -> dict[str, Any]:
        result: dict[str, Any] = self.ask("tools/call", {"name": name, "arguments": given})[
            "result"
        ]
        return result


def said(result: dict[str, Any]) -> str:
    return str(result["content"][0]["text"])


# -- the protocol ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("asked", "answered"), [("2025-06-18", "2025-06-18"), ("1999-01-01", "2025-11-25")]
)
def test_a_client_that_opens_with_a_handshake(world: World, asked: str, answered: str) -> None:
    client = Client(world.repo)
    result = client.ask("initialize", {"protocolVersion": asked, "capabilities": {}})["result"]
    assert result["protocolVersion"] == answered
    assert result["serverInfo"]["name"] == "cheeseless" and "tools" in result["capabilities"]
    assert "`guide`" in result["instructions"]
    client.server.take(b'{"jsonrpc": "2.0", "method": "notifications/initialized"}')
    assert client.ask("ping")["result"]["resultType"] == "complete"
    assert len(client.answers()) == 2  # a notification gets no answer


def test_a_client_of_the_stateless_protocol(world: World) -> None:
    client = Client(world.repo)
    version = "io.modelcontextprotocol/protocolVersion"
    found = client.ask("server/discover", {"_meta": {version: "2026-07-28"}})["result"]
    assert found["supportedVersions"][0] == "2026-07-28" and "tools" in found["capabilities"]
    assert found["resultType"] == "complete" and found["ttlMs"] >= 0
    refused = client.ask("tools/list", {"_meta": {version: "2031-01-01"}})["error"]
    assert refused["code"] == -32022 and "2026-07-28" in refused["data"]["supported"]


def test_what_is_not_understood_is_an_error_and_not_the_end(world: World) -> None:
    client = Client(world.repo)
    client.server.take(b"{ this is not JSON\n")
    client.server.take(b"[]\n")
    assert json.loads(client.out.getvalue())["error"]["code"] == -32700
    assert client.ask("resources/list")["error"]["code"] == -32601
    assert client.ask("tools/call", {"name": "freeze"})["error"]["code"] == -32602
    odd = client.ask("tools/call", {"name": "status", "arguments": [1]})
    assert odd["error"]["code"] == -32603 and "cheeseless failed" in odd["error"]["message"]
    assert client.ask("ping")["result"]


def test_a_long_wait_does_not_keep_others_waiting(world: World) -> None:
    world.play(WRITER, HOLD)
    client = Client(world.repo)
    client.call("step", wait=0)
    waiting = client.send("tools/call", {"name": "wait", "arguments": {"seconds": 50}})
    assert client.ask("ping")["result"]
    assert client.call("status")["structuredContent"]["state"] == "running"
    assert waiting not in client.answers()
    client.call("stop")


def test_over_real_pipes_the_server_ends_with_its_client(world: World) -> None:
    command = [sys.executable, "-P", "-m", "cheeseless", "mcp"]
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "text": True}
    server = subprocess.Popen(command, cwd=world.repo, **pipes)  # type: ignore[call-overload]
    call = {"name": "status", "arguments": {}}
    server.stdin.write(json.dumps({"id": 1, "method": "tools/call", "params": call}) + "\n")
    server.stdin.flush()
    assert "opens task slug" in said(json.loads(server.stdout.readline())["result"])
    server.stdin.close()
    assert server.wait(10) == 0 and server.stdout.read() == ""


# -- the tools ---------------------------------------------------------------------------------


def test_the_tools_and_what_they_take(world: World) -> None:
    tools = {tool["name"]: tool for tool in Client(world.repo).ask("tools/list")["result"]["tools"]}
    names = "contract status step wait tell approve assign stop log guide"
    assert list(tools) == names.split()
    assert tools["tell"]["inputSchema"]["required"] == ["role", "text"]
    assert all("repo" not in tool["inputSchema"]["properties"] for tool in tools.values())
    size = len(json.dumps(list(tools.values())))
    assert size < 6000  # every request of a client's model carries all of this


def test_a_task_through_tools(world: World) -> None:
    client = Client(world.repo)
    saved = client.call("contract", spec=SPEC, criteria=CRITERIA)
    assert "call `step`" in said(saved)
    ready_to_lock(world)
    ready = client.call("status")
    assert ready["structuredContent"]["needs"]["kind"] == "approval"
    name = ready["structuredContent"]["needs"]["tests"]
    assert f'call `approve(tests="{name}", by="NAME")`' in ready["structuredContent"]["next"]
    assert ready["structuredContent"]["next"] in said(ready)
    assert "approved by Kamil" in said(client.call("approve", tests=name, by="Kamil"))
    assert client.call("log", last=1)["structuredContent"]["happened"][0].endswith("locked")


def test_a_refused_request_is_an_error_that_says_what_to_do(world: World) -> None:
    client = Client(world.repo)
    early = client.call("wait")
    assert (
        early["isError"] and "There is no task yet." in said(early) and "call `step`" in said(early)
    )
    for name, given, reason in (
        ("tell", {"role": WRITER}, "missing: text"),
        ("step", {"speed": 9}, "unknown: speed"),
    ):
        answer = client.call(name, **given)
        assert answer["isError"] and reason in said(answer)


def test_one_server_for_several_projects(world: World, tmp_path: Path) -> None:
    """Started outside of any repository, for example behind a gateway."""
    client = Client(None)
    tools = {tool["name"]: tool for tool in client.ask("tools/list")["result"]["tools"]}
    assert tools["status"]["inputSchema"]["required"] == ["repo"]
    assert tools["guide"]["inputSchema"]["required"] == []
    assert said(client.call("guide")).startswith("# Guide")
    assert "missing: repo" in said(client.call("status"))
    assert "opens task slug" in said(client.call("status", repo=str(world.repo)))
    assert "not in a git repository" in said(client.call("status", repo=str(tmp_path)))


# -- the same texts in other words -------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "tool"),
    [
        ("Run `cheeseless step`.", "Call `step`."),
        ("`cheeseless step --more` allows", "`step(more=true)` allows"),
        ('run `cheeseless tell coder "..."`', 'call `tell(role="coder", text="...")`'),
        ("run `cheeseless log --turn 7 --hidden`", "call `log(turn=7, hidden=true)`"),
        (
            "run `cheeseless approve 01234567 --by NAME`",  # an id, although it looks like a number
            'call `approve(tests="01234567", by="NAME")`',
        ),
        ("`cheeseless assign coder AGENT`", '`assign(role="coder", agent="AGENT")`'),
        ("`cheeseless doctor` checks", "`cheeseless doctor` checks"),
        ("`git diff a b` and `run`", "`git diff a b` and `run`"),
        ('`cheeseless tell a "b`', '`cheeseless tell a "b`'),
        ("`cheeseless step now --fast`", "`cheeseless step now --fast`"),
    ],
)
def test_commands_become_calls(command: str, tool: str) -> None:
    assert mcp.in_tool_terms(command) == tool


def test_every_command_in_the_texts_becomes_a_call_that_the_tool_takes() -> None:
    folder = Path(replies.__file__).parent
    texts = "".join((folder / name).read_text() for name in ("replies.py", "operator.py"))
    texts = re.sub(r'"\n\s*f?"', "", texts) + (folder / "guide.md").read_text()
    calls = re.findall(r"`([a-z]+)\(([^`]*)\)`", mcp.in_tool_terms(texts))
    assert len(calls) > 5
    for name, given in calls:
        names = {part.split("=")[0] for part in given.split(", ")}
        assert names <= set(mcp.TOOLS[name].takes)
    left = {name for name in re.findall(r"`cheeseless ([a-z]+)", mcp.in_tool_terms(texts))}
    assert left == {"doctor"}


def test_the_guide_is_the_same_page(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    cli.main(["guide"])
    assert said(Client(world.repo).call("guide")) == mcp.in_tool_terms(capsys.readouterr().out)
