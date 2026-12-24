"""One agent turn, started the way an engine starts it: a command line and nothing else.

The second half runs the real Claude Code and Codex, in their boxes and through the proxy,
against a scripted model on this machine. It is skipped for a CLI that is not installed.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from cheeseless import turn
from cheeseless.config import BUILTIN, AgentConfig, ConfigError, SandboxConfig
from cheeseless.sandbox import Mount
from cheeseless.turn import TurnResult
from tests.fake_model import ACCOUNT, HOST, Fail, FakeModel, Run, Say, Write

ME = Path(sys.executable)


def shell(text: str, **more: Any) -> AgentConfig:
    """An agent that is a shell script."""
    return AgentConfig("scripted", "command", ("sh", "-c", text), **more)


def claude_like(*events: Mapping[str, object], then: str = "") -> AgentConfig:
    """A shell script that prints what Claude Code would print."""
    lines = "\n".join(json.dumps(event) for event in events)
    text = f"cat <<'END'\n{lines}\nEND\n{then}"
    return AgentConfig("fake", "claude", ("sh", "-c", text, "sh"))


INIT = {"type": "system", "subtype": "init", "session_id": "s-1"}
SAID = {"type": "assistant", "message": {"content": [{"type": "text", "text": "Half way."}]}}
RESULT = {"type": "result", "session_id": "s-1", "is_error": False, "result": "All done."}


@dataclass
class Stage:
    """The directories of one role, and turns in them."""

    root: Path
    turns: list[Path] = field(default_factory=list)
    started: list[subprocess.Popen[str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        for name in ("work", "outbox"):
            (self.root / name).mkdir(parents=True)

    @property
    def work(self) -> Path:
        return self.root / "work"

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def last(self) -> Path:
        return self.turns[-1]

    def prepare(self, agent: AgentConfig, prompt: str = "Go.", **more: Any) -> tuple[str, ...]:
        self.turns.append(self.root / "turns" / f"{len(self.turns) + 1:04d}")
        given: dict[str, Any] = {
            "role": "coder",
            "title": "demo: coder, turn 1",
            "session": "",
            "mounts": (
                Mount(self.work, "/work", "rw"),
                Mount(self.root / "outbox", "/outbox", "rw"),
            ),
            "settings": SandboxConfig(),
            "home": self.home,
            "timeout": 60,
        }
        return turn.prepare(self.last, agent=agent, prompt=prompt, **{**given, **more})

    def start(self, command: tuple[str, ...], **more: Any) -> subprocess.Popen[str]:
        """What an engine does: no environment, no terminal, some other directory."""
        given: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE}
        # Except for one variable, if it is set: it says that another cheeseless than the installed
        # one is tried here, as in a second worktree or by the tests in sabotage/.
        env = {n: os.environ[n] for n in ("PYTHONPATH",) if n in os.environ}
        given |= {"stderr": subprocess.STDOUT, "env": env, "cwd": "/", "text": True, **more}
        self.started.append(subprocess.Popen(command, start_new_session=True, **given))
        return self.started[-1]

    def run(self, agent: AgentConfig, prompt: str = "Go.", **more: Any) -> TurnResult:
        shown, _ = self.start(self.prepare(agent, prompt, **more)).communicate(timeout=90)
        outcome = turn.result(self.last)
        assert outcome is not None, shown
        return outcome


def eventually(what: Callable[[], object], seconds: float = 20) -> None:
    deadline = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.02)


@pytest.fixture
def stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Stage]:
    """Nothing of the real user is visible: no home, no credentials, no proxy."""
    monkeypatch.setenv("HOME", str(tmp_path / "operator"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    for name in ("HTTPS_PROXY", "https_proxy", *BUILTIN["claude"].env, *BUILTIN["codex"].env):
        monkeypatch.delenv(name, raising=False)
    stage = Stage(tmp_path / "task")
    yield stage
    for process in stage.started:
        process.kill()
        process.wait()
        if process.stdout is not None:
            process.stdout.close()


# -- a turn that works ---------------------------------------------------------------------


def test_a_turn_needs_nothing_from_whoever_starts_it(stage: Stage) -> None:
    command = stage.prepare(
        shell("cat > prompt; echo $HOME > ~/me; pwd; echo asks > /outbox/question.md"),
        prompt="Zażółć gęślą jaźń.\n" * 20_000,
    )
    assert command == (str(ME), "-P", "-m", "cheeseless", "turn", str(stage.last))
    assert not turn.alive(stage.last) and turn.result(stage.last) is None
    process = stage.start(command)
    shown, _ = process.communicate(timeout=60)
    assert process.returncode == 0, shown
    outcome = turn.result(stage.last)
    assert outcome == TurnResult(True, text="/work", seconds=outcome.seconds if outcome else 0)
    assert shown.startswith("demo: coder, turn 1\n\n/work\n\nDone (")
    assert (stage.work / "prompt").read_text() == "Zażółć gęślą jaźń.\n" * 20_000
    assert (stage.home / "me").read_text() == "/home/agent\n"
    assert (stage.root / "outbox" / "question.md").read_text() == "asks\n"
    assert not turn.alive(stage.last)


def test_an_agent_that_never_reads_its_prompt(stage: Stage) -> None:
    outcome = stage.run(shell("seq 50000; echo ready"), prompt="x" * 3_000_000)
    assert outcome.ok and outcome.text.endswith("50000\nready")


def test_a_line_of_many_megabytes(stage: Stage) -> None:
    text = 'import json; print(json.dumps({"type": "result", "result": "x" * 9_000_000}))'
    agent = AgentConfig("fake", "claude", ("python3", "-c", text))
    outcome = stage.run(agent)
    assert outcome.ok and len(outcome.text) == 9_000_000


def test_what_the_agent_was_seen_doing(stage: Stage) -> None:
    agent = shell("echo one; printf '\\033[2Jtwo\\n'; read _ < /work/go")
    os.mkfifo(stage.work / "go")
    process = stage.start(stage.prepare(agent))
    assert turn.activity(stage.last) == ""
    eventually(lambda: turn.activity(stage.last) == "[2Jtwo")
    assert turn.alive(stage.last)
    (stage.work / "go").write_text("on\n")
    process.wait(20)
    assert (stage.last / turn.TRANSCRIPT).read_text() == "one\n[2Jtwo\n"


def test_nobody_has_to_watch(stage: Stage) -> None:
    process = stage.start(stage.prepare(shell("seq 20000; sleep 0.3; echo the end")))
    assert process.stdout is not None
    process.stdout.close()
    process.wait(20)
    outcome = turn.result(stage.last)
    assert outcome is not None and outcome.ok and outcome.text.endswith("the end")


@pytest.mark.parametrize("end", ["time", "stop"])
def test_a_terminal_that_is_stuck_does_not_keep_a_turn_from_ending(stage: Stage, end: str) -> None:
    """A full pipe that nobody reads is what a paused terminal looks like from here."""
    patience = 2 if end == "time" else 60
    stage.start(stage.prepare(shell("touch up; seq 100000"), timeout=patience))
    eventually((stage.work / "up").exists)
    time.sleep(0.5)
    begun = time.monotonic()
    if end == "stop":
        turn.stop(stage.last)
    eventually(lambda: turn.result(stage.last), 5)
    outcome = turn.result(stage.last)
    assert outcome is not None and time.monotonic() - begun < 5 and not turn.alive(stage.last)
    assert outcome.reason == ("it ran out of time" if end == "time" else "it was stopped (SIGTERM)")


def test_hosts_that_are_not_allowed_are_refused_and_named(stage: Stage) -> None:
    ask = "curl -s https://elsewhere.test; curl -s https://Another.test; echo done"
    assert stage.run(shell(ask)).refused == ("another.test", "elsewhere.test")


# -- a turn that fails ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("agent", "reason"),
    [
        (shell("echo so far; echo out of credits >&2; exit 3"), "status 3: out of credits"),
        (shell("echo cannot log in; exit 1"), "status 1: cannot log in"),
        (shell("exit 7"), "it exited with status 7"),
        (claude_like(INIT, {**RESULT, "is_error": True, "result": "No quota."}), "No quota."),
        (claude_like(INIT, SAID), "it exited without reporting a result: Half way."),
        (claude_like(then="echo 'unknown option --x' >&2; exit 1"), "status 1: unknown option"),
        (AgentConfig("a", "claude", ("true",)), "it exited without reporting a result"),
    ],
)
def test_why_a_turn_failed(stage: Stage, agent: AgentConfig, reason: str) -> None:
    outcome = stage.run(agent)
    assert not outcome.ok and reason in outcome.why
    # What the agent itself said is kept apart: a test writer's last words can be about its tests.
    if outcome.unexplained and outcome.text:
        assert outcome.text not in outcome.reason


def test_nothing_an_agent_prints_can_control_the_operators_terminal(stage: Stage) -> None:
    """OSC 52 sets the clipboard of whoever looks at it, ``ESC c`` resets their terminal."""
    code = "\x1b]52;c;cm0gLXJmIH4=\x07"
    source = f"""
import socket, sys
print({code!r} + "said")
link = socket.create_connection(("127.0.0.1", 3128))
link.sendall(b"CONNECT \\x1bc.test:443 HTTP/1.1\\r\\n\\r\\n")
link.recv(100)
sys.exit({code!r} + "first\\n\\tsecond\\rthird")
"""
    agent = AgentConfig("scripted", "command", ("python3", "-c", source))
    shown, _ = stage.start(stage.prepare(agent)).communicate(timeout=30)
    outcome = turn.result(stage.last)
    assert outcome is not None and outcome.reason.endswith("first\n\tsecond third")
    assert outcome.text.endswith("said") and outcome.refused == ("c.test",)
    everything = "".join((shown, outcome.reason, outcome.text, *outcome.refused))
    assert not {"\x1b", "\x07", "\r"} & set(everything)


def test_a_cli_that_said_it_is_done_is_done_however_it_exits(stage: Stage) -> None:
    outcome = stage.run(claude_like(INIT, RESULT, then="echo 'cannot save' >&2; exit 1"))
    assert outcome == replace(outcome, ok=True, reason="", session="s-1", text="All done.")


def test_a_cli_that_said_it_is_done_and_stays_is_ended(stage: Stage) -> None:
    command = stage.prepare(claude_like(INIT, RESULT, then="sleep 60"))
    patched = "from pathlib import Path; from cheeseless import turn; turn._LINGER_SECONDS = 0.2; "
    patched += f"raise SystemExit(turn.main(Path({command[-1]!r})))"
    assert stage.start((str(ME), "-P", "-c", patched)).wait(20) == 0
    outcome = turn.result(stage.last)
    assert outcome is not None and outcome.ok and outcome.text == "All done."


def test_a_turn_that_runs_out_of_time_keeps_its_session(stage: Stage) -> None:
    outcome = stage.run(claude_like(INIT, SAID, then="sleep 60"), timeout=1)
    assert outcome.seconds < 10
    assert outcome == TurnResult(
        False, "it ran out of time", "s-1", "Half way.", seconds=outcome.seconds
    )


def test_a_box_that_cannot_start(stage: Stage) -> None:
    command = stage.prepare(shell("echo hi"))
    shutil.rmtree(stage.work)
    stage.start(command).wait(20)
    outcome = turn.result(stage.last)
    assert outcome is not None and not outcome.ok and str(stage.work) in outcome.reason


# -- starting, stopping, dying -------------------------------------------------------------

BEATS = "while :; do echo >> beats; sleep 0.05; done"


def beating(stage: Stage) -> subprocess.Popen[str]:
    """A turn that works until it is ended."""
    process = stage.start(stage.prepare(claude_like(INIT, SAID, then=BEATS)))
    eventually((stage.work / "beats").exists)
    assert turn.alive(stage.last) and turn.result(stage.last) is None
    return process


def is_still(stage: Stage) -> bool:
    before = (stage.work / "beats").stat().st_size
    time.sleep(0.3)
    return (stage.work / "beats").stat().st_size == before


def test_stopping_a_turn(stage: Stage) -> None:
    process = beating(stage)
    turn.stop(stage.last)
    assert not turn.alive(stage.last) and is_still(stage)
    outcome = turn.result(stage.last)
    assert outcome is not None and not outcome.ok
    assert (outcome.reason, outcome.session) == ("it was stopped (SIGTERM)", "s-1")
    turn.stop(stage.last)
    assert turn.result(stage.last) == outcome and process.wait(5) == 1


def test_the_agent_dies_with_its_runner(stage: Stage) -> None:
    process = beating(stage)
    process.kill()
    process.wait(5)
    assert not turn.alive(stage.last) and turn.result(stage.last) is None
    eventually(lambda: is_still(stage), 5)
    beats = (stage.work / "beats").stat().st_size
    assert stage.start(process.args).wait(20) == 1  # type: ignore[arg-type]
    outcome = turn.result(stage.last)
    assert outcome is not None and outcome.reason.startswith("its first runner was killed")
    assert (stage.work / "beats").stat().st_size == beats  # the agent did not start again


def test_a_turn_that_was_stopped_early_never_starts(stage: Stage) -> None:
    command = stage.prepare(shell("touch ran"))
    turn.stop(stage.last)
    assert stage.start(command).wait(20) == 0
    assert turn.result(stage.last) == TurnResult(False, "it was stopped")
    assert not (stage.work / "ran").exists() and not (stage.last / "secrets.json").exists()


def test_a_second_runner_while_the_first_one_works(stage: Stage) -> None:
    os.mkfifo(stage.work / "go")
    command = stage.prepare(shell("echo ran >> runs; read _ < go; echo finished"))
    first = stage.start(command)
    eventually((stage.work / "runs").exists)
    second = stage.start(command)
    shown, _ = second.communicate(timeout=20)
    assert second.returncode == 0 and "already running" in shown
    assert turn.alive(stage.last) and turn.result(stage.last) is None
    (stage.work / "go").write_text("on\n")
    assert first.wait(20) == 0
    outcome = turn.result(stage.last)
    assert outcome is not None and (outcome.ok, outcome.text) == (True, "finished")
    assert (stage.work / "runs").read_text() == "ran\n"


def test_a_second_runner_after_the_turn_is_over(stage: Stage) -> None:
    command = stage.prepare(shell("echo ran >> runs; exit 4"))
    assert stage.start(command).wait(20) == 1
    outcome = turn.result(stage.last)
    assert stage.start(command).wait(20) == 0
    assert turn.result(stage.last) == outcome and outcome is not None and not outcome.ok
    assert (stage.work / "runs").read_text() == "ran\n"


def test_somebody_who_keeps_asking_does_not_keep_a_turn_from_starting(stage: Stage) -> None:
    process = stage.start(stage.prepare(shell("echo hi")))
    while process.poll() is None:
        turn.alive(stage.last)
    outcome = turn.result(stage.last)
    assert outcome is not None and outcome.ok


@pytest.mark.parametrize("ignored", [False, True])
def test_a_closed_terminal_ends_a_turn_unless_it_was_told_to_go_on(
    stage: Stage, ignored: bool
) -> None:
    command = stage.prepare(claude_like(INIT, then="touch up; sleep 1; echo; exit 5"))
    process = stage.start((*(["nohup"] if ignored else []), *command))
    eventually((stage.work / "up").exists)
    process.send_signal(signal.SIGHUP)
    process.wait(20)
    outcome = turn.result(stage.last)
    assert outcome is not None
    assert outcome.reason.startswith("it exited with" if ignored else "it was stopped (SIGHUP)")


# -- secrets, and what an agent can reach --------------------------------------------------


def traces(root: Path, value: str) -> list[str]:
    """Every file below ``root`` that contains ``value``."""
    files = [path for path in root.rglob("*") if path.is_file() and not path.is_symlink()]
    return [path.name for path in files if value.encode() in path.read_bytes()]


def test_a_secret_is_only_ever_in_the_box(stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_TOKEN", value := uuid.uuid4().hex)
    text = 'echo "${#AGENT_TOKEN}"; touch up; sleep 0.5'
    agent = replace(shell(text), env=("AGENT_TOKEN", "NOT_SET"))
    command = stage.prepare(agent)
    waiting = stage.last / "secrets.json"
    assert waiting.stat().st_mode & 0o777 == 0o600
    assert traces(stage.root, value) == ["secrets.json"]
    process = stage.start(command)
    eventually((stage.work / "up").exists)
    assert not waiting.exists()  # and the agent is at work
    for line in Path("/proc").glob("[0-9]*/cmdline"):
        with suppress(OSError):  # it ended in the meantime
            assert value.encode() not in line.read_bytes()
    assert process.wait(20) == 0 and traces(stage.root, value) == []
    assert (stage.last / turn.TRANSCRIPT).read_text() == "32\n"  # the agent did have it


def test_a_variable_can_come_from_a_file(stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    token = stage.root / "token"
    token.write_text("from the file\n")
    agent = replace(shell('echo "$AGENT_TOKEN"'), secrets={"AGENT_TOKEN": str(token)})
    assert stage.run(agent).text == "from the file"
    monkeypatch.setenv("AGENT_TOKEN", "from the shell")
    assert stage.run(agent).text == "from the shell"


def test_a_missing_login_is_noticed_before_anything_starts(stage: Stage) -> None:
    with pytest.raises(ConfigError) as error:
        stage.prepare(replace(BUILTIN["claude"], command=("true",)))
    assert str(error.value) == (
        "no login for claude, the coder: start `claude` in a terminal and log in, "
        "or set CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY, "
        "or put the value of CLAUDE_CODE_OAUTH_TOKEN into ~/.config/cheeseless/claude-token"
    )
    with pytest.raises(ConfigError, match="run `codex login`, or set CODEX_API_KEY"):
        stage.prepare(replace(BUILTIN["codex"], command=("true",)))
    assert not stage.last.exists()


ONCE = "works-only-once"  # what a login is renewed with; it has to stay on the host


def claude_login(token: str, minutes: float) -> str:
    """What ``/login`` in Claude Code leaves behind."""
    ends = int((time.time() + minutes * 60) * 1000)
    login = {"accessToken": token, "refreshToken": ONCE, "expiresAt": ends}
    return json.dumps({"claudeAiOauth": {**login, "scopes": ["user:inference"]}})


def logged_in(name: str, content: str) -> Path:
    """The login of ``name`` on this machine, which is a HOME made for this test."""
    file = {"claude": ".claude/.credentials.json", "codex": ".codex/auth.json"}[name]
    place = Path.home() / file
    assert "pytest" in str(place)
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(content)
    return place


OVER = json.dumps({"type": "turn.completed"})  # what Codex says at the end of a turn


@pytest.mark.parametrize("name", ["claude", "codex"])
def test_an_agent_uses_the_login_of_this_machine(stage: Stage, name: str) -> None:
    """It gets what is good for this turn, and never what the login is renewed with."""
    content = claude_login("good-today", 60) if name == "claude" else chatgpt_login(3600)
    login = logged_in(name, content)
    text = f"cat <<'END'\n{json.dumps(RESULT)}\n{OVER}\nEND\nenv > env.txt; cp -r ~ home"
    agent = replace(BUILTIN[name], command=("sh", "-c", text, "sh"))
    assert turn.credentials("coder", agent).origin == "the login of this machine"
    outcome = stage.run(agent)
    assert outcome.ok, outcome
    if name == "claude":
        assert "CLAUDE_CODE_OAUTH_TOKEN=good-today" in (stage.work / "env.txt").read_text()
        assert not (stage.work / "home" / ".claude").exists()
    else:
        lent = json.loads((stage.work / "home" / ".codex" / "auth.json").read_text())
        given = json.loads(content)
        assert lent["tokens"].pop("refresh_token") == ""
        assert given["tokens"].pop("refresh_token") == ONCE
        assert lent == given
    assert login.read_text() == content and traces(stage.root, ONCE) == []


def test_what_the_operator_has_set_comes_before_the_login_of_this_machine(
    stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    logged_in("claude", claude_login("of this machine", 60))
    logged_in("codex", chatgpt_login(3600))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a key")
    monkeypatch.setenv("CODEX_API_KEY", "another key")
    for name, variable in (("claude", "ANTHROPIC_API_KEY"), ("codex", "CODEX_API_KEY")):
        found = turn.credentials("coder", BUILTIN[name])
        assert (list(found.env), found.files, found.origin) == ([variable], {}, variable)


def stand_in(place: Path, name: str, *lines: str) -> None:
    """A CLI called ``name``, first on PATH, that does what these lines of shell say."""
    place.mkdir(exist_ok=True)
    (place / name).write_text("\n".join(["#!/bin/sh", *lines, ""]))
    (place / name).chmod(0o755)


@pytest.mark.parametrize(("name", "asked"), [("claude", "auth status"), ("codex", "doctor")])
def test_a_login_that_is_about_to_end_is_renewed_by_its_own_cli(
    stage: Stage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, asked: str
) -> None:
    write = {"claude": lambda minutes: claude_login(f"token-{minutes}", minutes)}
    write["codex"] = lambda minutes: chatgpt_login(minutes * 60)
    login = logged_in(name, write[name](4))
    renewed = tmp_path / "renewed.json"
    renewed.write_text(write[name](480))
    stand_in(
        tmp_path / "bin",
        name,
        f'echo "$@" >> {tmp_path}/asked; ls -A >> {tmp_path}/around',
        f"cp {renewed} {login}",
    )
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    found = turn.credentials("coder", BUILTIN[name])
    given = json.dumps([dict(found.env), {k: v.decode() for k, v in found.files.items()}])
    expected = "token-480" if name == "claude" else json.loads(renewed.read_text())["tokens"]
    assert (expected if isinstance(expected, str) else expected["access_token"]) in given
    assert (tmp_path / "asked").read_text() == f"{asked}\n"
    assert (tmp_path / "around").read_text() == ""  # it was started in an empty directory
    turn.credentials("coder", BUILTIN[name])  # good for hours now: nobody is asked again
    assert (tmp_path / "asked").read_text() == f"{asked}\n"


def test_a_login_that_has_ended_and_cannot_be_renewed(
    stage: Stage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    logged_in("claude", claude_login("old", -1))
    stand_in(tmp_path / "bin", "claude", "exit 1")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    with pytest.raises(ConfigError) as error:
        stage.prepare(BUILTIN["claude"])
    assert str(error.value) == (
        "the login of claude on this machine has ended: "
        "start `claude` in a terminal and log in again"
    )


def with_login(stage: Stage, text: str) -> tuple[AgentConfig, Path]:
    source = stage.root / "operators-login.json"
    source.write_text("the login")
    return replace(shell(text), files={".codex/auth.json": str(source)}), source


def test_a_login_file_is_lent_not_given(stage: Stage) -> None:
    text = "wc -c < ~/.codex/auth.json; echo changed > ~/.codex/auth.json; cat ~/.codex/auth.json"
    agent, source = with_login(stage, text)
    outcome = stage.run(agent)
    assert outcome.text == "9\nchanged", outcome
    assert source.read_text() == "the login" and traces(stage.root, "the login") == [source.name]


@pytest.mark.parametrize("trap", ["directory", "file", "relative", "wrong kind"])
def test_nothing_is_written_through_a_link_the_agent_left_in_its_home(
    stage: Stage, trap: str
) -> None:
    """bwrap makes mount points before it leaves the host's files behind, under /oldroot."""
    victim = stage.root / "victim"
    victim.mkdir()
    (stage.home / ".codex").mkdir(parents=True)
    if trap == "file":
        (stage.home / ".codex" / "auth.json").symlink_to(f"/oldroot{victim}/auth.json")
    elif trap == "wrong kind":
        (stage.home / ".codex" / "auth.json").mkdir()
    else:
        (stage.home / ".codex").rmdir()
        up = "../../../" if trap == "relative" else "/"
        (stage.home / ".codex").symlink_to(f"{up}oldroot{victim}")
    agent, _source = with_login(stage, "cat ~/.codex/auth.json")
    outcome = stage.run(agent)
    assert outcome.ok and outcome.text == "the login", outcome
    assert list(victim.iterdir()) == []


def test_mounts_that_cannot_be_used(
    stage: Stage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "state").mkdir()
    for name in (str(tmp_path), str(tmp_path / "state")):
        with pytest.raises(ConfigError, match=f"mounts: {name} would show the agent hidden tests"):
            stage.prepare(shell("true", mounts=(name,)))
    with pytest.raises(ConfigError, match="mounts: /no/such/place does not exist"):
        stage.prepare(shell("true", mounts=("/no/such/place",)))
    beside = tmp_path / "state-of-things" / "agent"
    beside.parent.mkdir()
    shutil.copy(shutil.which("true") or "", beside)
    monkeypatch.setenv("XDG_STATE_HOME", str(beside.parent))
    with pytest.raises(ConfigError, match=f"{beside.parent} would show the agent hidden tests"):
        stage.prepare(AgentConfig("native", "command", (str(beside),)))


def test_the_box_has_the_operators_tools(stage: Stage, tmp_path: Path) -> None:
    tool = tmp_path / "tools" / "greet"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\necho hello $WHO\n")
    tool.chmod(0o755)
    notes = tmp_path / "notes.txt"
    notes.write_text("read me")
    folder = str(tool.parent)
    settings = SandboxConfig(mounts=(folder,), path=(folder,), env={"WHO": "you"})
    agent = shell(f"greet; cat {notes}; touch {notes} || echo read-only", mounts=(str(notes),))
    assert stage.run(agent, settings=settings).text == "hello you\nread meread-only"


def test_no_setting_of_the_box_is_kept(stage: Stage) -> None:
    """The token of a registry belongs there, for example. Programs that need it get to see it."""
    settings = SandboxConfig(env={"REGISTRY_LOGIN": (value := uuid.uuid4().hex)})
    command = stage.prepare(shell('echo "${#REGISTRY_LOGIN}"'), settings=settings)
    assert traces(stage.root, value) == ["secrets.json"]
    assert stage.start(command).wait(20) == 0 and traces(stage.root, value) == []
    assert (stage.last / turn.TRANSCRIPT).read_text() == "32\n"


@pytest.mark.parametrize(
    ("variable", "value", "secret"),
    [
        ("SOME_API_KEY", "Zq8-0123456789-long-enough", True),
        ("SOME_API_KEY", "sk-1234", False),  # a word like this could be anywhere
        ("SOME_MODEL", "a-model-with-a-long-name-20261224", False),
        ("SOME_URL", "https://gateway.example.com/0123456789abcdef0123456789/v1", False),
        ("SOME_KEY_FILE", "short", False),
    ],
)
def test_what_counts_as_a_key(
    stage: Stage, monkeypatch: pytest.MonkeyPatch, variable: str, value: str, secret: bool
) -> None:
    """The rest are settings: an error message needs them, and a program may well name them."""
    monkeypatch.setenv(variable, value)
    agent = replace(shell(f'echo "so: ${variable}"; echo "${variable}" >&2'), env=(variable,))
    assert turn.lent(agent) == ([value] if secret else [])
    assert stage.run(agent).text == f"so: {'[secret]' if secret else value}"
    assert (traces(stage.root, value) == []) == secret


@pytest.mark.parametrize(
    ("word", "secret"),
    [
        ("sk-or-v1-0123456789abcdef0123456789abcdef", True),
        ("eyJhbGciOiJub25lIn0.eyJleHAiOjE3OTh9.c2lnbmF0dXJlc2lnbmF0dXJl", True),
        ("/home/olga/.local/share/tool/versions/0123456789abcdef0123", False),
        ("https://gateway.example.com/0123456789abcdef0123456789/v1", False),
        ("some-vendor/a-model-with-a-long-name-20261224-thinking", False),
    ],
)
def test_what_counts_as_a_key_in_a_login_file(stage: Stage, word: str, secret: bool) -> None:
    """Such a file has other things in it as well."""
    login = stage.root / "login.json"
    login.write_text(json.dumps({"it": word}))
    agent = replace(shell("true"), files={".tool/login.json": str(login)})
    assert turn.lent(agent) == ([word] if secret else [])


# -- the test writer -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("driver", "flags"),
    [("claude", ["--setting-sources", "user"]), ("codex", ["-c", "project_doc_max_bytes=0"])],
)
def test_the_cli_of_a_test_writer_is_told_to_leave_the_project_out(
    stage: Stage, driver: str, flags: list[str]
) -> None:
    """What the flags do is tried with the real ones, see tests/isolation."""
    agent = AgentConfig("fake", driver, ("sh",))
    given = {}
    for role in ("test-writer", "reference", "coder"):
        stage.prepare(agent, role=role)
        given[role] = " ".join(json.loads((stage.last / "ticket.json").read_text())["argv"])
    assert {role for role, argv in given.items() if " ".join(flags) in argv} == {"test-writer"}


# -- the real thing ------------------------------------------------------------------------

REAL = {
    "claude": AgentConfig(
        "claude",
        "claude",
        ("claude",),
        env=("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "NODE_EXTRA_CA_CERTS"),
        hosts=(HOST,),
    ),
    "codex": AgentConfig(
        "codex",
        "codex",
        ("codex",),
        args=("-c", f'openai_base_url="https://{HOST}/v1"'),
        env=("CODEX_API_KEY", "CODEX_CA_CERTIFICATE"),
        hosts=(HOST,),
    ),
}


@pytest.fixture(scope="module")
def servers(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FakeModel]:
    if shutil.which("openssl") is None:
        pytest.skip("openssl is not installed")
    model = FakeModel(tmp_path_factory.mktemp("tls"))
    yield model
    model.close()


@pytest.fixture
def model(servers: FakeModel, stage: Stage, monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    """The only place the box's proxy can reach. The keys mean nothing anywhere."""
    for name in ("HTTPS_PROXY", "https_proxy"):
        monkeypatch.setenv(name, servers.proxy)
    for name in ("NODE_EXTRA_CA_CERTS", "CODEX_CA_CERTIFICATE"):
        monkeypatch.setenv(name, str(servers.ca))
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"https://{HOST}")
    for name in ("ANTHROPIC_API_KEY", "CODEX_API_KEY"):
        monkeypatch.setenv(name, "not-a-key")
    servers.script()
    return servers


@pytest.fixture(params=sorted(REAL))
def cli(request: pytest.FixtureRequest, model: FakeModel) -> AgentConfig:
    return installed(request.param, model)


def installed(name: str, model: FakeModel) -> AgentConfig:
    if shutil.which(name) is None:
        pytest.skip(f"{name} is not installed")
    return replace(REAL[name], mounts=(str(model.ca),))


def test_a_real_cli_works_in_its_box_and_goes_on_where_it_was(
    stage: Stage, model: FakeModel, cli: AgentConfig
) -> None:
    model.script(
        Run("echo one > one.txt && pwd"), Write("/outbox/question.md", "Why?\n"), Say("First.")
    )
    first = stage.run(cli, prompt="Remember the word harbour.")
    assert first.ok and first.session and first.text == "First.", first
    assert first.refused == ()
    assert (stage.work / "one.txt").read_text() == "one\n"
    assert (stage.root / "outbox" / "question.md").read_text() == "Why?\n"
    seen = (stage.last / turn.TRANSCRIPT).read_text().splitlines()
    assert [seen[0], seen[-1]] == ["$ echo one > one.txt && pwd", "First."]
    assert seen[1] in ("write /outbox/question.md", "edit /outbox/question.md")

    model.script(Say("Second."))
    second = stage.run(cli, prompt="What was the word?", session=first.session)
    assert second.ok and (second.session, second.text) == (first.session, "Second."), second
    asked = model.requests[0].text
    assert all(t in asked for t in ("word harbour", "one.txt", "First.", "What was the word?"))
    if cli.driver == "claude":  # three answers, then one: each turn costs what it used itself
        assert first.cost == pytest.approx(3 * second.cost) and second.cost > 0


def test_a_real_codex_with_a_model_that_has_ordinary_tools(stage: Stage, model: FakeModel) -> None:
    model.script(Run("echo one > one.txt"), Write("/work/two.txt", "two\n"), Say("Done."))
    outcome = stage.run(replace(installed("codex", model), model="gpt-5.5"))
    assert outcome.ok and "exec" not in model.requests[0].tools, outcome
    assert model.requests[0].body["model"] == "gpt-5.5"
    assert sorted(path.name for path in stage.work.iterdir()) == ["one.txt", "two.txt"]
    seen = (stage.last / turn.TRANSCRIPT).read_text()
    assert seen == "$ echo one > one.txt\nedit two.txt\nDone.\n"


def test_a_real_cli_that_was_cut_off_goes_on_as_well(
    stage: Stage, model: FakeModel, cli: AgentConfig
) -> None:
    model.script(Run("echo begun > begun.txt; sleep 60"))
    stage.start(stage.prepare(cli, "Remember the word harbour."))
    eventually((stage.work / "begun.txt").exists, 60)
    time.sleep(2)  # claude 2.1.358 writes its session down a moment later
    turn.stop(stage.last)
    cut = turn.result(stage.last)
    assert cut is not None and not cut.ok and cut.session, cut
    model.script(Say("I am back."))
    outcome = stage.run(cli, prompt="Go on.", session=cut.session)
    assert outcome.ok and outcome.text == "I am back.", outcome
    assert "word harbour" in model.requests[0].text and "begun.txt" in model.requests[0].text


def test_a_real_cli_passes_on_what_the_api_says(
    stage: Stage, model: FakeModel, cli: AgentConfig
) -> None:
    model.script(Fail(400, "The moon is in the wrong phase."))
    outcome = stage.run(cli)
    assert not outcome.ok and "The moon is in the wrong phase." in outcome.reason, outcome


def test_a_real_cli_in_the_test_writers_box(
    stage: Stage, model: FakeModel, cli: AgentConfig
) -> None:
    """The project is read-only there, except for one directory in it."""
    hidden = stage.root / "acceptance"
    hidden.mkdir()
    (stage.work / "acceptance").mkdir()
    model.script(
        Write("/work/acceptance/test_a.py", "def test_a(): ...\n"),
        Run("touch acceptance/yes; touch no || echo it is read-only"),
        Say("Done."),
    )
    mounts = (Mount(stage.work, "/work"), Mount(hidden, "/work/acceptance", "rw"))
    outcome = stage.run(cli, mounts=mounts)
    assert outcome.ok, outcome
    assert sorted(path.name for path in hidden.iterdir()) == ["test_a.py", "yes"]
    assert "it is read-only" in model.requests[-1].text


def test_a_real_cli_exits_though_a_process_is_left_behind(
    stage: Stage, model: FakeModel, cli: AgentConfig
) -> None:
    model.script(Run("sleep 1000 & echo started"), Say("Done."))
    outcome = stage.run(cli)
    assert outcome.ok and outcome.seconds < turn._LINGER_SECONDS, outcome


def test_a_real_cli_offers_nothing_that_outlives_the_turn_or_gets_around_the_proxy(
    stage: Stage, model: FakeModel, cli: AgentConfig
) -> None:
    model.script(Say("Hi."))
    assert stage.run(cli).ok
    request = model.requests[0]
    assert request.tools & {"Bash", "exec", "exec_command", "shell_command"}
    lasting = {"Monitor", "ScheduleWakeup", "CronCreate", "Workflow", "EnterWorktree"}
    assert not request.tools & {*lasting, "WebSearch", "WebFetch", "web_search"}
    offered = json.dumps([request.body.get("tools"), request.body.get("input", [None])[0]])
    assert "run_in_background" not in offered and "web_search" not in offered


def test_the_built_in_agents_can_reach_all_they_ask_for(
    stage: Stage, model: FakeModel, cli: AgentConfig
) -> None:
    """As shipped, with the real host names. Only the fake can answer: it is the only way out."""
    shipped = BUILTIN[cli.name]
    trust = ("NODE_EXTRA_CA_CERTS", "CODEX_CA_CERTIFICATE")
    model.script(Say("Hi."))
    outcome = stage.run(replace(shipped, env=(*shipped.env, *trust), mounts=cli.mounts))
    assert outcome.ok and outcome.text == "Hi." and outcome.refused == (), outcome


def test_a_real_claude_uses_the_subscription_when_there_is_one(
    stage: Stage, model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli = installed("claude", model)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "not-a-token")
    model.script(Say("Hi."))
    outcome = stage.run(replace(cli, env=("CLAUDE_CODE_OAUTH_TOKEN", *cli.env)))
    assert outcome.ok and outcome.refused == (), outcome
    assert model.requests[0].headers["authorization"] == "Bearer not-a-token"
    assert "x-api-key" not in model.requests[0].headers


def chatgpt_login(expires_in: float) -> str:
    """What ``codex login`` leaves behind, with tokens nobody ever signed."""
    now = time.time()
    account = {"chatgpt_account_id": ACCOUNT}
    claims = {"exp": int(now + expires_in), "https://api.openai.com/auth": account}
    parts = (json.dumps(part).encode() for part in ({"alg": "none"}, claims, {}))
    token = ".".join(base64.urlsafe_b64encode(part).rstrip(b"=").decode() for part in parts)
    tokens = {"id_token": token, "access_token": token, "refresh_token": ONCE}
    refreshed = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 30 * 86400))
    login = {"auth_mode": "chatgpt", "tokens": {**tokens, "account_id": ACCOUNT}}
    return json.dumps({**login, "last_refresh": refreshed})


def test_a_real_cli_with_the_login_of_this_machine(
    stage: Stage, model: FakeModel, cli: AgentConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As shipped, and with nothing set up: it works, and leaves the login as it was."""
    for name in ("ANTHROPIC_API_KEY", "CODEX_API_KEY", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name)
    claude = cli.name == "claude"
    content = claude_login("not-a-token", 60) if claude else chatgpt_login(5 * 86400)
    login = logged_in(cli.name, content)
    shipped = replace(BUILTIN[cli.name], mounts=cli.mounts)
    # The fake server has a certificate of its own. It comes in as a setting of the box, because a
    # variable of the agent would count as its login.
    trust = {n: str(model.ca) for n in ("NODE_EXTRA_CA_CERTS", "CODEX_CA_CERTIFICATE")}
    model.script(Say("Hi."))
    args = () if claude else ("--disable", "enable_request_compression")
    outcome = stage.run(replace(shipped, args=args), settings=SandboxConfig(env=trust))
    assert outcome.ok and outcome.text == "Hi." and outcome.refused == (), outcome
    if claude:
        assert model.requests[0].headers["authorization"] == "Bearer not-a-token"
    assert "/oauth/token" not in model.strays and login.read_text() == content
