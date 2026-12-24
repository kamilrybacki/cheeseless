"""The command line: what it prints, its exit codes, and the first start."""

from __future__ import annotations

import io
import json
import os
import pty
import re
import shlex
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from cheeseless import cli, config, contract, replies
from cheeseless.operator import Operator
from cheeseless.project import state_home
from cheeseless.state import CODER, REFERENCE, WRITER
from tests.e2e.world import CRITERIA, GOOD, SPEC, World, writes
from tests.test_operator import ready_to_lock, settle

GUIDE = Path(cli.__file__).with_name("guide.md").read_text()


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    world = World(tmp_path, monkeypatch)
    settle(world)
    monkeypatch.chdir(world.repo)
    yield world
    if world.project.task():
        Operator(world.repo).stop()


def test_exit_codes_tell_a_script_what_to_do(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["wait"]) == 1  # there is no task
    printed = capsys.readouterr()
    assert printed.out == "" and printed.err.startswith("cheeseless: There is no task yet.")
    ready_to_lock(world)
    assert cli.main(["status"]) == 3  # the operator is needed
    assert cli.main(["log"]) == 0
    assert cli.main(["approve", world.state.version, "--by", "Kamil"]) == 0
    assert "approved by Kamil" in capsys.readouterr().out
    assert cli.main(["status"]) == 0
    for wrong in (["steq"], ["tell", "nobody", "hi"], []):
        with pytest.raises(SystemExit) as ended:
            cli.main(wrong)
        assert ended.value.code == 2


def test_json_is_the_same_reply_as_data(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    ready_to_lock(world)
    cli.main(["status"])
    text = capsys.readouterr().out
    cli.main(["status", "--json"])
    assert replies.reply(json.loads(capsys.readouterr().out)).text + "\n" == text


def test_texts_can_come_from_files_and_from_stdin(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = world.root / "draft.md"
    spec.write_text("# slug, second draft\n")
    monkeypatch.setattr(sys, "stdin", io.StringIO(CRITERIA))
    assert cli.main(["contract", "--spec", str(spec), "--criteria", "-"]) == 0
    assert (world.repo / "acceptance/contract/spec.md").read_text() == "# slug, second draft\n"
    assert cli.main(["contract", "--spec", "nowhere.md"]) == 1
    world.task  # noqa: B018 - opens it
    monkeypatch.setattr(sys, "stdin", io.StringIO("two\nlines"))
    assert cli.main(["tell", CODER, "-"]) == 0
    assert world.state.mail(CODER)[0].text == "two\nlines"
    assert "nowhere.md" in capsys.readouterr().err


def test_a_pipe_that_closes_early_is_no_error(world: World) -> None:
    line = f"{shlex.quote(sys.executable)} -P -m cheeseless guide | head -1"
    done = subprocess.run(line, shell=True, capture_output=True, text=True)
    assert done.stdout.startswith("# Guide") and done.stderr == ""


def test_a_character_that_the_terminal_does_not_have(world: World) -> None:
    world.contract(criteria=CRITERIA.replace("id: sep", "id: żółw"))
    argv = [sys.executable, "-m", "cheeseless", "status"]
    env = {**os.environ, "PYTHONIOENCODING": "iso8859-1"}
    done = subprocess.run(argv, env=env, capture_output=True)
    assert done.returncode == 0 and b"?\xf3?w" in done.stdout


def test_help_lists_what_people_use(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    shown = capsys.readouterr().out
    assert "step" in shown and "doctor" in shown and "advance" not in shown


# -- the guide ---------------------------------------------------------------------------------


def test_every_command_that_a_text_names_exists() -> None:
    """An agent runs them as they stand."""
    source = Path(replies.__file__).read_text() + Path(cli.__file__).read_text()
    source += Path(replies.__file__).with_name("operator.py").read_text()
    source = re.sub(r'"\n\s*f?"', "", source).replace("{role}", CODER).replace("{number}", "7")
    named = set(re.findall(r"`cheeseless ([^`]+)`", GUIDE + source))
    assert len(named) > 15
    for words in map(shlex.split, named):
        words = [CODER if word in ("{}", "ROLE") else word for word in words]
        cli._parser().parse_args(words)


def test_the_guide_fits_on_a_page_and_its_example_is_a_contract() -> None:
    assert len(GUIDE.splitlines()) <= 90
    example = re.search(r"```yaml\n(.*?)```", GUIDE, re.DOTALL)
    assert example
    found = contract.parse(example[1], "a spec")
    assert found.build and found.env and any(c.regression for c in found.criteria)


# -- for a person ------------------------------------------------------------------------------


def test_run_without_a_terminal_stops_where_a_person_is_needed(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    world.happy()
    assert cli.main(["run"]) == 3
    assert "The tests are ready to be locked" in capsys.readouterr().out
    assert cli.main(["run", "--yes"]) == 0
    assert "branch cheeseless/slug was made" in capsys.readouterr().out


def test_run_asks_the_person_and_carries_on(world: World) -> None:
    ready_to_lock(world)
    world.play(WRITER, "answer('done')")
    world.play(CODER, writes("slug.py", GOOD))
    answers = {"Lock these tests?": ["n", "y"], "To the test writer:": ["Test tabs as well."]}
    child, terminal = pty.fork()
    if child == 0:
        os.execv(sys.executable, [sys.executable, "-P", "-m", "cheeseless", "run"])
    shown = ""
    try:
        while data := os.read(terminal, 4096):
            shown += data.decode()
            for question, replies_left in answers.items():
                if shown.rstrip().endswith((question, f"{question} [y/N]")) and replies_left:
                    os.write(terminal, f"{replies_left.pop(0)}\n".encode())
    except OSError:  # the child has closed its side
        pass
    assert os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 0, shown
    assert "Test tabs as well." in world.prompts(WRITER)[0]
    assert "branch cheeseless/slug was made" in shown


# -- the first start ---------------------------------------------------------------------------


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An operator without settings, and a PATH that a test fills with what is installed."""
    programs = tmp_path / "bin"
    programs.mkdir()
    git = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    (programs / "git").symlink_to(git)
    monkeypatch.setenv("PATH", str(programs))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
    return programs


def install(machine: Path, *names: str) -> None:
    for name in names:
        (machine / name).write_text("#!/bin/sh\n")
        (machine / name).chmod(0o755)


@pytest.mark.parametrize(
    ("installed", "roles", "engine"),
    [
        ((), ("claude", "claude", "claude"), "process"),
        (("codex",), ("codex", "codex", "codex"), "process"),
        (("claude", "codex", "herdr"), ("claude", "codex", "claude"), "herdr"),
    ],
)
def test_init_writes_settings_that_fit_the_machine(
    world: World, machine: Path, installed: tuple[str, ...], roles: tuple[str, ...], engine: str
) -> None:
    install(machine, *installed)
    assert cli.main(["init"]) == 0
    found = config.load(world.repo)
    assert tuple(found.roles[role].name for role in (WRITER, REFERENCE, CODER)) == roles
    assert found.engine.name == engine
    every_setting = re.sub(r"(?m)^# (?=[\w\[-]+( =|\]|\.))", "", config.user_file().read_text())
    config.user_file().write_text(every_setting.replace('model = "..."', 'model = "m"'))
    config.load(world.repo)  # what the comments suggest is accepted as well


def test_init_keeps_what_is_there_and_its_contract_cannot_start_by_accident(
    world: World, machine: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["init"])
    config.user_file().write_text("reference = false\n")
    world.git("clean", "-fdq", "acceptance")
    cli.main(["init"])
    assert config.user_file().read_text() == "reference = false\n"
    assert "Run `cheeseless guide` and follow it" in capsys.readouterr().out
    assert cli.main(["step"]) == 1
    assert "cannot be used yet" in capsys.readouterr().err
    filled = (world.repo / "acceptance/contract/criteria.yaml").read_text()
    filled = filled.replace("task: ", "task: slug").replace("id:", "id: join")
    world.contract(SPEC, filled.replace("description:", "description: joins words"))
    assert cli.main(["contract"]) == 0


def test_init_where_nothing_can_be_written(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(world.repo / "README.md"))
    assert cli.main(["init"]) == 1
    assert "cheeseless: cannot write" in capsys.readouterr().err


def test_init_outside_a_repository(
    tmp_path: Path,
    machine: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    assert cli.main(["init"]) == 0
    assert "not in a git repository" in capsys.readouterr().out and config.user_file().exists()


def test_init_where_no_task_can_be(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """It says why, and does not call every reason `not in a git repository`."""
    state_home().mkdir(parents=True)
    with monkeypatch.context() as patch:
        patch.setattr(os, "geteuid", lambda: 4242)
        assert cli.main(["init"]) == 0
    said = capsys.readouterr().out
    assert "skipped  the contract to fill in: " in said and "belongs to another user" in said
    assert "not in a git repository" not in said
