"""Drivers read what the real CLIs print, and ``locate`` finds what they need inside a box."""

from __future__ import annotations

import json
import os
import random
import shutil
import sys
import venv
from pathlib import Path
from typing import Any

import pytest

from cheeseless.config import AgentConfig, ConfigError
from cheeseless.drivers import Located, Progress, driver, locate
from cheeseless.sandbox import Box, Done, run


def told(name: str, *events: object) -> tuple[list[str], Progress]:
    """What people see of these events, and what the driver made of them."""
    progress, reader = Progress(), driver(name)
    lines = [e if isinstance(e, str) else json.dumps(e) for e in events]
    return [shown for line in lines if (shown := reader.read(line, progress))], progress


def tool(name: str, **given: object) -> dict[str, Any]:
    block = {"type": "tool_use", "id": "toolu_1", "name": name, "input": given}
    return {"type": "assistant", "message": {"content": [block]}, "parent_tool_use_id": None}


def item(moment: str, **fields: object) -> dict[str, Any]:
    return {"type": f"item.{moment}", "item": {"id": "item_1", **fields}}


# -- claude --------------------------------------------------------------------------------

SAID = {"type": "assistant", "message": {"content": [{"type": "text", "text": "All\ndone."}]}}
RESULT = {
    "duration_ms": 98,
    "session_id": "s-1",
    "total_cost_usd": 0.018,  # of the whole session, earlier turns included
    "model_usage_since_last_result": {"big": {"costUSD": 0.005}, "small": {"costUSD": 0.001}},
    "is_error": False,
    "subtype": "success",
    "result": "All done.",
    "type": "result",
}


def test_claude_from_the_first_event_to_the_last() -> None:
    seen, progress = told(
        "claude",
        {"type": "system", "subtype": "init", "session_id": "s-1", "tools": ["Bash"]},
        tool("Bash", command="pytest -q", description="Run the tests"),
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": "1 passed"}]}},
        tool("Edit", file_path="/work/src/app.py", old_string="a", new_string="b"),
        tool("Grep", pattern="def main", path="src"),
        SAID,
        RESULT,
    )
    assert seen == ["$ pytest -q", "edit src/app.py", "grep def main src", "All done."]
    assert progress.cost == pytest.approx(0.006)
    assert progress == Progress("s-1", "All done.", cost=progress.cost, over=True)


def test_claude_reports_an_error_and_exits_with_status_zero_or_not() -> None:
    failed = {**RESULT, "is_error": True, "result": "Credit balance is too low"}
    assert told("claude", failed)[1].error == "Credit balance is too low"
    lost = {"type": "result", "subtype": "error_during_execution", "is_error": True}
    lost["errors"] = ["No conversation found with session ID: s-1"]
    assert told("claude", lost)[1].error == "No conversation found with session ID: s-1"


def test_what_a_subagent_says_is_not_the_answer() -> None:
    aside = {**SAID, "parent_tool_use_id": "toolu_1", "message": {"content": [{"text": "psst"}]}}
    seen, progress = told("claude", SAID, aside)
    assert seen == ["All done.", "psst"] and progress.text == "All\ndone."


def test_people_see_why_nothing_happens() -> None:
    retry = {"type": "system", "subtype": "api_retry", "error_status": 529, "error": "overloaded"}
    assert told("claude", retry)[0] == ["no answer from the API (overloaded), trying again"]


def test_the_subscription_is_used_before_the_key_that_costs_money() -> None:
    both = {"CLAUDE_CODE_OAUTH_TOKEN": "t", "ANTHROPIC_API_KEY": "k"}
    assert "ANTHROPIC_API_KEY" not in driver("claude").env(both)
    assert driver("claude").env({"ANTHROPIC_API_KEY": "k"})["ANTHROPIC_API_KEY"] == "k"


# -- codex ---------------------------------------------------------------------------------

SHELL = {"type": "command_execution", "command": "/bin/bash -lc 'grep \"a b\" *.py'"}


def test_codex_from_the_first_event_to_the_last() -> None:
    seen, progress = told(
        "codex",
        {"type": "thread.started", "thread_id": "t-1"},
        {"type": "turn.started"},
        item("started", type="tool_call", tool="exec"),
        item("started", **SHELL, status="in_progress"),
        item("completed", **SHELL, exit_code=0, aggregated_output="1 passed"),
        item("completed", type="file_change", changes=[{"path": "/work/a.py", "kind": "add"}]),
        item("completed", type="agent_message", text="Working on it."),
        item("completed", type="agent_message", text="All done."),
        {"type": "turn.completed", "usage": {"input_tokens": 3000}},
    )
    assert seen == ['$ grep "a b" *.py', "edit a.py", "Working on it.", "All done."]
    assert progress == Progress("t-1", "All done.", over=True)


def test_codex_loses_the_connection_and_finds_it_again() -> None:
    lost = {"type": "error", "message": "Reconnecting... 1/5 (stream disconnected)"}
    seen, progress = told("codex", lost)
    assert seen == [progress.error] == ["Reconnecting... 1/5 (stream disconnected)"]
    assert told("codex", lost, {"type": "turn.completed"})[1] == Progress(over=True)


def test_codex_fails() -> None:
    seen, progress = told("codex", {"type": "turn.failed", "error": {"message": "No quota."}})
    assert (seen, progress.error, progress.over) == ([], "No quota.", True)
    message = "workspace routing discovery unauthorized (401)"  # what an expired login leads to
    expired = {"type": "turn.failed", "error": {"message": message}}
    assert "running `codex` once" in told("codex", expired)[1].error


# -- any of them ---------------------------------------------------------------------------


def test_a_plain_command_answers_with_all_it_prints() -> None:
    seen, progress = told("command", "one", "", '{"type": "result"}')
    assert seen == ["one", '{"type": "result"}']
    assert progress == Progress(text='one\n\n{"type": "result"}\n')


@pytest.mark.parametrize("name", ["claude", "codex"])
def test_a_driver_survives_whatever_is_printed(name: str) -> None:
    assert told(name, "warning: disk is full")[0] == ["warning: disk is full"]
    whole = json.dumps(RESULT)
    assert told(name, whole[: len(whole) // 2], "{" * 100_000, "[" * 100_000)[0] in (
        [],
        ["[" * 199 + "…"],
    )
    odd: list[Any] = [
        None,
        1,
        1.5,
        True,
        "text",
        [],
        {},
        [None],
        [{}],
        {"text": 1},
        "9" * 5000,
        float("inf"),
    ]
    names = ["type", "subtype", "item", "error", "message", "content", "result", "errors", "text"]
    names += ["is_error", "session_id", "thread_id", "changes", "path", "command", "name", "input"]
    names += ["model_usage_since_last_result", "costUSD", "status", "tool", "error_status"]
    kinds = ["result", "assistant", "system", "error", "turn.failed", "turn.completed"]
    kinds += ["thread.started", "item.started", "item.completed", "api_retry", "file_change"]
    kinds += ["command_execution", "agent_message"]
    dice = random.Random(1)

    def anything(depth: int) -> object:
        if depth == 0 or dice.random() < 0.3:
            return dice.choice([*odd, *kinds, "unbalanced ' quote"])
        if dice.random() < 0.3:
            return [anything(depth - 1) for _ in range(dice.randrange(3))]
        given = {n: anything(depth - 1) for n in dice.sample(names, 6)}
        return given | {"type": dice.choice(kinds)}

    for _ in range(3000):
        progress = Progress()
        assert isinstance(driver(name).read(json.dumps(anything(4)), progress), str)
        assert {type(progress.session), type(progress.text), type(progress.error)} == {str}
        assert isinstance(progress.cost, float)


def test_an_agent_cannot_send_control_codes_to_the_terminal() -> None:
    hostile = {
        "type": "assistant",
        "message": {"content": [{"text": "\x1b]0;owned\x07 hi\r\x9b2J"}]},
    }
    assert told("claude", hostile)[0] == ["]0;owned hi 2J"]
    assert len(told("command", "x" * 5_000_000)[0][0]) == 200


def test_the_command_line_continues_a_session() -> None:
    agent = AgentConfig("a", "claude", ("claude",), model="opus", args=("--effort", "high"))
    argv = driver("claude").argv(agent, "s-1")
    assert argv[:2] == ["claude", "-p"] and argv[-2:] == ["--effort", "high"]
    assert argv[argv.index("--resume") + 1] == "s-1" and argv[argv.index("--model") + 1] == "opus"
    assert "--resume" not in driver("claude").argv(agent, "")
    argv = driver("codex").argv(agent, "t-1")
    assert argv[-4:] == ["--effort", "high", "resume", "t-1"]
    assert driver("command").argv(agent, "s-1") == ["claude", "--effort", "high"]


def test_an_unknown_driver() -> None:
    with pytest.raises(ConfigError, match="'gpt': use one of claude, codex, command"):
        driver("gpt")


# -- locate --------------------------------------------------------------------------------


def start(found: Located, *args: str) -> Done:
    return run(Box(found.mounts, {}, found.path, "/"), [found.argv0, *args], timeout=30)


def script(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


@pytest.fixture
def bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty directory that comes first on PATH, in a home of its own."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    folder = tmp_path / "home" / ".local" / "bin"
    folder.mkdir(parents=True)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    return folder


def test_a_native_binary_shows_its_own_directory_and_nothing_else(bin: Path) -> None:
    real = bin.parent / "share" / "agent" / "1.0" / "agent"
    real.parent.mkdir(parents=True)
    shutil.copy(shutil.which("sh") or "", real)  # echo may be one of many names of one program
    (bin / "agent").symlink_to(real)
    found = locate("agent")
    assert found.argv0 == str(real)
    assert [mount.target for mount in found.mounts] == [str(real.parent)]
    assert start(found, "-c", "echo hello").out == b"hello\n"


def test_an_npm_package_comes_with_its_modules_and_its_node(bin: Path, tmp_path: Path) -> None:
    modules = tmp_path / "home" / ".npm" / "lib" / "node_modules"
    main = script(modules / "@acme" / "cli" / "bin" / "cli.js", "#!/usr/bin/env -S node --quiet\n")
    script(modules / "@acme" / "cli-linux" / "vendor.txt", "the platform package")
    look = 'cat "$(dirname "$2")/../../cli-linux/vendor.txt"'
    node = script(tmp_path / "node22" / "bin" / "node", f'#!/bin/sh\n{look}; shift 2; echo " $@"\n')
    (bin / "acme").symlink_to(main)
    (bin / "node").symlink_to(node)
    found = locate("acme")
    assert found.argv0 == str(main) and found.path == (str(bin),)
    done = start(found, "--version")
    assert done.out == b"the platform package --version\n", done


def test_a_python_tool_comes_with_its_virtualenv(bin: Path, tmp_path: Path) -> None:
    place = tmp_path / "home" / ".local" / "share" / "tools" / "aider"
    venv.create(place, symlinks=True)
    text = f"#!{place}/bin/python\nimport sys\nprint(sys.prefix, sys.argv[1])\n"
    (bin / "aider").symlink_to(script(place / "bin" / "aider", text))
    done = start(locate("aider"), "--version")
    assert done.out.decode() == f"{place} --version\n", done


def test_a_python_behind_links_keeps_every_path_that_is_named(bin: Path, tmp_path: Path) -> None:
    """uv links a virtualenv to ``cpython-3.13``, itself a link to ``cpython-3.13.1``."""
    python = tmp_path / "python" / "cpython-3.13.1"
    script(python / "lib" / "python3.13" / "os.py", "")
    script(python / "bin" / "python3.13", "")
    (python.parent / "cpython-3.13").symlink_to(python.name)
    place = tmp_path / "home" / "tool"
    script(place / "pyvenv.cfg", "")
    tool = script(place / "bin" / "tool", f"#!{place}/bin/python\n")
    (place / "bin" / "python").symlink_to(python.parent / "cpython-3.13" / "bin" / "python3.13")
    mounts = {mount.target: mount.source for mount in locate(str(tool)).mounts}
    linked = python.parent / "cpython-3.13"
    parts = {str(linked / part): python / part for part in ("bin", "lib")}
    assert mounts == {str(place): place, **parts}


def test_a_home_directory_is_never_mounted(bin: Path) -> None:
    home = bin.parent.parent
    agent = script(home / "agent.sh", "#!/bin/sh\necho it works\n")
    with pytest.raises(ConfigError, match=f"would need all of {home} .* `mounts`"):
        locate(str(agent))
    with pytest.raises(ConfigError, match="would need all of"):
        locate("~/agent.sh")
    assert locate("~/agent.sh", ["~/agent.sh"]) == Located(str(agent))


def test_what_is_not_installed(bin: Path) -> None:
    with pytest.raises(ConfigError, match="no-such-agent is not on PATH: install it"):
        locate("no-such-agent")
    lonely = script(bin / "lonely", "#!/usr/bin/env no-such-interpreter\n")
    with pytest.raises(ConfigError, match=f"no-such-interpreter is not on PATH: {lonely} runs"):
        locate("lonely")


@pytest.mark.parametrize("name", ["claude", "codex", "python3", Path(sys.executable).name])
def test_an_installed_cli_runs_in_a_box(name: str) -> None:
    if shutil.which(name) is None:
        pytest.skip(f"{name} is not installed")
    done = start(locate(name), "--version")
    assert done.code == 0 and any(c.isdigit() for c in done.out.decode()), done
