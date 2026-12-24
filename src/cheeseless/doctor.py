"""Is this machine ready? One line for each thing that has to work, and how to fix it if not.

An agent is checked by the runner that also runs its turns, so what passes here works there.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from cheeseless import engines, skills, turn
from cheeseless.config import AgentConfig, Config, ConfigError, load, user_file
from cheeseless.contract import ContractError
from cheeseless.drivers import clean, driver, locate
from cheeseless.egress import PORT
from cheeseless.engines import EngineError
from cheeseless.project import Project, holds, private, state_home
from cheeseless.sandbox import (
    WORK,
    Box,
    Mount,
    SandboxError,
    find_bwrap,
    has_overlay,
    interpreter,
    run,
)
from cheeseless.state import REFERENCE
from cheeseless.suite import tools
from cheeseless.trees import GitError

_GIT = (2, 31)
_FREE_BYTES = 2 * 10**9
_RESTRICTED = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
_FIX = (
    "Ubuntu keeps programs without an AppArmor profile from making boxes. Add one:\n"
    r"printf 'abi <abi/4.0>,\ninclude <tunables/global>\n"
    r"profile bwrap {bwrap} flags=(unconfined) {{\n  userns,\n}}\n'"
    " | sudo tee /etc/apparmor.d/bwrap\n"
    "sudo systemctl reload apparmor"
)
# Asks the proxy inside the box for a connection to each host, and prints the ones it did not get.
_REACH = f"""
import socket, sys
for host in sys.argv[1:]:
    with socket.create_connection(("127.0.0.1", {PORT})) as link:
        link.sendall(f"CONNECT {{host}} HTTP/1.1\\r\\n\\r\\n".encode())
        if b" 200 " not in link.makefile("rb").readline():
            print(host)
"""


@dataclass(frozen=True, slots=True)
class Check:
    level: str  # "ok", "warn" or "FAIL"
    name: str
    text: str
    fix: str = ""


def main(start: Path) -> int:
    failed = False
    for check in examine(start):
        failed = failed or check.level == "FAIL"
        print(f"{check.level:<5} {check.name}: {clean(check.text)}", flush=True)
        if check.fix:
            print("\n".join(f"      {line}" for line in check.fix.splitlines()), flush=True)
    print("\nSomething has to be fixed first." if failed else "\nReady.")
    return 1 if failed else 0


def examine(start: Path) -> Iterator[Check]:
    yield from _boxes()
    yield _git()
    try:
        project = Project.find(start)
    except GitError:
        project = None
        yield Check("warn", "repository", f"{start} is not in one, so only this machine is checked")
    except SandboxError as exc:
        yield Check("FAIL", "places", str(exc))
        return
    yield _state(project)
    try:
        config = load(project.repo if project else start)
    except ConfigError as exc:
        yield Check("FAIL", "settings", str(exc))
        return
    yield Check("ok", "settings", str(user_file()) if user_file().exists() else "the defaults")
    yield _engine(config)
    used = {r: agent for r, agent in config.roles.items() if config.reference or r != REFERENCE}
    for role, agent in {agent.name: (role, agent) for role, agent in used.items()}.values():
        yield from _agent(role, agent, config)
    if project and project.contract_dir.is_dir():
        yield _contract(project, config)
    yield from _skills()


def _boxes() -> Iterator[Check]:
    fix = ""
    try:
        bwrap = Path(find_bwrap()).resolve()
        if _RESTRICTED.exists() and _RESTRICTED.read_text().strip() == "1":
            fix = _FIX.format(bwrap=bwrap)
        run(Box(cwd="/"), ["true"], timeout=30)
    except SandboxError as exc:
        yield Check("FAIL", "boxes", str(exc), fix)
        return
    version = _output(str(bwrap), "--version").removeprefix("bubblewrap ")
    yield Check("ok", "boxes", f"bubblewrap {version} starts them")
    if not has_overlay():
        text = "no overlays, so each run of a program copies the project first: correct, but slower"
        yield Check("warn", "boxes", text, "bubblewrap 0.11 or newer has them")
    if os.geteuid() == 0:
        text = "you are root, so whoever gets out of a box would be root as well"
        yield Check("warn", "boxes", text, "use cheeseless as an ordinary user")


def _git() -> Check:
    version = _output("git", "--version")
    found = re.search(r"(\d+)\.(\d+)", version)
    if found and (int(found[1]), int(found[2])) >= _GIT:
        return Check("ok", "git", version.removeprefix("git version "))
    return Check("FAIL", "git", version or "not found", f"install git {_GIT[0]}.{_GIT[1]} or newer")


def _output(*argv: str) -> str:
    try:
        return subprocess.run(argv, capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def _state(project: Project | None) -> Check:
    """Hidden tests live here, so it must not be where agents or commits can pick them up."""
    home = state_home()
    if project and holds(project.repo, home):
        fix = "point XDG_STATE_HOME somewhere else"
        return Check("FAIL", "state", f"{home} is inside the repository", fix)
    try:
        private(home)
        with tempfile.TemporaryFile(dir=home):
            free = shutil.disk_usage(home).free
    except SandboxError as exc:
        return Check("FAIL", "state", str(exc))
    except OSError as exc:
        return Check("FAIL", "state", f"cannot write to it: {exc}", "or set XDG_STATE_HOME")
    if above := [place for place in home.parents if _open_to_all(place)]:
        text = f"everybody on this machine may replace what is in {above[0]}, hidden tests included"
        fix = "take that right away, or point XDG_STATE_HOME to a directory of your own"
        return Check("warn", "state", text, fix)
    if free < _FREE_BYTES:
        text = f"{home} has {free / 10**6:.0f} MB left. Agents and runs work on copies of a project"
        return Check("warn", "state", text, "make room, or point XDG_STATE_HOME somewhere else")
    return Check("ok", "state", str(project.root if project else home))


def _open_to_all(place: Path) -> bool:
    """May everybody remove files of others there? In /tmp and its like they may not."""
    return place.stat().st_mode & (stat.S_IWOTH | stat.S_ISVTX) == stat.S_IWOTH


def _engine(config: Config) -> Check:
    name = config.engine.name
    try:
        engines.load(config.engine)
    except EngineError as exc:
        return Check("FAIL", "engine", str(exc))
    program = name if name in ("herdr", "tmux") else ""
    if name == "command":
        program = config.engine.options["command"][0].removeprefix("{command...}")
    if program and not shutil.which(program):
        fix = f'install it, or set engine = "process" in {user_file()}'
        return Check("FAIL", "engine", f"{program} is not on PATH", fix)
    return Check("ok", "engine", name)


def _agent(role: str, agent: AgentConfig, config: Config) -> Iterator[Check]:
    # A CLI of the operator's own may do anything when it is asked for its version.
    command = ("true",) if agent.driver == "command" else (agent.command[0], "--version")
    try:
        driver(agent.driver)
        locate(agent.command[0], (*agent.mounts, *config.sandbox.mounts))
        login = turn.credentials(role, agent)
        end = _probe(role, agent, config, login, *command)
    except ConfigError as exc:
        yield Check("FAIL", agent.name, str(exc))
        return
    if not end.ok:
        text = f"`{' '.join(command)}` fails in its box: {end.why}"
        yield Check("FAIL", agent.name, text, "`mounts` for this agent can add files it needs")
        return
    version = f"{end.text.splitlines()[0]}, " if end.text else ""
    yield Check("ok", agent.name, f"{version}starts in a box, with {login.origin}")
    python, _ = interpreter()
    away = _probe(role, agent, config, login, python, "-I", "-c", _REACH, *agent.hosts)
    if away.text or not away.ok:
        text = f"cannot reach {', '.join(away.text.split()) or 'its hosts'} from here"
        yield Check("warn", agent.name, text, "check the network, and `hosts` for this agent")


def _probe(
    role: str, agent: AgentConfig, config: Config, login: turn.Credentials, *command: str
) -> turn.TurnResult:
    """Run ``command`` as a turn of ``agent``: same runner, box, credentials and way out."""
    stand_in = replace(agent, driver="command", command=command, args=())
    with tempfile.TemporaryDirectory(prefix="cheeseless-doctor-") as tmp:
        place, work = Path(tmp) / "turn", Path(tmp) / "work"
        work.mkdir()
        runner = turn.prepare(
            place,
            role=role,
            title="doctor",
            agent=stand_in,
            session="",
            prompt="",
            mounts=[Mount(work, WORK)],
            settings=config.sandbox,
            home=Path(tmp) / "home",
            timeout=60,
            login=login,
        )
        done = subprocess.run(runner, capture_output=True, text=True)
        return turn.result(place) or turn.TurnResult(False, done.stderr.strip())


def _contract(project: Project, config: Config) -> Check:
    try:
        contract = project.contract()
        tools(contract, config.sandbox, contract.commands)
    except (ContractError, ConfigError, SandboxError) as exc:
        return Check("FAIL", "contract", str(exc))
    return Check("ok", "contract", f"task {contract.task}, {len(contract.ids)} criteria")


def _skills() -> Iterator[Check]:
    """Only old ones are worth a word: without any, an agent has the guide."""
    try:
        for agent in skills.outdated():
            text = f"those of {agent} are from another version of cheeseless"
            yield Check("warn", "skills", text, "update them with `cheeseless skills install`")
    except OSError as exc:
        yield Check("warn", "skills", f"cannot tell whether they are up to date: {exc}")
