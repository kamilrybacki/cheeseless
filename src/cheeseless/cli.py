"""The command line: a thin layer over :class:`~cheeseless.operator.Operator`.

Exit codes: 0 fine or done, 1 error, 2 wrong usage, 3 the operator is needed.
"""

from __future__ import annotations

import argparse
import getpass
import io
import json
import os
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from cheeseless import __version__, ci, doctor, mcp, skills, turn
from cheeseless.config import BUILTIN, user_file
from cheeseless.contract import CRITERIA_FILE, SPEC_FILE
from cheeseless.operator import Operator, OperatorError, Reply, advance
from cheeseless.state import AGENTS, WRITER, Limits

_WAIT = 90.0  # the shell tools of most agents give up after 120 seconds
_NEEDED = 3


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    for stream in (sys.stdin, sys.stdout):  # not every terminal has every character
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")
    try:
        code = int(args.run(args))
        sys.stdout.flush()
        return code
    except OperatorError as exc:
        print(f"cheeseless: {exc}", file=sys.stderr)
    except BrokenPipeError:  # `| head` has seen enough; what is left goes nowhere
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except KeyboardInterrupt:  # ends this command; the work goes on
        pass
    return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cheeseless",
        description="Have programs written by agents that never see the acceptance tests.",
        epilog="New here? Run `cheeseless init`. An agent that drives it: `cheeseless guide`.",
    )
    parser.add_argument("--version", action="version", version=f"cheeseless {__version__}")
    commands = parser.add_subparsers(title="commands", metavar="COMMAND", required=True)
    data = argparse.ArgumentParser(add_help=False)
    data.add_argument("--json", action="store_true", help="print data instead of text")

    def add(name: str, run: Any, about: str = "", *parents: Any) -> argparse.ArgumentParser:
        """A command without ``about`` works, but is not listed: only cheeseless calls it."""
        extra: dict[str, Any] = {"help": about, "description": about} if about else {}
        command = commands.add_parser(name, parents=parents, **extra)
        command.set_defaults(run=run)
        return command

    add("init", _init, "write settings, and a contract to fill in")
    add("doctor", lambda _args: doctor.main(Path.cwd()), "check this machine and the settings")
    add("guide", _guide, "how to drive cheeseless, for the agent that does it")

    shelf = add("skills", _skills, "instructions for the agent you talk to: list or install them")
    shelf.add_argument("action", nargs="?", choices=("list", "install", "remove"), default="list")
    shelf.add_argument(
        "--for",
        dest="where",
        action="append",
        default=[],
        metavar="WHO",
        help="claude, codex or a directory (default: both agents, if they are here)",
    )
    shelf.add_argument("--force", action="store_true", help="also touch what somebody changed")

    contract = add("contract", _contract, "check the contract, or write it and check it", data)
    contract.add_argument("--spec", metavar="FILE", help="replace spec.md with FILE (- is stdin)")
    contract.add_argument("--criteria", metavar="FILE", help="replace criteria.yaml with FILE")

    add("status", _status, "where the task stands, and what to do next", data)

    step = add("step", _step, "start the next stage: one agent's turn and its checks", data)
    step.add_argument(
        "--wait", type=float, default=_WAIT, metavar="S", help="watch it for S seconds"
    )
    step.add_argument("--all", action="store_true", help="go on until the operator is needed")
    step.add_argument("--more", action="store_true", help="allow more turns after a limit")

    wait = add("wait", _wait, "watch the work that is going on", data)
    wait.add_argument("seconds", type=float, nargs="?", default=_WAIT, help="default: 90")

    tell = add("tell", _tell, "send a message to a role", data)
    tell.add_argument("role", choices=AGENTS)
    tell.add_argument("text", help="the message; - reads it from stdin")
    tell.add_argument("--force", action="store_true", help="send it even if it quotes hidden tests")

    approve = add("approve", _approve, "lock the tests, so that the coder can start", data)
    approve.add_argument(
        "tests", nargs="?", default="", metavar="ID", help="of the tests that were shown"
    )
    approve.add_argument("--by", default="", metavar="NAME", help="who approved them")

    assign = add("assign", _assign, "let another agent play a role", data)
    assign.add_argument("role", choices=AGENTS)
    assign.add_argument("agent", help="its name in the settings, e.g. codex")

    add("stop", _stop, "end the work that is going on; `step` continues it", data)

    log = add("log", _log, "what happened so far, or one turn in full", data)
    log.add_argument("-n", type=int, default=20, dest="last", metavar="N", help="last N lines")
    log.add_argument("--turn", type=int, default=0, metavar="N", help="turn N, as in (#N)")
    log.add_argument("--hidden", action="store_true", help="include what is about hidden tests")

    run = add("run", _run, "for a person: do all of it here, and ask when there is a question")
    run.set_defaults(json=False)
    run.add_argument("--yes", action="store_true", help="lock tests that pass every check")

    judge = add(
        "ci", lambda args: ci.main(Path.cwd(), args.commit), "judge a commit that has tests"
    )
    judge.add_argument("commit", nargs="?", default="HEAD")

    serve = add("mcp", lambda args: mcp.main(args.repo), "serve the same commands as MCP tools")
    serve.add_argument("--repo", type=Path, metavar="DIR", help="default: the current directory")

    add("turn", lambda args: turn.main(args.directory)).add_argument("directory", type=Path)
    worker = add("advance", _advance)
    worker.add_argument("--task", required=True)
    worker.add_argument("--lock", type=int, required=True)
    worker.add_argument("--all", action="store_true")
    worker.add_argument("--yes", action="store_true")
    return parser


# -- the operator's commands -------------------------------------------------------------------


def _here() -> Operator:
    return Operator(Path.cwd())


def _done(args: argparse.Namespace, reply: Reply) -> int:
    print(json.dumps(reply.data, ensure_ascii=False, indent=1) if args.json else reply.text)
    return 0


def _show(args: argparse.Namespace, reply: Reply) -> int:
    """For the commands that tell how things stand: the exit code says it too."""
    _done(args, reply)
    return _NEEDED if reply.data["state"] == "needs-operator" else 0


def _read(name: str | None) -> str:
    if not name:
        return ""
    try:
        return sys.stdin.read() if name == "-" else Path(name).read_text("utf-8", "replace")
    except OSError as exc:
        raise OperatorError(str(exc)) from exc


def _contract(args: argparse.Namespace) -> int:
    return _done(args, _here().contract(_read(args.spec), _read(args.criteria)))


def _status(args: argparse.Namespace) -> int:
    return _show(args, _here().status())


def _step(args: argparse.Namespace) -> int:
    return _show(args, _here().step(wait=args.wait, everything=args.all, more=args.more))


def _wait(args: argparse.Namespace) -> int:
    return _show(args, _here().wait(args.seconds))


def _tell(args: argparse.Namespace) -> int:
    text = sys.stdin.read() if args.text == "-" else args.text
    return _done(args, _here().tell(args.role, text, force=args.force))


def _approve(args: argparse.Namespace) -> int:
    return _show(args, _here().approve(args.tests, by=args.by or getpass.getuser()))


def _assign(args: argparse.Namespace) -> int:
    return _done(args, _here().assign(args.role, args.agent))


def _stop(args: argparse.Namespace) -> int:
    return _done(args, _here().stop())


def _log(args: argparse.Namespace) -> int:
    return _done(args, _here().log(last=args.last, turn=args.turn, hidden=args.hidden))


def _advance(args: argparse.Namespace) -> int:
    advance(Path.cwd(), args.task, args.lock, everything=args.all, approved=args.yes)
    return 0


def _skills(args: argparse.Namespace) -> int:
    return skills.main(args.action, args.where, force=args.force)


def _guide(_args: argparse.Namespace) -> int:
    print(Path(__file__).with_name("guide.md").read_text("utf-8"), end="")
    return 0


# -- for a person at a terminal ----------------------------------------------------------------


def _run(args: argparse.Namespace) -> int:
    operator = _here()
    try:
        while True:
            operator.step(wait=0, everything=True, approved=args.yes)
            for line in operator.follow():
                print(line, flush=True)
            reply = operator.wait(0)
            if not _decide(operator, reply.data["needs"] or {}):
                return _show(args, reply)
    except KeyboardInterrupt:
        print("\nThe work goes on. `cheeseless run` shows it again, `cheeseless stop` ends it.")
        return 0


def _decide(operator: Operator, needs: Mapping[str, str]) -> bool:
    """Ask the person here. True when that settled something, so the work can go on."""
    if needs.get("kind") not in ("approval", "answer") or not sys.stdin.isatty():
        return False
    print(f"\n{needs['text']}\n")
    if needs["kind"] == "approval":
        if input("Lock these tests? [y/N] ").strip().lower() in ("y", "yes"):
            operator.approve(needs["tests"], by=getpass.getuser())
            return True
        print("The test writer can change them. Say what has to change, or press Enter to leave.")
    if text := input("To the test writer: ").strip():
        operator.tell(WRITER, text)
    return bool(text)


# -- the first start ---------------------------------------------------------------------------

_SPEC = """\
<!-- What the program does, for readers who cannot ask you: arguments and input, output, exit
codes, errors, edge cases. Where two readings are possible, say which one is meant.
Replace all of this. -->
"""

_CRITERIA = """\
# How the program is started and what it is judged by. `cheeseless contract` checks this file,
# `cheeseless guide` explains it and has a complete example.
task:                     # a short name, e.g. csv-export
run: [python3, app.py]    # starts the program, from the top of the project
criteria:                 # one for each thing that can fail on its own
  - id:
    description:
"""

_NEXT = """
Next:
  cheeseless doctor           checks this machine, these settings and the agents' logins
  cheeseless skills install   tells the agents on this machine when and how to use cheeseless

The agents use the login that `claude` or `codex` has on this machine. If one of them works in
your terminal, there is nothing else to set up.

Then, in your project, tell the agent you talk to:
  Run `cheeseless guide` and follow it. I want ...

An MCP client gets the same commands as tools (claude mcp add cheeseless -- cheeseless mcp):
  {"mcpServers": {"cheeseless": {"command": "cheeseless", "args": ["mcp"]}}}

Prefer to do it yourself? Fill in acceptance/contract, then: cheeseless run"""


def _init(_args: argparse.Namespace) -> int:
    settings = user_file()
    _create(settings, {settings: _settings()})
    try:
        project = _here().project
        folder = project.contract_dir
    except OperatorError:
        print("skipped  the contract to fill in: this directory is not in a git repository")
    else:
        if why := project.misplaced():
            print(f"skipped  the contract to fill in: {why}")
        else:
            _create(folder, {folder / SPEC_FILE: _SPEC, folder / CRITERIA_FILE: _CRITERIA})
    print(_NEXT)
    return 0


def _create(place: Path, files: Mapping[Path, str]) -> None:
    """Write ``files``, unless there is something at ``place`` already."""
    try:
        if place.exists():
            print(f"kept     {place}")
            return
        for file, text in files.items():
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
        print(f"written  {place}")
    except OSError as exc:
        raise OperatorError(f"cannot write {place}: {exc.strerror}") from exc


def _settings() -> str:
    """The settings file: what fits this machine, and everything else as a comment."""
    found = [name for name in BUILTIN if shutil.which(name)]
    mark = "" if found else "# "
    coder = found[0] if found else next(iter(BUILTIN))
    other = found[-1] if found else coder
    herdr = shutil.which("herdr") is not None
    limits = Limits()
    return f"""\
# cheeseless settings. Everything is optional; a line behind "# " shows what it would look like.
# `cheeseless doctor` checks what is set here.

# Where agents' turns run: "process" (in the background), "herdr" or "tmux" (in panes you can
# watch), "command" (any launcher you have) or "manual" (you start each turn yourself).
{"" if herdr else "# "}engine = "herdr"

# A third agent writes a throwaway program from the spec alone, to try the tests on.
# reference = true

# Paths the coder may not change, besides acceptance/ and .github/.
# protected = ["deploy/"]

# Which agent plays which role. A reference with a different model than the test writer's
# catches more misreadings.
[roles]
{mark}test-writer = "{coder}"
{mark}reference = "{other}"
{mark}coder = "{coder}"

# Another way to start a known CLI, or (driver = "command") any CLI that reads a prompt on stdin.
# [agents.claude-fast]
# driver = "claude"
# model = "..."

# What boxes get on top of /usr: your project's own tools, and hosts that builds may reach.
# [sandbox]
# mounts = ["~/.local/share/uv"]
# build_hosts = ["pypi.org", "files.pythonhosted.org"]

# When a loop stops and asks you.
# [limits]
# writer_turns = {limits.writer_turns}
# reference_turns = {limits.reference_turns}
# coder_turns = {limits.coder_turns}
# turn_minutes = {limits.turn_minutes:g}
"""
