"""ADR 0033: the operator pane runs the ADR 0017 challenge and nothing else.

The pane is a terminal that a host application owns. Its process has to be safe to hand to a
person and unsafe to hand to an agent: it takes no subject and no identity from its argv,
needs a real terminal on stdin and stdout that is also the controlling terminal, decides
once and exits, and never starts a host or an agent (so no agent can inherit its terminal).
The pty tests below drive the real CLI; the static tests pin the layer boundaries.
"""

from __future__ import annotations

import ast
import fcntl
import os
import pty
import re
import select
import subprocess  # noqa: S404 - the CLI runs behind a process boundary on purpose
import sys
import termios
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cheeseless.adapters.inbound.cli import main as cli
from cheeseless.adapters.inbound.cli import operator_pane
from cheeseless.adapters.inbound.cli.main import build_parser
from cheeseless.adapters.outbound.git.repository import GitRepository
from cheeseless.adapters.outbound.store.file_store import FileStore, store_root
from cheeseless.app.authoring import AuthorError
from tests.presence_fakes import Approving, Refusing
from tests.unit.app import test_presence_wiring as w

SRC = Path(__file__).resolve().parents[2] / "src" / "cheeseless"
CODE = re.compile(rb"type this code to confirm: ([A-Z0-9]+)\r?\n")
PIPED = b"ABCDEFGH\n" * 8
TIMEOUT = 120.0


class _World:
    """A toy repo whose lineage can take the one-time `--allow-auto` opt-in."""

    def __init__(self, toy_repo: Path, tmp: Path) -> None:
        self.state = tmp / "state"
        self.repo = GitRepository.discover(toy_repo)
        self.store = FileStore(store_root(self.repo.common_dir(), self.state))
        self.lineage = w._state(self.repo, self.store).lineage_id

    def opted_in(self) -> bool:
        return self.store.auto_freeze_enabled(self.lineage)

    def command(self, *argv: str) -> list[str]:
        return [sys.executable, "-m", "cheeseless", "--state-dir", str(self.state), *argv]


def _take_terminal() -> None:
    """In the child: lead a new session whose controlling terminal is stdout's pty."""
    os.setsid()
    fcntl.ioctl(1, termios.TIOCSCTTY, 0)


def _read_until(master: int, seen: bytearray, pattern: re.Pattern[bytes]) -> re.Match[bytes]:
    end = time.monotonic() + TIMEOUT
    while (match := pattern.search(seen)) is None:
        left = end - time.monotonic()
        assert left > 0, f"never shown: {bytes(seen)!r}"
        if select.select([master], [], [], left)[0]:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                chunk = b""
            assert chunk, f"the terminal closed first: {bytes(seen)!r}"
            seen += chunk
    return match


def _drain(master: int, seen: bytearray) -> None:
    while select.select([master], [], [], 1.0)[0]:
        try:
            chunk = os.read(master, 4096)
        except OSError:
            return
        if not chunk:
            return
        seen += chunk


def _run_on_pty(world: _World, argv: list[str], answer, *, stdin_is_pty: bool = True):
    """The CLI with a pty as controlling terminal, stdout and (optionally) stdin."""
    master, slave = pty.openpty()
    seen = bytearray()
    try:
        proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            world.command(*argv),
            stdin=slave if stdin_is_pty else subprocess.PIPE,
            stdout=slave,
            stderr=slave,
            cwd=world.repo.root,
            env=dict(os.environ),
            preexec_fn=_take_terminal,  # noqa: PLW1509 - must run in the child before exec
        )
        os.close(slave)
        try:
            if not stdin_is_pty:
                assert proc.stdin is not None
                proc.stdin.write(PIPED)
                proc.stdin.close()
            code = _read_until(master, seen, CODE).group(1) if answer else b""
            if answer:
                os.write(master, answer(code) + b"\n")
            _drain(master, seen)
            rc = proc.wait(timeout=TIMEOUT)
            _drain(master, seen)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
    finally:
        os.close(master)
    return rc, seen.decode(errors="replace")


# --- 1. the process needs a real terminal and refuses everything else -------------------


def test_piped_stdin_and_stdout_without_a_terminal_is_refused(toy_repo, tmp_path):
    world = _World(toy_repo, tmp_path)
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        world.command("operator-pane", "allow-auto"),
        input=PIPED,
        capture_output=True,
        cwd=world.repo.root,
        env=dict(os.environ),
        start_new_session=True,
        timeout=TIMEOUT,
        check=False,
    )
    out = (done.stdout + done.stderr).decode(errors="replace")
    assert done.returncode == 2, out
    assert "operator-pane refused" in out, out
    assert "Traceback" not in out
    assert not world.opted_in()


def test_a_terminal_on_stdout_only_is_refused_because_stdin_is_a_pipe(toy_repo, tmp_path):
    world = _World(toy_repo, tmp_path)
    rc, seen = _run_on_pty(world, ["operator-pane", "allow-auto"], None, stdin_is_pty=False)
    assert rc == 2, seen
    assert "operator-pane refused" in seen
    assert not world.opted_in()


def test_the_whole_pane_on_a_real_terminal_lets_the_shown_code_through(toy_repo, tmp_path):
    world = _World(toy_repo, tmp_path)
    rc, seen = _run_on_pty(world, ["operator-pane", "allow-auto"], lambda code: code)
    assert rc == 0, seen
    assert world.opted_in(), seen


def test_a_wrong_code_on_a_real_terminal_is_refused(toy_repo, tmp_path):
    world = _World(toy_repo, tmp_path)
    rc, seen = _run_on_pty(world, ["operator-pane", "allow-auto"], lambda c: c[::-1] + b"X")
    assert rc == 1, seen
    assert not world.opted_in()


# --- 2. the argv carries no subject, no identity and no way past the challenge ----------


def _all_options(parser) -> set[str]:
    found = set(parser._option_string_actions)
    for action in parser._actions:
        choices = getattr(action, "choices", None)
        for child in choices.values() if isinstance(choices, dict) else ():
            if hasattr(child, "_option_string_actions"):
                found |= _all_options(child)
    return found


def _pane_parsers():
    top = build_parser()
    (sub,) = [a for a in top._actions if isinstance(getattr(a, "choices", None), dict)]
    pane = sub.choices["operator-pane"]
    (inner,) = [a for a in pane._actions if isinstance(getattr(a, "choices", None), dict)]
    return pane, inner.choices


def test_the_pane_commands_take_no_option_that_names_a_subject_or_an_identity():
    pane, commands = _pane_parsers()
    assert set(commands) == {"approve", "allow-auto"}
    allowed = {"-h", "--help"}
    for parser in (pane, *commands.values()):
        assert set(parser._option_string_actions) <= allowed, parser.prog
        assert [a for a in parser._actions if not a.option_strings and not a.choices] == []


def test_a_subject_or_actor_on_the_argv_is_rejected_by_the_parser(capsys):
    parser = build_parser()
    for argv in (
        ["operator-pane", "approve", "p" * 64],
        ["operator-pane", "approve", "--as", "agent"],
        ["operator-pane", "approve", "--approve", "p" * 64],
        ["operator-pane", "approve", "--no-reference"],
        ["operator-pane", "allow-auto", "--json"],
    ):
        with pytest.raises(SystemExit) as caught:
            parser.parse_args(argv)
        assert caught.value.code == 2, argv
    capsys.readouterr()


# --- 3. in process: the pane derives the subject and types the actor itself ------------


def _ctx(presence):
    repo = SimpleNamespace(head_commit=lambda: "a" * 40)
    return cli.Context(
        repo=repo,
        runner=object(),
        sandbox=object(),
        store=object(),
        author_sandbox=object(),
        presence=presence,
    )


def test_approve_uses_the_proposal_of_the_head_and_the_typed_actor(monkeypatch):
    seen: dict[str, object] = {}

    def fake(repo, sandbox, author_sandbox, store, pid, **kw):
        seen.update(pid=pid, **kw)
        return SimpleNamespace(task_id="t" * 64)

    proof = Approving()
    monkeypatch.setattr(operator_pane, "require_operator_terminal", lambda: None)
    monkeypatch.setattr(operator_pane, "ask_actor", lambda: "alice")
    monkeypatch.setattr(cli, "proposal_id_for", lambda repo, head, baseline, limits: "p" * 64)
    monkeypatch.setattr(cli, "approve_freeze", fake)
    assert cli.main(["operator-pane", "approve"], context=_ctx(proof)) == 0
    assert seen.pop("pid") == "p" * 64
    assert seen.pop("presence") is proof
    seen.pop("limits")
    assert seen == {"actor": "alice", "no_reference": False, "reason": ""}


def test_approve_cannot_waive_the_crosscheck_from_the_pane(monkeypatch):
    seen: dict[str, object] = {}

    def fake(*args, **kw):
        seen.update(kw)
        return SimpleNamespace(task_id="t" * 64)

    monkeypatch.setattr(operator_pane, "require_operator_terminal", lambda: None)
    monkeypatch.setattr(operator_pane, "ask_actor", lambda: "alice")
    monkeypatch.setattr(cli, "proposal_id_for", lambda repo, head, baseline, limits: "p" * 64)
    monkeypatch.setattr(cli, "approve_freeze", fake)
    cli.main(["operator-pane", "approve"], context=_ctx(Approving()))
    assert seen["no_reference"] is False and seen["reason"] == ""


def test_a_refused_terminal_asks_nothing_and_decides_nothing(monkeypatch, capsys):
    def explode(*a, **k):  # pragma: no cover - must not run
        raise AssertionError("the pane went on after the terminal check refused")

    def refuse():
        raise operator_pane.OperatorPaneRefused("no terminal")

    monkeypatch.setattr(operator_pane, "require_operator_terminal", refuse)
    monkeypatch.setattr(cli, "approve_freeze", explode)
    monkeypatch.setattr(cli, "configure_auto_freeze", explode)
    proof = Refusing()
    for command in ("approve", "allow-auto"):
        assert cli.main(["operator-pane", command], context=_ctx(proof)) == 2
    assert proof.asked == []
    assert "operator-pane refused: no terminal" in capsys.readouterr().err


def test_a_presence_refusal_ends_the_pane_with_a_refusal(monkeypatch, capsys):
    def refused(*a, **k):
        raise AuthorError("presence_refused", "presence confirmation refused: wrong code")

    monkeypatch.setattr(operator_pane, "require_operator_terminal", lambda: None)
    monkeypatch.setattr(operator_pane, "ask_actor", lambda: "alice")
    monkeypatch.setattr(cli, "proposal_id_for", lambda repo, head, baseline, limits: "p" * 64)
    monkeypatch.setattr(cli, "approve_freeze", refused)
    assert cli.main(["operator-pane", "approve"], context=_ctx(Refusing())) == 1
    assert "refused" in capsys.readouterr().out


# --- 4. the actor is a name, not a payload ---------------------------------------------


@pytest.mark.parametrize("typed", ["", "  ", "a b", "x" * 65, "a\x1b[2J", "bad/name", "a\nb"])
def test_an_actor_that_is_not_a_plain_name_is_refused(typed):
    with pytest.raises(operator_pane.OperatorPaneRefused):
        operator_pane.ask_actor(lambda _prompt: typed)


@pytest.mark.parametrize("typed", ["alice", "kamil.r", "ops-1", "me@host_1"])
def test_a_plain_name_is_accepted(typed):
    assert operator_pane.ask_actor(lambda _prompt: typed) == typed


def test_end_of_input_while_typing_the_actor_is_a_refusal():
    def eof(_prompt):
        raise EOFError

    with pytest.raises(operator_pane.OperatorPaneRefused):
        operator_pane.ask_actor(eof)


# --- 5. layering: the pane starts nothing and agents never reach it --------------------

_FORBIDDEN_FOR_PANE = (
    "cheeseless.bootstrap_dev",
    "cheeseless.bootstrap_reference",
    "cheeseless.host_session",
    "cheeseless.adapters.outbound.pane",
    "cheeseless.adapters.outbound.sandbox",
    "cheeseless.adapters.outbound.launchers",
    "cheeseless.app.launching",
    "subprocess",
    "pty",
    "socket",
)


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def test_the_pane_module_imports_nothing_that_could_start_an_agent():
    path = SRC / "adapters" / "inbound" / "cli" / "operator_pane.py"
    imported = _imports(path)
    for name in imported:
        for banned in _FORBIDDEN_FOR_PANE:
            assert name != banned and not name.startswith(banned + "."), (name, banned)


def test_agent_facing_adapters_never_import_the_pane():
    for adapter in ("mcp", "uds"):
        for path in (SRC / "adapters" / "inbound" / adapter).rglob("*.py"):
            for name in _imports(path):
                assert "operator_pane" not in name, (path, name)


def test_the_pane_command_is_never_a_launcher_or_agent_argv():
    """The words `operator-pane` appear in src only where the command is defined and run."""
    hits = {
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if "operator-pane" in path.read_text()
    }
    assert hits <= {"adapters/inbound/cli/main.py", "adapters/inbound/cli/operator_pane.py"}, hits


# --- 5. review findings (ADR 0033 review): split terminals, foreground job, approve -----------


def test_stdin_and_stdout_on_different_terminals_are_refused(toy_repo, tmp_path):
    """The prompt must be shown where the operator types: two ptys are not one terminal."""
    world = _World(toy_repo, tmp_path)
    out_master, out_slave = pty.openpty()
    in_master, in_slave = pty.openpty()
    try:
        proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            world.command("operator-pane", "allow-auto"),
            stdin=in_slave,
            stdout=out_slave,
            stderr=out_slave,
            cwd=world.repo.root,
            env=dict(os.environ),
            preexec_fn=_take_terminal,  # noqa: PLW1509 - must run in the child before exec
        )
        os.close(in_slave)
        os.close(out_slave)
        rc = proc.wait(timeout=TIMEOUT)
        seen = bytearray()
        _drain(out_master, seen)
    finally:
        os.close(out_master)
        os.close(in_master)
    assert rc == 2, bytes(seen)
    assert b"operator-pane refused" in seen
    assert not world.opted_in()


def test_a_pane_that_is_not_the_foreground_job_is_refused(monkeypatch):
    monkeypatch.setattr(operator_pane.os, "isatty", lambda fd: True)
    monkeypatch.setattr(operator_pane.os, "ttyname", lambda fd: "/dev/pts/9")
    monkeypatch.setattr(operator_pane.os, "getpgrp", lambda: 100)
    monkeypatch.setattr(operator_pane.os, "tcgetpgrp", lambda fd: 200)
    with pytest.raises(operator_pane.OperatorPaneRefused, match="foreground"):
        operator_pane.require_operator_terminal()


def test_a_terminal_that_is_not_the_controlling_one_is_refused(monkeypatch):
    def enotty(fd):
        raise OSError(25, "not a controlling terminal")

    monkeypatch.setattr(operator_pane.os, "isatty", lambda fd: True)
    monkeypatch.setattr(operator_pane.os, "ttyname", lambda fd: "/dev/pts/9")
    monkeypatch.setattr(operator_pane.os, "tcgetpgrp", enotty)
    with pytest.raises(operator_pane.OperatorPaneRefused, match="controlling terminal"):
        operator_pane.require_operator_terminal()


def test_approve_on_a_real_terminal_without_a_proposal_asks_no_code_and_decides_nothing(
    toy_repo, tmp_path
):
    """The whole CLI path of `approve` up to the typed name; no proposal means no challenge."""
    world = _World(toy_repo, tmp_path)
    master, slave = pty.openpty()
    seen = bytearray()
    try:
        proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            world.command("operator-pane", "approve"),
            stdin=slave,
            stdout=slave,
            stderr=slave,
            cwd=world.repo.root,
            env=dict(os.environ),
            preexec_fn=_take_terminal,  # noqa: PLW1509 - must run in the child before exec
        )
        os.close(slave)
        try:
            _drain(master, seen)
            if proc.poll() is None:
                os.write(master, b"alice\n")
            _drain(master, seen)
            rc = proc.wait(timeout=TIMEOUT)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
    finally:
        os.close(master)
    assert rc != 0, bytes(seen)
    assert CODE.search(seen) is None
    assert not world.opted_in()
