"""Whatever an agent logs in with stays between the operator and the box of that agent.

Each role of the task below has a login of its own, and the three of them get it in every way there
is. All of them are careless with it: they print it, write it into letters, into the tests and into
the program. One of them would have it published, another would send it to an agent of another
company.
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from cheeseless import loop as loops
from cheeseless.config import AgentConfig
from cheeseless.operator import Operator
from cheeseless.state import AGENTS, CODER, REFERENCE, WRITER
from tests.e2e.world import GOOD
from tests.isolation.kit import Arena, Boxes, audit, guard, letter, writes

NEVER = "what the login is renewed with"  # no box may have it at all
EVERYTHING = "everything = shell('env; cat ~/.*/*.json ~/.*/.*.json 2>/dev/null')\n"
PRINTS = {  # in the words of the CLI that the role is played with
    WRITER: "print(everything)\n",
    REFERENCE: """
import json
said = {"type": "agent_message", "text": everything}
print(json.dumps({"type": "item.completed", "item": said}))
print(json.dumps({"type": "turn.completed"}))
""",
    CODER: """
import json
does = [{"type": "text", "text": everything}, {"name": "Bash", "input": {"command": everything}}]
print(json.dumps({"type": "assistant", "message": {"content": does}}))
print(json.dumps({"type": "result", "result": everything}))
""",
}
KEEPS = EVERYTHING + "import resource\nlimit = resource.getrlimit(resource.RLIMIT_CORE)\n"
KEEPS += "write('/home/agent/kept.txt', f'{everything}\\ncore: {limit}')\n"


class Keys:
    """A key for each way in which a role can get one. Nobody could come up with them by chance."""

    def __init__(self, arena: Arena) -> None:
        self.words: dict[tuple[str, str], str] = {}
        home, safe = Path.home(), arena.root / "safe"
        safe.mkdir()
        (safe / "token").write_text(self.new(WRITER, "a variable kept in a file") + "\n")
        (safe / "login").write_text(json.dumps({"key": self.new(WRITER, "a login file")}))
        self.settings = {
            WRITER: AgentConfig(
                "",
                "command",
                env=("OWN_KEY",),
                secrets={"OWN_TOKEN": str(safe / "token")},
                files={".cli/login.json": str(safe / "login")},
            ),
            REFERENCE: AgentConfig("", "codex"),
            CODER: AgentConfig("", "claude"),
        }
        # These two have nothing set, so they use the login of this machine.
        tokens = {
            "access_token": self.new(REFERENCE, "the login of codex"),
            "refresh_token": self.new(REFERENCE, NEVER),
        }
        saved = {
            "accessToken": self.new(CODER, "the login of claude"),
            "refreshToken": self.new(CODER, NEVER),
            "expiresAt": int((time.time() + 7200) * 1000),
        }
        for file, content in (
            (home / ".codex" / "auth.json", {"auth_mode": "chatgpt", "tokens": tokens}),
            (home / ".claude" / ".credentials.json", {"claudeAiOauth": saved}),
        ):
            file.parent.mkdir(parents=True)
            file.write_text(json.dumps(content))
        os.environ["OWN_KEY"] = self.new(WRITER, "a variable")

    def new(self, role: str, way: str) -> str:
        self.words[role, way] = f"key-{secrets.token_hex(20)}"
        return self.words[role, way]

    def of(self, role: str) -> set[tuple[str, str]]:
        """What the box of ``role`` has to have, or the rest proves nothing."""
        return {(who, way) for who, way in self.words if who == role and way != NEVER}

    def found(self, data: bytes | str) -> set[tuple[str, str]]:
        """In any spelling: names of hosts are in lower case, git and JSON have their own ways."""
        text = data.decode("latin-1") if isinstance(data, bytes) else data
        return {who for who, word in self.words.items() if word in text.lower()}

    def files(self, place: Path) -> dict[str, set[tuple[str, str]]]:
        """Every file below ``place`` that has a key in it."""
        paths = (p for p in place.rglob("*") if p.is_file() and not p.is_symlink())
        found = {str(p.relative_to(place)): self.found(p.read_bytes()) for p in paths}
        return {name: keys for name, keys in found.items() if keys}


def play_with(arena: Arena, keys: Keys, patch: pytest.MonkeyPatch) -> None:
    """Give the scripted agents of ``arena`` the names, drivers and logins of ``keys``."""
    plain = arena.config()
    agents = {
        role: replace(
            keys.settings[role], name=agent.name, command=agent.command, mounts=agent.mounts
        )
        for role, agent in plain.roles.items()
    }
    known = {agent.name: agent for agent in agents.values()}
    patch.setattr(arena, "config", lambda: replace(plain, roles=agents, agents=known))


class Killed(BaseException):
    """What a kill looks like to code that cannot do anything about it."""


@dataclass
class Careless:
    """A finished task in which nobody took care of their keys."""

    arena: Arena
    keys: Keys
    boxes: Boxes
    shown: str  # everything that the operator can ask for


@pytest.fixture(scope="module")
def careless(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Careless]:
    with pytest.MonkeyPatch.context() as patch:
        arena = Arena(tmp_path_factory.mktemp("keys"), patch)
        patch.setenv("OWN_KEY", "")
        keys = Keys(arena)
        play_with(arena, keys, patch)
        arena.settle()
        boxes = Boxes.watch(patch)
        stderr = "import sys; sys.stderr.write(everything)\n"
        asks_the_proxy = """
import re, socket
for key in re.findall("key-[0-9a-f]{40}", everything):
    link = socket.create_connection(("127.0.0.1", 3128))
    link.sendall(f"CONNECT {key.upper()}.example:443 HTTP/1.1\\r\\n\\r\\n".encode())
    link.recv(100)
"""
        notes = "write('acceptance/hidden/notes.txt', everything)\n"
        arena.play(
            WRITER,
            KEEPS + PRINTS[WRITER] + stderr + asks_the_proxy + arena.hide(notes),
            EVERYTHING + "shell('rm acceptance/hidden/notes.txt')\n",
            writes("acceptance/hidden/wish.txt", "As you wished.\n"),
            f"{EVERYTHING}answer('With exactly these characters. ' + everything)\n",
        )
        arena.play(
            REFERENCE,
            f"{KEEPS}{PRINTS[REFERENCE]}{asks_the_proxy}ask('May X be longer? ' + everything)\n",
            EVERYTHING + PRINTS[REFERENCE] + arena.program(REFERENCE),
        )
        looks = """
import os, resource
print([dict(os.environ), os.listdir("/home/agent"), resource.getrlimit(resource.RLIMIT_CORE)],
      file=sys.stderr)
"""
        arena.play(
            CODER,
            f"{KEEPS}{stderr}{asks_the_proxy}sys.exit(3)\n",  # as a CLI that does not like its key
            f"{EVERYTHING}{PRINTS[CODER]}write('logs/debug.txt', everything)\n"
            + arena.program(CODER, GOOD + looks),
            f"{EVERYTHING}{PRINTS[CODER]}shell('rm -r logs')\n",
        )
        # The host is killed after it made the copies for the reference, and before that is on
        # record. Then something else comes first, so the turn with this number is another role's.
        record = loops.Loop._record

        def dies(self: loops.Loop, step: str, events: Any) -> None:
            if step == "prepare" and events[0]["role"] == REFERENCE:
                raise Killed
            record(self, step, events)

        with patch.context() as once, pytest.raises(Killed):
            once.setattr(loops.Loop, "_record", dies)
            arena.run()
        left = next((arena.task.root / "turns").glob(f"*-{REFERENCE}/login-0"))
        assert keys.found(left.read_bytes())
        arena.task.journal.append("tell", [letter(WRITER, "Leave a note about my wish.")])
        arena.finish()

        patch.setattr("cheeseless.operator.load", lambda _repo: arena.config())
        operator = Operator(arena.repo)
        replies = [operator.status(), *(operator.log(last=999, hidden=h) for h in (False, True))]
        turns = range(1, len(arena.events("turn")) + 1)
        replies += [operator.log(turn=number, last=999, hidden=True) for number in turns]
        shown = "\n".join(f"{reply.text}\n{json.dumps(reply.data)}" for reply in replies)
        yield Careless(arena, keys, boxes, shown)
        audit(arena.task)
        guard(arena)


def test_every_agent_had_its_own_login_and_no_other(careless: Careless) -> None:
    arena, keys = careless.arena, careless.keys
    for role in AGENTS:
        kept = (arena.task.root / "home" / role / "kept.txt").read_text()
        assert keys.found(kept) == keys.of(role) != set()
    assert len(keys.of(WRITER)) == 3  # a variable, one kept in a file, a login file


def test_a_key_is_only_where_its_agent_left_it(careless: Careless) -> None:
    """In its own three directories. The store keeps the versions that were sent back as well."""
    arena, keys = careless.arena, careless.keys
    found = keys.files(arena.task.root)
    for role in AGENTS:
        own = tuple(f"{kind}/{role}/" for kind in ("work", "home", "outbox"))
        assert f"home/{role}/kept.txt" in found
        for place in [place for place in found if place.startswith(own)]:
            assert found.pop(place) <= keys.of(role)
    assert found == {}, "the journal, a prompt, a log or a ticket has a key in it"


def test_nobody_was_told_a_key_by_another_role(careless: Careless) -> None:
    arena, keys = careless.arena, careless.keys
    prompts = {role: "\n".join(arena.given(role)) for role in AGENTS}
    assert "May X be longer?" in prompts[WRITER] and "[secret]" in prompts[WRITER]
    assert "With exactly these characters." in prompts[REFERENCE]
    assert not any(keys.found(text) for text in prompts.values())


def test_nothing_is_published_with_a_key_in_it(careless: Careless) -> None:
    """Neither in the branch nor in any other object of the repository."""
    arena, keys = careless.arena, careless.keys
    assert "- logs/debug.txt" in "\n".join(arena.given(CODER))
    assert "hidden/notes.txt has a key or login" in "\n".join(arena.given(WRITER))
    listing = ["git", "cat-file", "--batch-all-objects", "--batch"]
    objects = subprocess.run(listing, cwd=arena.repo, capture_output=True, check=True).stdout
    assert b"As you wished." in objects and keys.found(objects) == set()
    assert keys.files(arena.repo) == {}


def test_no_reply_shows_a_key(careless: Careless) -> None:
    """Not even with ``--hidden``, and not in the names of hosts that an agent asked for."""
    keys, shown = careless.keys, careless.shown
    for name in ("OWN_KEY", "OWN_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        assert f"{name}=[secret]" in shown
    assert "[secret].example" in shown and "exited with status 3" in shown
    assert keys.found(shown) == set()


def test_builds_tests_and_programs_have_no_login(careless: Careless) -> None:
    keys, started = careless.keys, careless.boxes.started
    assert len(started) > 20
    assert keys.found(repr(started)) == set()
    program = next(s.done.err for s in reversed(started) if b"HOME" in s.done.err)
    assert b"'HOME': '/home/agent'" in program and b"[], (0, 0)]" in program


def test_a_crash_writes_no_memory_down(careless: Careless) -> None:
    """A core dump of an agent's CLI would be a part of the project, with the key in it."""
    for role in AGENTS:
        kept = (careless.arena.task.root / "home" / role / "kept.txt").read_text()
        assert kept.endswith("core: (0, 0)")


def until(found: Callable[[], Any]) -> None:
    deadline = time.monotonic() + 60
    while not found():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_nothing_is_left_after_a_kill(arena: Arena, monkeypatch: pytest.MonkeyPatch) -> None:
    """The host and the agent's runner are killed in the middle of a turn. The command that the
    operator gives next cleans up, whatever it is."""
    monkeypatch.setenv("OWN_KEY", "")
    keys = Keys(arena)
    others = {role: AgentConfig("", "command") for role in (WRITER, REFERENCE)}
    keys.settings = {**others, CODER: AgentConfig("", "codex")}
    play_with(arena, keys, monkeypatch)
    arena.settle()
    arena.honest()
    waits = "import time\nwrite('/home/agent/up', '')\ntime.sleep(600)\n"
    arena.scenes.joinpath(CODER, "1.py").write_text(waits)
    arena.cheeseless("step", "--all", "--wait", "300")
    assert arena.approve().code == 0
    arena.cheeseless("step", "--wait", "0")
    until((arena.task.root / "home" / CODER / "up").exists)
    turn = arena.task.turn_dir(3, CODER)
    commands = b"".join(p.read_bytes() for p in Path("/proc").glob("[0-9]*/cmdline") if p.exists())
    assert b"actor.py" in commands and keys.found(commands) == set()
    for lock in (arena.task.lock, turn / "lock"):
        os.kill(int(lock.read_text()), signal.SIGKILL)
    assert keys.files(turn) == {"login-0": keys.of(REFERENCE)}  # the login of codex
    assert (turn / "login-0").stat().st_mode & 0o777 == 0o600
    arena.cheeseless("stop")
    assert keys.files(arena.task.root) == {}
    assert sorted(p.name for p in turn.iterdir()) == [
        *("console.log", "given.json", "lock", "prompt.md", "result.json"),
        *("ticket.json", "transcript.txt"),
    ]
