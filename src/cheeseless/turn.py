"""One agent turn: a process that gets its mail on stdin, works in a box and exits.

:func:`prepare` settles everything in advance and leaves it in the turn's directory, so the
command line it returns runs the same from any engine: it needs no environment, no terminal and
no particular directory. :func:`main` is what that command line does.

Two files tell how a turn is doing. ``lock`` is held for as long as the runner lives, however it
dies. ``result.json`` is complete as soon as it exists. Nothing else signals anything.

No secret is in the ticket or in a command line. Variables wait in a file that is deleted before
the agent starts, login files in private copies that are deleted when it is done. The agent can
say what it logs in with, on purpose or not, so :func:`without` goes over all that is written down.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path, PurePosixPath
from typing import IO

from cheeseless.config import AgentConfig, ConfigError, SandboxConfig
from cheeseless.drivers import Driver, Login, Progress, clean, driver, locate, short
from cheeseless.egress import open_egress
from cheeseless.project import exposes_tasks
from cheeseless.sandbox import HOME, Box, Mount, Process, clear
from cheeseless.state import WRITER
from cheeseless.suite import toolchain

TRANSCRIPT = "transcript.txt"
_TICKET, _PROMPT, _RESULT, _LOCK = "ticket.json", "prompt.md", "result.json", "lock"
_SECRETS, _LOGIN, _ERRORS = "secrets.json", "login-", "stderr.txt"
_LINE_LIMIT = 64 * 1024 * 1024
_REASON_LIMIT = 2000
OUT_OF_TIME = "it ran out of time"
VANISHED = "its process ended without leaving a result"
_LINGER_SECONDS = 10.0  # for a CLI to exit by itself once it said that its turn is over
_SOON_SECONDS = 300.0  # claude and codex renew a login that ends within five minutes
# A key or a token: a variable that is called so, or a word in a login file that looks like one.
_CALLED = re.compile("KEY|TOKEN|SECRET|PASSW|CREDENTIAL", re.IGNORECASE)
_LOOKS = re.compile(r"(?<![\w.~+/=-])(?=[\w.~+/=-]*[A-Za-z0-9]{16})[\w+=-][\w.~+/=-]{31,}")


@dataclass(frozen=True, slots=True)
class Ticket:
    """Everything the runner needs to know, except secrets."""

    title: str
    driver: str
    argv: Sequence[str]
    mounts: Sequence[Mount]
    path: Sequence[str]
    hosts: Sequence[str]
    timeout: float
    private: bool = False  # what the agent does is about hidden tests


@dataclass(frozen=True, slots=True)
class TurnResult:
    ok: bool
    reason: str = ""
    session: str = ""
    text: str = ""
    cost: float = 0.0
    seconds: float = 0.0
    refused: tuple[str, ...] = ()  # hosts the box asked for and did not get
    unexplained: bool = False  # neither its CLI nor its error output says why it failed

    @property
    def why(self) -> str:
        """The reason. If nothing explains it, the agent's last words may."""
        said = self.text[-_REASON_LIMIT:] if self.unexplained else ""
        return f"{self.reason}: {said}" if said else self.reason


@dataclass(frozen=True, slots=True)
class Credentials:
    """What an agent logs in with in one turn, and in a few words where it comes from."""

    env: Mapping[str, str]
    files: Mapping[str, bytes]  # by their path in HOME
    origin: str


def prepare(
    directory: Path,
    *,
    role: str,
    title: str,
    agent: AgentConfig,
    session: str,
    prompt: str,
    mounts: Sequence[Mount],
    settings: SandboxConfig,
    home: Path,
    timeout: float,
    login: Credentials | None = None,
) -> tuple[str, ...]:
    """Write the turn's directory, which must be new, and return the command line that runs it.

    What is wrong with the operator's settings is found here, before anything has started.
    """
    speaker = driver(agent.driver)
    login = login or credentials(role, agent)
    cli = locate(agent.command[0], (*agent.mounts, *settings.mounts))
    own = [*cli.mounts, *(Mount(p, str(p)) for p in map(Path.expanduser, map(Path, agent.mounts)))]
    for mount in own:
        if exposes_tasks(mount.source, settings.tested) or not mount.source.exists():
            why = "would show the agent hidden tests" if mount.source.exists() else "does not exist"
            raise ConfigError(f"[agents.{agent.name}] mounts: {mount.source} {why}")
    tools, tool_path, tool_env = toolchain(settings)
    directory = directory.absolute()
    directory.mkdir(parents=True, mode=0o700)
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    inside = [*mounts, Mount(home, HOME, "rw"), *tools, *own]
    for number, (name, content) in enumerate(login.files.items()):
        copy = directory / f"{_LOGIN}{number}"
        _write_private(copy, content)
        inside.append(Mount(copy, os.path.normpath(f"{HOME}/{name}"), "rw"))
    _make_way(inside, home)
    private = role == WRITER
    argv = (cli.argv0, *speaker.argv(agent, session, alone=private)[1:])
    path = (*tool_path, *cli.path)
    ticket = Ticket(title, agent.driver, argv, inside, path, agent.hosts, timeout, private)
    (directory / _TICKET).write_text(json.dumps(asdict(ticket), default=str, indent=1))
    (directory / _PROMPT).write_bytes(prompt.encode(errors="replace"))
    # The runner gets no environment, but it has to find bwrap and the way to the internet.
    host = {n: os.environ[n] for n in ("PATH", "HTTPS_PROXY", "https_proxy") if n in os.environ}
    box, words = {**tool_env, **speaker.env(login.env)}, _words(agent, login.env, login.files)
    secrets = {"host": host, "box": box, "words": words}
    _write_private(directory / _SECRETS, json.dumps(secrets).encode())
    return (sys.executable, "-P", "-m", "cheeseless", "turn", str(directory))


def credentials(role: str, agent: AgentConfig) -> Credentials:
    """What the operator has set comes first, and then the login the CLI has on this machine.

    An agent or a gateway often starts cheeseless without the operator's shell environment, so
    the value of a variable may be in a file as well.
    """
    env, logins = _set(agent)
    if env or logins:
        return Credentials(env, logins, " and ".join([*env, *(f"~/{name}" for name in logins)]))
    if borrowed := _borrowed(agent):
        logins = {name: content.encode() for name, content in borrowed.files.items()}
        return Credentials(borrowed.env, logins, "the login of this machine")
    if not (agent.env or agent.secrets or agent.files):
        return Credentials({}, {}, "no login")
    ways = [driver(agent.driver).login] if agent.driver != "command" else []
    ways += [f"set {' or '.join(agent.env)}"] if agent.env else []
    ways += [f"put the value of {name} into {file}" for name, file in agent.secrets.items()]
    ways += [f"create {file}" for file in agent.files.values()]
    raise ConfigError(f"no login for {agent.name}, the {role}: {', or '.join(ways)}")


def _set(agent: AgentConfig) -> tuple[dict[str, str], dict[str, bytes]]:
    """The variables and login files that the operator has set for ``agent``, if they are there."""
    stored = {name: Path(file).expanduser() for name, file in agent.secrets.items()}
    env = {name: file.read_text().strip() for name, file in stored.items() if file.is_file()}
    env |= {n: os.environ[n] for n in (*agent.env, *stored) if os.environ.get(n)}
    files = {name: Path(file).expanduser() for name, file in agent.files.items()}
    logins = {name: file.read_bytes() for name, file in files.items() if file.is_file()}
    return {name: value for name, value in env.items() if value}, logins


def lent(agent: AgentConfig) -> list[str]:
    """The keys and tokens that ``agent`` has in its box. Nothing that it leaves may hold one."""
    env, files = _set(agent)
    login = None
    with suppress(ConfigError):  # its driver does not exist, so it never had a turn
        login = driver(agent.driver).borrow()
    if login:
        env = {**login.env, **env}
        files = {**{name: text.encode() for name, text in login.files.items()}, **files}
    return _words(agent, env, files)


def _words(agent: AgentConfig, env: Mapping[str, str], files: Mapping[str, bytes]) -> list[str]:
    """Longest first. What is short is no key, and could be a word that a program needs."""
    values = [value for name, value in env.items() if name in agent.secrets or _CALLED.search(name)]
    texts = [content.decode(errors="replace") for content in files.values()]
    found = {word for text in (*texts, *values) for word in _LOOKS.findall(text)}
    found |= {value for value in values if len(value) >= 16 and "\n" not in value}
    return sorted(found, key=len, reverse=True)


def without(words: Iterable[str], text: str) -> str:
    """``text`` as anybody may read it. The proxy writes names in lower case."""
    wanted = "|".join(map(re.escape, words))
    return re.sub(wanted, "[secret]", text, flags=re.IGNORECASE) if wanted else text


def _borrowed(agent: AgentConfig) -> Login | None:
    """The CLI's own login. If it is about to end, the CLI renews it first, as it always does."""
    speaker = driver(agent.driver)
    login = speaker.borrow()
    if login and login.until < time.time() + _SOON_SECONDS:
        _renew(os.path.expanduser(agent.command[0]), speaker.renews)
        login = speaker.borrow()
    if login and login.until < time.time():
        text = f"the login of {agent.name} on this machine has ended: {speaker.login} again"
        raise ConfigError(text)
    return login


def _renew(command: str, arguments: Sequence[str]) -> None:
    """Start the CLI on the host, outside of any project, whose settings it might obey."""
    quiet = subprocess.DEVNULL
    with tempfile.TemporaryDirectory(prefix="cheeseless-login-") as empty:
        argv = [shutil.which(command) or command, *arguments]
        with suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(argv, cwd=empty, stdin=quiet, stdout=quiet, stderr=quiet, timeout=60)


def _make_way(mounts: Sequence[Mount], home: Path) -> None:
    """Remove what the agent may have put where something gets mounted in its HOME.

    bwrap creates missing mount points. It follows links while it does, even back out of the
    box (``~/.codex -> /oldroot/somewhere``), so nothing on the way may be one.
    """
    for mount in mounts:
        target, place = PurePosixPath(mount.target), home
        parts = target.relative_to(HOME).parts if target.is_relative_to(HOME) else ()
        for left, part in zip(range(len(parts), 0, -1), parts, strict=True):
            place /= part
            right = stat.S_ISREG if left == 1 and mount.source.is_file() else stat.S_ISDIR
            if os.path.lexists(place) and not right(place.lstat().st_mode):
                clear(place)


def _write_private(path: Path, data: bytes) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as handle:
        handle.write(data)


def main(directory: Path) -> int:
    """Run a prepared turn, once: a second runner for the same directory leaves at once."""
    begun = time.monotonic()
    with _lock(directory, 2.0) as ours:  # somebody who asks ``alive`` holds it for an instant
        if not ours or result(directory) is not None:
            _say("Nothing to do: this turn is already running, or over.")
            return 0
        progress, refused, words = Progress(), set[str](), list[str]()
        quiet, unexplained = _discreet(directory), False
        try:
            _on_signals(_end)
            reason, unexplained = _run(directory, progress, refused, words, quiet=quiet)
            _on_signals(signal.SIG_IGN)
        except Exception as exc:  # whatever went wrong, the result is where to look for it
            _on_signals(signal.SIG_IGN)
            reason = progress.error if progress.over else str(exc) or type(exc).__name__
        # From here on, people see it: in this terminal, in replies and in the journal.
        reason, session, text = map(clean, (reason, progress.session, progress.text.strip()))
        hosts = tuple(short(without(words, host)) for host in sorted(refused))
        seconds = round(time.monotonic() - begun, 1)
        outcome = TurnResult(
            not reason, reason, session, text, progress.cost, seconds, hosts, unexplained
        )
        _finish(directory, outcome)
    failed = "Failed" if quiet else f"Failed: {outcome.why}"
    _say(f"\n{failed if reason else 'Done'} ({seconds:g} s)")
    return 1 if reason else 0


class _Ended(Exception):
    """The turn ends now, whatever is going on. Not an OSError: those get ignored here and there."""


def _end(number: int, _frame: object) -> None:
    name = signal.Signals(number).name
    raise _Ended(OUT_OF_TIME if name == "SIGALRM" else f"it was stopped ({name})")


def _on_signals(action: Callable[[int, object], None] | signal.Handlers) -> None:
    for number in (signal.SIGALRM, signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        if signal.getsignal(number) is not signal.SIG_IGN:  # nohup means what it says
            signal.signal(number, action)


def _discreet(directory: Path) -> bool:
    """Is nothing of this turn to be shown? People may watch a test writer in a terminal. But an
    agent that starts a turn itself reads all that the command prints."""
    with suppress(AttributeError, OSError, ValueError):
        if sys.stdout.isatty():
            return False
    try:
        return bool(json.loads((directory / _TICKET).read_text())["private"])
    except (KeyError, OSError, ValueError):
        return True


def _run(
    directory: Path, progress: Progress, refused: set[str], words: list[str], *, quiet: bool
) -> tuple[str, bool]:
    """Run the agent. Returns why its turn failed, or "", and whether that is still a riddle."""
    data = json.loads((directory / _TICKET).read_text())
    mounts = tuple(Mount(Path(m["source"]), m["target"], m["mode"]) for m in data["mounts"])
    ticket = Ticket(**{**data, "mounts": mounts})
    if not (directory / _SECRETS).exists():
        return "its first runner was killed, or this machine went down", False
    secrets = json.loads((directory / _SECRETS).read_text())
    (directory / _SECRETS).unlink()
    os.environ.update(secrets["host"])
    words += secrets["words"]
    speaker, prompt = driver(ticket.driver), (directory / _PROMPT).read_bytes()
    _say(f"{ticket.title}\n")
    if quiet:
        _say("What happens in this turn is about hidden tests, so it is not shown here.")
    signal.setitimer(signal.ITIMER_REAL, ticket.timeout)
    with (directory / _ERRORS).open("w+b") as errors, open_egress(ticket.hosts) as egress:
        egress.refused = refused
        box = Box(mounts, secrets["box"], tuple(ticket.path))
        command = egress.wrap(ticket.argv)
        with Process(egress.attach(box), command, stderr=errors) as process:
            stdin, stdout = process.popen.stdin, process.popen.stdout
            assert stdin and stdout  # noqa: S101 - always piped
            threading.Thread(target=_feed, args=(stdin, prompt), daemon=True).start()
            cleaned = partial(without, words)
            _listen(stdout, speaker, progress, directory / TRANSCRIPT, cleaned, quiet=quiet)
            # Twice as much as is kept: half a key at the beginning would not be recognised.
            errors.seek(max(0, errors.seek(0, os.SEEK_END) - 2 * _REASON_LIMIT))
            complaint = errors.read()
            code = process.finish(err=complaint).code
    if progress.over:  # the CLI's own word counts more than how it exited
        return progress.error, False
    if code == 0 and not speaker.reports:
        return "", False
    how = f"it exited with status {code}" if code else "it exited without reporting a result"
    why = progress.error or without(words, complaint.decode(errors="replace")).strip()
    return (f"{how}: {why[-_REASON_LIMIT:]}", False) if why else (how, True)


def _listen(
    stdout: IO[bytes],
    speaker: Driver,
    progress: Progress,
    transcript: Path,
    cleaned: Callable[[str], str],
    *,
    quiet: bool,
) -> None:
    """Follow what the agent does until its output ends."""
    with transcript.open("a", encoding="utf-8", errors="replace") as record:
        for raw in iter(partial(stdout.readline, _LINE_LIMIT), b""):
            over = progress.over
            line = cleaned(raw.decode(errors="replace").rstrip("\r\n"))
            if shown := speaker.read(line, progress):
                record.write(f"{shown}\n")
                record.flush()
                if not quiet:
                    _say(shown)
            if progress.over and not over:
                signal.setitimer(signal.ITIMER_REAL, _LINGER_SECONDS)


def _feed(stdin: IO[bytes], prompt: bytes) -> None:
    """In a thread: an agent that does not read its prompt must not keep us from its output."""
    with suppress(OSError, ValueError), stdin:
        stdin.write(prompt)


def _say(text: str) -> None:
    """Show something to whoever watches. The turn goes on without them."""
    with suppress(OSError, ValueError):
        print(text, flush=True)


def _finish(directory: Path, outcome: TurnResult) -> None:
    for private in (directory / _SECRETS, directory / _ERRORS, *directory.glob(f"{_LOGIN}*")):
        private.unlink(missing_ok=True)
    fresh = directory / f"{_RESULT}.new"
    with fresh.open("w") as handle:
        json.dump(asdict(outcome), handle)
        handle.flush()
        os.fsync(handle.fileno())
    fresh.replace(directory / _RESULT)


@contextmanager
def _lock(directory: Path, patience: float) -> Iterator[bool]:
    """Try to become the only one in charge of this turn."""
    with (directory / _LOCK).open("a+") as handle:
        deadline = time.monotonic() + patience
        while not (ours := _flock(handle, fcntl.LOCK_EX)) and time.monotonic() < deadline:
            time.sleep(0.02)
        if ours:
            handle.truncate(0)
            handle.write(str(os.getpid()))
            handle.flush()
        yield ours


def _flock(handle: IO[str], kind: int) -> bool:
    try:
        fcntl.flock(handle, kind | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def result(directory: Path) -> TurnResult | None:
    """How the turn ended, or None while it has not."""
    try:
        data = json.loads((directory / _RESULT).read_text())
    except FileNotFoundError:
        return None
    return TurnResult(**{**data, "refused": tuple(data["refused"])})


def alive(directory: Path) -> bool:
    """Is the runner of this turn running? False before it starts as well."""
    try:
        with (directory / _LOCK).open() as handle:
            return not _flock(handle, fcntl.LOCK_SH)
    except FileNotFoundError:
        return False


def stop(directory: Path) -> None:
    """End the turn, or see to it that it never starts. Afterwards there is a result."""
    # Ask, then insist, then only wait: signal 0 does nothing.
    for number, patience in ((signal.SIGTERM, 0.0), (signal.SIGKILL, 10.0), (0, 5.0)):
        with _lock(directory, patience) as ours:
            if ours and result(directory) is None:
                _finish(directory, TurnResult(False, "it was stopped"))
            if ours:
                return
            with suppress(ValueError, ProcessLookupError):
                os.kill(int((directory / _LOCK).read_text()), number)


def activity(directory: Path) -> str:
    """The last thing the agent was seen doing, or ""."""
    path = directory / TRANSCRIPT
    lines = path.read_text("utf-8", "replace").splitlines() if path.exists() else []
    return lines[-1] if lines else ""
