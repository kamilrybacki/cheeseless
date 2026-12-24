"""Engines, with real processes and a real tmux.

The Herdr tests run twice: against ``FAKE_HERDR``, which answers the way Herdr 0.9.5 did when
its answers were recorded, and against the real program where there is one (``HERDR_TEST_BIN``
or ``herdr`` on PATH). Everything happens in sessions of our own, never in the developer's.
"""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from cheeseless import config
from cheeseless.config import EngineConfig
from cheeseless.engines import Engine, EngineError, Job, load

# Says where it runs and with which argument, then waits to be told to end.
TURN = """
pwd > "$1/where"; printf %s "$2" > "$1/started"
for _ in $(seq 1000); do [ -e "$1/stop" ] && break; sleep 0.02; done
echo over
"""
AWKWARD = """it's "$HOME" #(date) {title} \\ ;"""


def until(true: Callable[[], object], seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < deadline, "waited too long"
        time.sleep(0.02)


class Turn:
    """A job that a test can watch and end."""

    def __init__(self, directory: Path, role: str = "coder", task: str = "demo") -> None:
        directory.mkdir(parents=True)
        self.directory = directory
        argv = ("/bin/sh", "-c", TURN, "sh", str(directory), AWKWARD)
        self.job = Job(argv, f"{task}: {role}, turn 1", task, role, directory)

    @property
    def argument(self) -> str:
        until((self.directory / "started").exists)
        return (self.directory / "started").read_text()

    def end(self) -> None:
        (self.directory / "stop").touch()


@pytest.fixture
def turns(tmp_path: Path) -> Iterator[Callable[..., Turn]]:
    made: list[Turn] = []

    def turn(role: str = "coder", task: str = "demo") -> Turn:
        made.append(Turn(tmp_path / f"{len(made):04d}-{role}", role, task))
        return made[-1]

    yield turn
    for one in made:
        one.end()


# -- a private tmux, and Herdr twice -----------------------------------------------------------

FAKE_HERDR = """\
import json, os, subprocess, sys, time
from pathlib import Path

store = Path(os.environ["FAKE_HERDR"])
words, options, rest = [], {}, iter(sys.argv[1:])
for word in rest:
    if word.startswith("--"):
        options[word[2:]] = "" if word == "--no-focus" else next(rest)
    else:
        words.append(word)


def fail(code, message):
    print(json.dumps({"id": "cli", "error": {"code": code, "message": message}}), file=sys.stderr)
    sys.exit(1)


def busy(own):
    if time.time() < own.get("since", 0):
        return False  # a shell needs a moment to start what was typed
    try:
        return Path(f"/proc/{own['job']}/stat").read_text().rsplit(") ", 1)[1][0] != "Z"
    except (KeyError, OSError):
        return False


def new(workspace, tab):
    data["count"] += 1
    name = f"{workspace}:p{data['count']}"
    info = {"pane_id": name, "tab_id": tab, "workspace_id": workspace, "cwd": options["cwd"]}
    panes[name] = {"info": info, "typed": "", "seq": 0}
    return info


def shown(own):
    agent = {"agent": own["agent"], "agent_status": "working"} if "agent" in own else {}
    return {"agent_status": "unknown", **own["info"], **(agent if busy(own) else {})}


if not store.exists():
    fail("server_not_running", "no herdr server is running at x.sock; run `herdr` to start it")
data = json.loads(store.read_text())
panes, (group, verb, *words) = data["panes"], words
answer = None
if group == "pane" and words:
    if words[0] not in panes:
        fail("pane_not_found", f"pane {words[0]} not found")
    own = panes[words[0]]
if group == "workspace":
    data["count"] += 1
    answer = {"root_pane": new(f"w{data['count']}", f"w{data['count']}:t1")}
elif group == "tab" and verb == "create":
    data["count"] += 1
    answer = {"root_pane": new(options["workspace"], f"{options['workspace']}:t{data['count']}")}
    data["tabs"][answer["root_pane"]["tab_id"]] = {"label": options["label"]}
elif group == "tab":
    answer = {"tab": data["tabs"][words[0]]}
elif group == "notification":
    answer = {"shown": False, "reason": "disabled"}
elif verb == "split":
    answer = {"pane": new(own["info"]["workspace_id"], own["info"]["tab_id"])}
elif verb in ("get", "rename"):
    own["info"].update({"label": words[1]} if verb == "rename" else {})
    answer = {"pane": shown(own)}
elif verb == "close":
    if busy(own):
        os.killpg(own["job"], 1)
    del panes[words[0]]
elif verb == "send-text":
    own["typed"] += words[1]
elif verb == "send-keys":
    own["typed"] = "" if words[1] == "ctrl+c" else own["typed"] + "\\n"
elif verb == "run":
    line, own["typed"] = own["typed"] + words[1], ""
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "start_new_session": True}
    job = ["/bin/sh", "-c", line]
    own["job"] = subprocess.Popen(job, cwd=own["info"]["cwd"], stderr=quiet["stdin"], **quiet).pid
    own["since"] = time.time() + 0.1
elif verb == "process-info":
    own = panes[options["pane"]] if options["pane"] in panes else fail("pane_not_found", "gone")
    group = own["job"] if busy(own) else 1
    answer = {"process_info": {"shell_pid": 1, "foreground_process_group_id": group}}
elif int(options["seq"]) > own["seq"]:
    own["seq"] = int(options["seq"])
    if verb == "report-agent" and busy(own):
        own["agent"] = options["agent"]
    elif verb == "release-agent":
        own.pop("agent", None)
    elif verb == "report-metadata":
        own["info"]["title"] = options["title"]
store.write_text(json.dumps(data))
if answer is not None:
    print(json.dumps({"id": "cli", "result": answer}))
"""


@pytest.fixture(scope="module")
def short() -> Iterator[Path]:
    """A directory with a short name: socket paths are limited to about a hundred characters."""
    with tempfile.TemporaryDirectory(prefix="ce-", dir="/tmp") as tmp:
        yield Path(tmp)


@pytest.fixture(scope="module")
def real_herdr(short: Path) -> Iterator[dict[str, str]]:
    """The environment in which ``herdr`` talks to a server that only these tests use."""
    binary = os.environ.get("HERDR_TEST_BIN") or shutil.which("herdr")
    if not binary:
        pytest.skip("no herdr binary (HERDR_TEST_BIN or PATH)")
    for name in ("bin", "config/herdr", "state", "home"):
        (short / name).mkdir(parents=True, exist_ok=True)
    (short / "bin" / "herdr").symlink_to(Path(binary).resolve())
    settings = "onboarding = false\n[update]\nversion_check = false\nmanifest_check = false\n"
    (short / "config" / "herdr" / "config.toml").write_text(settings)
    env = {
        "PATH": f"{short / 'bin'}:/usr/bin:/bin",
        "XDG_CONFIG_HOME": str(short / "config"),
        "XDG_STATE_HOME": str(short / "state"),
        "HERDR_SESSION": "cheeseless-tests",
    }
    private = {**env, "HOME": str(short / "home"), "SHELL": "/bin/bash", "TERM": "xterm"}
    quiet = subprocess.DEVNULL
    server = subprocess.Popen(
        ["herdr", "server"], env=private, stdin=quiet, stdout=quiet, stderr=quiet
    )
    try:
        ready = ["herdr", "pane", "list"]
        until(lambda: subprocess.run(ready, env=private, capture_output=True).returncode == 0)
        yield env
    finally:
        server.terminate()
        server.wait(20)


def set_up(request: pytest.FixtureRequest, kind: str) -> Engine:
    """The engine, in surroundings where it can only find what belongs to the test."""
    env: Mapping[str, str] = {}
    if kind == "real herdr":
        env = request.getfixturevalue("real_herdr")
    patch, tmp = request.getfixturevalue("monkeypatch"), request.getfixturevalue("tmp_path")
    for name in [n for n in os.environ if n.startswith(("HERDR_", "TMUX"))]:
        patch.delenv(name)
    if kind == "tmux":
        env = {"TMUX_TMPDIR": str(request.getfixturevalue("short"))}
        everything = {**os.environ, **env}
        kill = ["tmux", "kill-server"]
        request.addfinalizer(lambda: subprocess.run(kill, env=everything, capture_output=True))
    elif kind == "fake herdr":
        script = tmp / "bin" / "herdr"
        script.parent.mkdir()
        script.write_text(f"#!{sys.executable} -IS\n{FAKE_HERDR}")
        script.chmod(0o755)
        (tmp / "herdr.json").write_text('{"count": 0, "panes": {}, "tabs": {}}')
        path = f"{script.parent}:{os.environ['PATH']}"
        env = {"PATH": path, "FAKE_HERDR": str(tmp / "herdr.json")}
    for name, value in env.items():
        patch.setenv(name, value)
    options = {"command": ["setsid", "--fork", "{command...}"]} if kind == "command" else {}
    return load(EngineConfig(kind.split()[-1], options))


@pytest.fixture(params=["process", "command", "tmux", "fake herdr", "real herdr"])
def engine(request: pytest.FixtureRequest) -> Engine:
    return set_up(request, request.param)


@pytest.fixture(params=["fake herdr", "real herdr"])
def herdr(request: pytest.FixtureRequest) -> Engine:
    return set_up(request, request.param)


@pytest.fixture
def tmux(request: pytest.FixtureRequest) -> Engine:
    return set_up(request, "tmux")


def ask_herdr(*args: str) -> dict[str, Any]:
    done = subprocess.run(["herdr", *args], capture_output=True, text=True, check=True)
    return dict(json.loads(done.stdout)["result"]) if done.stdout else {}


def pane(place: str) -> dict[str, Any]:
    return dict(ask_herdr("pane", "get", place.removeprefix("herdr "))["pane"])


def ask_tmux(*args: str) -> str:
    done = subprocess.run(["tmux", *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


class Screen:
    """An engine with panes, and what a person can do to them."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def close(self, place: str) -> None:
        tool, name = place.split()
        verb = ("kill-pane", "-t") if tool == "tmux" else ("pane", "close")
        subprocess.run([tool, *verb, name], check=True, capture_output=True)

    def take_over(self, place: str) -> None:
        """Make the pane somebody else's: only the mark tells ours from theirs."""
        tool, name = place.split()
        if tool == "tmux":
            ask_tmux("set-option", "-p", "-t", name, "@cheeseless", "theirs")
        else:
            ask_herdr("pane", "rename", name, "theirs")


@pytest.fixture(params=["tmux", "fake herdr", "real herdr"])
def screen(request: pytest.FixtureRequest) -> Screen:
    return Screen(set_up(request, request.param))


# -- what every engine does --------------------------------------------------------------------


def test_the_command_runs_unchanged_and_launch_does_not_wait_for_it(
    engine: Engine, turns: Callable[..., Turn]
) -> None:
    turn = turns()
    begun = time.monotonic()
    place = engine.launch(turn.job, {})
    assert time.monotonic() - begun < 3
    assert turn.argument == AWKWARD
    assert place and "\n" not in place


def test_courtesies_never_raise(engine: Engine, turns: Callable[..., Turn]) -> None:
    turn = turns()
    engine.finished(turn.job, "herdr w99:p99", True)
    engine.finished(turn.job, "", False)
    engine.attention("demo", "a question\nwith a \0 and 100% #(touch oops)" + " and more" * 9999)


def test_courtesies_never_raise_without_the_tool(
    engine: Engine, turns: Callable[..., Turn], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/nowhere")
    engine.finished(turns().job, "herdr w1:p1", True)
    engine.attention("demo", "a question")


# -- the default -------------------------------------------------------------------------------


def test_a_background_turn_outlives_the_whole_process_tree_that_started_it(
    turns: Callable[..., Turn], tmp_path: Path
) -> None:
    turn = turns()
    script = f"""
import sys, time
from pathlib import Path
from cheeseless.config import EngineConfig
from cheeseless.engines import Job, load
job = Job({turn.job.command!r}, "t", "demo", "coder", Path({str(turn.directory)!r}))
print(load(EngineConfig()).launch(job, {{}}), flush=True)
time.sleep(60)
"""
    caller = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    try:
        assert caller.stdout
        name, pid = caller.stdout.readline().split()
        assert name == "process" and turn.argument
        parent = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()[1]
        assert int(parent) != caller.pid
        assert os.getsid(int(pid)) == int(pid)
    finally:
        caller.kill()
        caller.communicate()
    turn.end()
    log = turn.directory / "console.log"
    until(lambda: "over" in log.read_text())


def test_a_background_turn_that_cannot_start_says_so(tmp_path: Path) -> None:
    job = Job((str(tmp_path / "missing"),), "t", "demo", "coder", tmp_path)
    with pytest.raises(EngineError, match=r"console\.log"):
        load(EngineConfig()).launch(job, {})


# -- engines with panes ------------------------------------------------------------------------


def test_a_role_keeps_its_pane_and_another_role_gets_its_own(
    screen: Screen, turns: Callable[..., Turn]
) -> None:
    writer, coder, again = turns("test-writer"), turns("coder"), turns("test-writer")
    places = {"test-writer": screen.engine.launch(writer.job, {})}
    places["coder"] = screen.engine.launch(coder.job, places)
    assert writer.argument and coder.argument
    assert places["coder"] != places["test-writer"]
    writer.end()
    assert screen.engine.launch(again.job, places) == places["test-writer"]
    assert again.argument == AWKWARD


def test_a_closed_pane_is_replaced(screen: Screen, turns: Callable[..., Turn]) -> None:
    first, second = turns(), turns()
    places = {"test-writer": screen.engine.launch(turns("test-writer").job, {})}
    places["coder"] = screen.engine.launch(first.job, places)
    assert first.argument
    screen.close(places["coder"])
    assert screen.engine.launch(second.job, places) not in places.values()
    assert second.argument


def test_a_pane_that_is_not_ours_is_left_alone(screen: Screen, turns: Callable[..., Turn]) -> None:
    first, second = turns(), turns()
    place = screen.engine.launch(first.job, {})
    first.end()
    screen.take_over(place)
    assert screen.engine.launch(second.job, {"coder": place}) != place
    assert second.argument


def test_a_place_of_another_engine_means_a_new_pane(
    screen: Screen, turns: Callable[..., Turn]
) -> None:
    turn = turns()
    places = {"coder": "process 4242", "test-writer": "by hand: python -m x"}
    assert screen.engine.launch(turn.job, places)
    assert turn.argument


# -- Herdr -------------------------------------------------------------------------------------


def test_herdr_shows_who_works_on_what(
    herdr: Engine, turns: Callable[..., Turn], short: Path
) -> None:
    turn = turns()
    slow = short / "home" / ".bashrc"
    slow.parent.mkdir(exist_ok=True)
    slow.write_text("sleep 0.7")
    place = herdr.launch(turn.job, {})
    slow.unlink()
    shown = pane(place)
    assert (shown["agent"], shown["agent_status"]) == ("coder", "working")
    assert shown["title"] == "demo: coder, turn 1"
    turn.end()
    herdr.finished(turn.job, place, False)
    shown = pane(place)
    assert "agent" not in shown
    assert shown["title"] == "demo: coder, turn 1 (failed)"


def test_herdr_keeps_the_roles_of_a_task_side_by_side(
    herdr: Engine, turns: Callable[..., Turn]
) -> None:
    writer = herdr.launch(turns("test-writer").job, {})
    coder = herdr.launch(turns("coder").job, {"test-writer": writer})
    other = herdr.launch(turns("coder", "other").job, {})
    assert pane(coder)["tab_id"] == pane(writer)["tab_id"] != pane(other)["tab_id"]
    assert pane(other)["workspace_id"] != pane(coder)["workspace_id"]


def test_started_in_a_herdr_pane_a_task_gets_a_tab_next_to_it(
    herdr: Engine, turns: Callable[..., Turn], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mine = ask_herdr("workspace", "create", "--label", "mine", "--cwd", str(tmp_path))["root_pane"]
    monkeypatch.setenv("HERDR_PANE_ID", mine["pane_id"])
    turn = turns()
    made = pane(herdr.launch(turn.job, {}))
    assert turn.argument
    assert made["workspace_id"] == mine["workspace_id"] and made["tab_id"] != mine["tab_id"]
    assert ask_herdr("tab", "get", made["tab_id"])["tab"]["label"] == "cheeseless demo"
    assert made["cwd"] == os.getcwd()
    assert not made.get("focused")


def test_herdr_does_not_type_into_a_pane_that_is_busy(
    herdr: Engine, turns: Callable[..., Turn], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("cheeseless.engines.herdr._SETTLE_SECONDS", 0.5)
    first, second = turns(), turns()
    place = herdr.launch(first.job, {})
    assert first.argument
    assert herdr.launch(second.job, {"coder": place}) != place
    assert second.argument


@pytest.mark.parametrize("key", ["", "enter"])
def test_what_somebody_typed_into_a_free_pane_does_not_spoil_the_command(
    herdr: Engine, turns: Callable[..., Turn], key: str
) -> None:
    first, second = turns(), turns()
    place = herdr.launch(first.job, {})
    assert first.argument
    first.end()
    until(lambda: "agent" not in pane(place))
    ask_herdr("pane", "send-text", place.split()[1], "don't forget the tests")
    if key:
        ask_herdr("pane", "send-keys", place.split()[1], key)
    assert herdr.launch(second.job, {"coder": place}) == place
    assert second.argument == AWKWARD


def test_without_a_herdr_server_the_error_says_what_to_do(
    herdr: Engine, turns: Callable[..., Turn], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("FAKE_HERDR", str(tmp_path / "missing"))
    monkeypatch.setenv("HERDR_SESSION", "not-running")
    with pytest.raises(EngineError, match=r"no herdr server is running at .*; run `herdr"):
        herdr.launch(turns().job, {})


# -- tmux --------------------------------------------------------------------------------------


def test_a_tmux_pane_stays_readable_when_its_turn_is_over(
    tmux: Engine, turns: Callable[..., Turn]
) -> None:
    turn = turns()
    name = tmux.launch(turn.job, {}).split()[1]
    assert turn.argument
    turn.end()
    until(lambda: ask_tmux("display-message", "-p", "-t", name, "#{pane_dead}") == "1")
    assert "over" in ask_tmux("capture-pane", "-p", "-S", "-", "-t", name)
    where = ask_tmux("display-message", "-p", "-t", name, "#{session_name}:#{window_name}")
    assert where == "cheeseless:demo coder"


def test_inside_tmux_the_window_opens_in_the_operators_session(
    tmux: Engine, turns: Callable[..., Turn], monkeypatch: pytest.MonkeyPatch
) -> None:
    ask_tmux("new-session", "-d", "-s", "mine", "-n", "shell", "cat")
    socket = ask_tmux("display-message", "-p", "#{socket_path},#{pid},0")
    monkeypatch.setenv("TMUX", socket)
    monkeypatch.setenv("TMUX_PANE", ask_tmux("list-panes", "-t", "mine", "-F", "#{pane_id}"))
    turn = turns()
    tmux.launch(turn.job, {})
    assert turn.argument
    windows = ask_tmux(
        "list-windows", "-a", "-F", "#{session_name} #{window_name} #{window_active}"
    )
    assert windows.splitlines() == ["mine shell 1", "mine demo coder 0"]


def test_tmux_does_not_run_what_a_directory_is_called(
    tmux: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    turn = Turn(tmp_path / "repo #(touch oops)" / "turn")
    tmux.launch(turn.job, {})
    assert turn.argument
    assert (turn.directory / "where").read_text().strip() == str(turn.directory)
    turn.end()
    time.sleep(0.3)
    assert not (tmp_path / "oops").exists()


# -- any launcher ------------------------------------------------------------------------------


def by_command(*argv: str, **more: list[str]) -> Engine:
    return load(EngineConfig("command", {"command": list(argv), **more}))


def test_a_template_names_what_it_wants(turns: Callable[..., Turn]) -> None:
    job = turns().job
    script = 'for part in "$@"; do echo "[$part]"; done >"$0"'
    out = job.directory / "out"
    names = ["{task}/{role}", "--title={title}", "{directory}", "{other} {}", "{command}"]
    assert by_command("sh", "-c", script, str(out), *names, "{command...}").launch(job, {}) == "sh"
    seen = re.findall(r"^\[(.*?)\]$", out.read_text(), re.M | re.S)
    assert seen[:4] == ["demo/coder", f"--title={job.title}", str(job.directory), "{other} {}"]
    assert shlex.split(seen[4]) == list(job.command) == seen[5:]


def test_a_launcher_that_stays_open_is_fine(
    turns: Callable[..., Turn], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("cheeseless.engines.command._SETTLE_SECONDS", 0.3)
    turn = turns()
    assert by_command("env", "{command...}").launch(turn.job, {}) == "env"
    assert turn.argument


def test_a_launcher_that_fails_is_quoted(turns: Callable[..., Turn]) -> None:
    job = turns().job
    with pytest.raises(EngineError, match="sh failed with status 3: no display"):
        by_command("sh", "-c", "echo no display >&2; exit 3", "{command...}").launch(job, {})
    with pytest.raises(EngineError, match="status 1: \ufffd"):
        by_command("sh", "-c", "printf '\\377'; exit 1", "{command...}").launch(job, {})
    with pytest.raises(EngineError, match="cannot start no-such-terminal"):
        by_command("no-such-terminal", "{command...}").launch(job, {})


def test_a_command_can_call_the_operator(tmp_path: Path) -> None:
    out = tmp_path / "out"
    call = ["sh", "-c", 'echo "$1" > "$0"', str(out), "{task}: {text}"]
    by_command("true", "{command...}", attention=call).attention("demo", "is `date` {task} ok?")
    assert out.read_text() == "demo: is `date` {task} ok?\n"


@pytest.mark.parametrize(
    ("options", "complaint"),
    [
        ({}, "needs a command"),
        ({"command": ["xterm"]}, "needs a command"),
        ({"command": ["xterm", "-e", "exec {command...}"]}, "needs a command"),
        ({"command": "xterm -e {command}"}, "must be a list of strings"),
        ({"command": ["xterm", "{command...}"], "atention": []}, "does not know atention"),
        (
            {"command": ["x", "{command...}"], "attention": ["bash", "-lc", "say '{text}'"]},
            "cannot be part of a script",
        ),
    ],
)
def test_a_template_that_cannot_work_is_refused(options: dict[str, Any], complaint: str) -> None:
    with pytest.raises(EngineError, match=complaint):
        load(EngineConfig("command", options))


# -- somebody else starts it -------------------------------------------------------------------


def test_manual_only_tells_what_to_run(turns: Callable[..., Turn]) -> None:
    turn, manual = turns(), load(EngineConfig("manual"))
    place = manual.launch(turn.job, {})
    assert shlex.split(place.partition(": ")[2]) == list(turn.job.command)
    assert manual.patience == math.inf
    time.sleep(0.2)
    assert not (turn.directory / "started").exists()


# -- choosing one ------------------------------------------------------------------------------


def test_an_unknown_engine_is_refused_with_the_known_ones() -> None:
    with pytest.raises(EngineError, match="'screen': use one of process, herdr, tmux, manual"):
        load(EngineConfig("screen"))


def test_an_option_that_does_not_exist_is_refused() -> None:
    with pytest.raises(EngineError, match="'tmux' has no options, so remove socket"):
        load(EngineConfig("tmux", {"socket": "x"}))


GUIDE = (Path(__file__).parents[1] / "docs" / "engines.md").read_text()


def blocks(language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```$", GUIDE, re.M | re.S)


@pytest.fixture
def kitty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The guide's own engine, installed as a package, and a kitty that notes how it was called."""
    (code,) = blocks("python")
    (registration,) = [b for b in blocks("toml") if "entry-points" in b]
    module, kind = tomllib.loads(registration)["project"]["entry-points"]["cheeseless.engines"][
        "kitty"
    ].split(":")
    site, tools = tmp_path / "site", tmp_path / "tools"
    info = site / "cheeseless_kitty-1.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: cheeseless-kitty\nVersion: 1\n")
    (info / "entry_points.txt").write_text(f"[cheeseless.engines]\nkitty = {module}:{kind}\n")
    (site / f"{module}.py").write_text(code)
    monkeypatch.syspath_prepend(site)
    tools.mkdir()
    kitten = tools / "kitten"
    kitten.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {tmp_path}/called\necho 7\n')
    kitten.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    return tmp_path / "called"


def test_the_engine_in_the_guide_works(turns: Callable[..., Turn], kitty: Path) -> None:
    job = turns().job
    engine = load(EngineConfig("kitty", {"type": "os-window"}))
    assert engine.launch(job, {}) == "kitty 7"
    assert engine.patience == 60
    engine.finished(job, "kitty 7", True)
    called = kitty.read_text()
    assert called.startswith(f"@\nlaunch\n--type=os-window\n--title\n{job.title}\n")
    assert called.endswith("\n".join(job.command) + "\n")


@pytest.mark.usefixtures("kitty")
def test_every_config_in_the_guide_is_accepted(tmp_path: Path) -> None:
    names = []
    for block in blocks("toml"):
        if re.search(r"^(engine =|\[engine\])", block, re.M):
            file = tmp_path / "config.toml"
            file.write_text(block)
            engine = config.load(tmp_path, user=file).engine
            load(engine)
            names.append(engine.name)
    assert names == ["process", "herdr", "tmux", "command", "manual", "kitty"]
    alternatives = re.findall(r"^command = \[.*?\]$", GUIDE, re.M | re.S)
    assert len(alternatives) == 4
    for line in alternatives:
        load(EngineConfig("command", tomllib.loads(line)))
