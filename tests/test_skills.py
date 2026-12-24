"""The skills: every agent can load them, what they say holds, and nobody's own files get lost."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from cheeseless import __version__, cli, config, contract, doctor, mcp, skills
from cheeseless.sandbox import Box, run
from cheeseless.state import CODER, REFERENCE, WRITER
from tests.e2e.world import World, writes
from tests.fake_model import FakeModel, Say

ROOT = Path(__file__).parents[1]
TEXTS = {
    str(p.relative_to(skills.SOURCE)): p.read_text() for p in sorted(skills.SOURCE.rglob("*.md"))
}
MARKET = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
FENCE = re.compile(r"^ *```(\w+)\n(.*?)^ *```$", re.DOTALL | re.MULTILINE)


def head(name: str) -> dict[str, Any]:
    """What an agent knows of a skill before it loads it."""
    return dict(yaml.safe_load(TEXTS[f"{name}/SKILL.md"].split("---\n")[1]))


# -- what is in them ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", skills.names())
def test_every_agent_can_load_it(name: str) -> None:
    """The limits are those of agentskills.io, and those of claude.ai where they are tighter."""
    known, body = head(name), TEXTS[f"{name}/SKILL.md"].split("---\n", 2)[2]
    portable = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
    assert known.keys() <= portable
    assert known["name"] == name and len(name) <= 64
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) and "claude" not in name
    assert 0 < len(known["description"]) <= 1024 and not set("<>") & set(known["description"])
    assert len(known.get("compatibility", "")) <= 500
    assert len(body.splitlines()) < 500
    assert not re.search(r"\$[\w{]|!`", body)  # Claude Code would put something else there


@pytest.mark.parametrize("name", skills.names())
def test_it_names_every_file_that_comes_with_it(name: str) -> None:
    """An agent reads what SKILL.md points to. It may not look for more, or follow more links."""
    text, folder = TEXTS[f"{name}/SKILL.md"], skills.SOURCE / name
    files = {str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file()} - {"SKILL.md"}
    assert set(re.findall(r"\]\((?!https:)([^)]+)\)", text)) == files
    ours = r"https://raw\.githubusercontent\.com/kamilrybacki/cheeseless/main/([\w./-]*\w)"
    assert all((ROOT / path).is_file() for path in re.findall(ours, text))


def commands(text: str) -> set[str]:
    """Everything in ``text`` that calls cheeseless, in a sentence or in a shell block."""
    scripts = "\n".join(block for kind, block in FENCE.findall(text) if kind == "sh")
    called = [shlex.split(line, comments=True) for line in scripts.splitlines()]
    called = [words[words.index("--") + 1 :] if "--" in words else words for words in called]
    called += map(shlex.split, re.findall(r"`(cheeseless\b[^`]*)`", FENCE.sub("", text)))
    return {shlex.join(words[1:]) for words in called if words[:1] == ["cheeseless"]}


OTHERS = ("README.md", "docs/skills.md", "src/cheeseless/skills.py", "src/cheeseless/doctor.py")


@pytest.mark.parametrize("name", [*TEXTS, *OTHERS])
def test_every_command_in_it_exists(name: str) -> None:
    text = TEXTS.get(name) or (ROOT / name).read_text()
    for command in filter(None, commands(text)):
        filled = {"ROLE": CODER, "AGENT": "codex", "N": "7"}
        cli._parser().parse_args([filled.get(word, word) for word in shlex.split(command)])


def test_the_skills_name_commands_and_tools_that_an_operator_needs() -> None:
    """The test above is worth nothing if it finds nothing."""
    entry, setup = (commands(TEXTS[f"{n}/SKILL.md"]) for n in ("cheeseless", "cheeseless-setup"))
    assert {"guide", "status", "doctor", "wait 3600", "log --hidden"} <= entry
    assert {"mcp", "init", "skills install", "skills remove", "log --turn N"} <= setup
    assert {"guide", "status", "step"} <= mcp.TOOLS.keys()


def test_the_settings_in_the_reference_on_toolchains_are_accepted(tmp_path: Path) -> None:
    text, file = TEXTS["cheeseless-setup/references/toolchains.md"], tmp_path / "config.toml"
    settings = [block for kind, block in FENCE.findall(text) if kind == "toml"]
    assert len(settings) > 4
    for block in settings:
        file.write_text(block if "[sandbox]" in block else f"[sandbox]\n{block}")
        found = config.load(tmp_path, user=file).sandbox
        assert found.mounts or found.path
    recipes = re.findall(r"`(build: .+?)`,\s`(run: .+?)`", text)
    assert len(recipes) > 4
    for build, start in recipes:
        rest = "task: app\ncriteria: [{id: starts, description: It starts.}]"
        contract.parse(f"{build}\n{start}\n{rest}", "a spec")


# -- the examples ------------------------------------------------------------------------------

EXAMPLES = [name for name, text in TEXTS.items() if "\n## criteria.yaml\n" in text]


def block(name: str, title: str) -> str:
    """The first block of code under a heading."""
    text = TEXTS[name]
    found = FENCE.search(text, text.index(f"\n## {title}\n"))
    assert found
    return found[2]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return World(tmp_path, monkeypatch)


@pytest.mark.parametrize("name", EXAMPLES)
def test_an_example_is_a_contract_that_works_here(
    world: World, name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(world.repo)
    files = {"--spec": "spec.md", "--criteria": "criteria.yaml"}
    for title in files.values():
        (world.root / title).write_text(block(name, title))
    given = [part for option, title in files.items() for part in (option, str(world.root / title))]
    assert cli.main(["contract", *given]) == 0
    said = capsys.readouterr().out
    assert "acceptance/contract is valid" in said and "not ready" not in said


BILLING = 'from decimal import ROUND_HALF_UP, Decimal\n\nCENT = Decimal("0.01")\n\n\n'
SPLIT_TESTS = """\
import pytest

CASES = {
    "adds-up": ["100.00 3 33.34 33.33 33.33", "50.00 6 8.34 8.34 8.33 8.33 8.33 8.33"],
    "larger-first": ["0.02 3 0.01 0.01 0.00", "7.01 2 3.51 3.50"],
    "refund": ["-100.00 3 -33.34 -33.33 -33.33", "-0.02 3 -0.01 -0.01 0.00"],
    "even": ["9.00 3 3.00 3.00 3.00", "5 1 5.00"],
}


@pytest.mark.parametrize(
    "case",
    [pytest.param(c, marks=pytest.mark.criterion(k)) for k, cases in CASES.items() for c in cases],
)
def test_parts(candidate, case):
    amount, people, *parts = case.split()
    assert candidate.run([amount, people]).stdout.split() == parts


@pytest.mark.criterion("nobody")
@pytest.mark.parametrize("people", ["0", "-2"])
def test_nobody(candidate, people):
    done = candidate.run(["10.00", people])
    assert (done.returncode, done.stdout) == (1, "") and done.stderr
"""
SPLIT = """\
def split(amount: Decimal, people: int) -> list[Decimal]:
    if people < 1:
        raise ValueError("there has to be at least one person")
    each, left = divmod(abs(int(amount / CENT)), people)
    sign = -1 if amount < 0 else 1
    return [sign * (each + (i < left)) * CENT for i in range(people)]
"""


def test_the_library_example_from_the_bug_to_the_branch(world: World) -> None:
    """What it says about the last commit is true: two criteria hold there, and three do not."""
    name = "cheeseless-contract/references/library-bug-fix.md"
    world.put("billing/split.py", BILLING + block(name, "What the project had"))
    world.put("billing/__main__.py", block(name, "What was committed before the task"))
    world.git("add", "billing")
    world.git("commit", "-q", "-m", "a command for split")
    world.contract(block(name, "spec.md"), block(name, "criteria.yaml"))
    world.play(WRITER, writes("acceptance/hidden/test_split.py", SPLIT_TESTS))
    for role in (REFERENCE, CODER):
        world.play(role, writes("billing/split.py", BILLING + SPLIT))
    world.finish()
    assert len(world.prompts(WRITER)) == 1  # neither the check nor the reference found a mistake
    # The spec leaves the message to the author, so its tests cannot look at the words.
    [crossed] = [e for e in world.task.journal.events() if e["type"] == "crosschecked"]
    assert crossed["blind"] == ["nobody"]
    changed = world.git("diff", "--name-only", "cheeseless/split-bill~1", "cheeseless/split-bill")
    assert changed == "billing/split.py"


def test_a_service_can_be_asked_in_the_box_it_runs_in() -> None:
    """The skill tells people to test an HTTP service like this."""
    program = """
import http.server, threading, urllib.request
service = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
threading.Thread(target=service.serve_forever, daemon=True).start()
print(urllib.request.urlopen(f"http://127.0.0.1:{service.server_port}/").status)
"""
    done = run(Box(cwd="/"), ["python3", "-c", program], timeout=30)
    assert done.out == b"200\n", done


# -- the command -------------------------------------------------------------------------------


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The empty home of somebody who has both agents."""
    programs = tmp_path / "bin"
    programs.mkdir()
    for agent in skills.PLACES:
        (programs / agent).write_text("#!/bin/sh\n")
        (programs / agent).chmod(0o755)
    monkeypatch.setenv("PATH", str(programs))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return tmp_path / "home"


Tell = Callable[..., str]


@pytest.fixture
def tell(home: Path, capsys: pytest.CaptureFixture[str]) -> Tell:
    """Run ``cheeseless skills`` with these arguments, and return what it prints."""

    def call(*args: str) -> str:
        assert cli.main(["skills", *args]) == 0
        return capsys.readouterr().out

    return call


def files(folder: Path) -> dict[str, bytes]:
    found = [path for path in folder.rglob("*") if path.is_file() and path.name != skills.RECORD]
    return {str(path.relative_to(folder)): path.read_bytes() for path in found}


OURS = files(skills.SOURCE)


def test_installing_once_and_again(home: Path, tell: Tell) -> None:
    said = tell("install")
    for folder in (home / ".claude/skills", home / ".agents/skills"):
        assert files(folder) == OURS
        assert all(f"written  {folder / name}\n" in said for name in skills.names())
    assert "codex mcp add cheeseless -- cheeseless mcp" in said
    before = {path: path.stat().st_mtime_ns for path in home.rglob("*")}
    said = tell("install")
    assert said.count("current ") == 2 * len(skills.names()) and "written" not in said
    assert {path: path.stat().st_mtime_ns for path in home.rglob("*")} == before


def test_only_agents_that_are_here_get_them(
    home: Path, tell: Tell, capsys: pytest.CaptureFixture[str]
) -> None:
    (home.parent / "bin" / "codex").unlink()
    assert "codex mcp add" not in tell("install")
    assert files(home) and not (home / ".agents").exists()
    (home.parent / "bin" / "claude").unlink()
    assert cli.main(["skills", "install"]) == 1
    assert "Say who the skills are for, with `--for claude`" in capsys.readouterr().err


def test_another_directory(
    home: Path, tell: Tell, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(home.parent)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home.parent / "elsewhere"))
    tell("install", "--for", "claude", "--for", "project/.claude/skills")
    assert files(home.parent / "elsewhere/skills") == OURS
    assert files(home.parent / "project/.claude/skills") == OURS
    assert not home.exists()
    assert cli.main(["skills", "install", "--for", "cursor"]) == 1
    assert "'cursor' is not an agent that cheeseless knows" in capsys.readouterr().err


def pretend_to_be_older(copy: Path, *more: str) -> None:
    """Make ``copy`` what another version of cheeseless would have written."""
    for name in ("SKILL.md", *more):
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        (copy / name).write_text(f"an older {name}")
    listed = json.loads((copy / skills.RECORD).read_text())
    listed |= {name: skills._digest(copy / name) for name in ("SKILL.md", *more)}
    (copy / skills.RECORD).write_text(json.dumps(listed))


def test_an_older_copy_is_replaced(home: Path, tell: Tell) -> None:
    tell("install", "--for", "claude")
    copy = home / ".claude/skills/cheeseless-review"
    pretend_to_be_older(copy, "references/given-up.md")
    (copy / "mine.md").write_text("my notes")
    assert "from another version of cheeseless (cheeseless-review)" in tell()
    assert f"updated  {copy}\n" in tell("install", "--for", "claude")
    assert files(copy) == files(skills.SOURCE / copy.name) | {"mine.md": b"my notes"}
    assert not (copy / "references").exists()


def test_what_somebody_changed_is_kept_until_they_say_otherwise(home: Path, tell: Tell) -> None:
    folder = home / ".claude/skills"
    (folder / "cheeseless-setup").mkdir(parents=True)
    (folder / "cheeseless-setup/SKILL.md").write_text("a skill of mine with the same name")
    said = tell("install", "--for", "claude")
    assert "kept" in said and files(folder / "cheeseless-setup").keys() == {"SKILL.md"}
    copy = folder / "cheeseless-contract"
    pretend_to_be_older(copy, "references/http-service.md")
    (copy / "SKILL.md").write_text("an older one, and my own line")
    before = files(copy)
    for action in ("install", "remove"):
        said = tell(action, "--for", "claude")
        assert f"kept     {copy}, because somebody has changed SKILL.md\n" in said
        assert "`--force`" in said and files(copy) == before
    assert "changed by somebody (cheeseless-contract, cheeseless-setup)" in tell()
    tell("install", "--for", "claude", "--force")
    assert files(folder) == OURS


def test_a_link_is_left_alone_and_what_it_leads_to_is_never_touched(home: Path, tell: Tell) -> None:
    mine = home / "dotfiles/cheeseless"
    shutil.copytree(skills.SOURCE / "cheeseless", mine)
    folder = home / ".claude/skills"
    folder.mkdir(parents=True)
    (folder / "cheeseless").symlink_to(mine)
    for action in ("install", "remove"):
        assert f"because it is a link to {mine}" in tell(action, "--for", "claude")
        assert (folder / "cheeseless").is_symlink()
    tell("install", "--for", "claude", "--force")
    assert not (folder / "cheeseless").is_symlink() and files(folder) == OURS
    shutil.rmtree(folder / "cheeseless")
    (folder / "cheeseless").symlink_to(mine)
    tell("remove", "--for", "claude", "--force")
    assert not list(folder.iterdir()) and files(mine) == files(skills.SOURCE / "cheeseless")


def test_removing_takes_what_was_installed_and_nothing_else(home: Path, tell: Tell) -> None:
    tell("install")
    (home / ".agents/skills/cheeseless/mine.md").write_text("my notes")
    (home / ".claude/skills/another").mkdir()
    assert "cheeseless, except for files that somebody added" in tell("remove")
    assert files(home) == {".agents/skills/cheeseless/mine.md": b"my notes"}
    assert [path.name for path in (home / ".claude/skills").iterdir()] == ["another"]
    assert tell("remove") == "There are none to remove.\n"


def test_a_list_that_came_with_a_project_cannot_reach_other_files(home: Path, tell: Tell) -> None:
    """It says which files are ours. ``remove`` deletes them, so it must not believe everything."""
    tell("install", "--for", "claude")
    victim, copy = home / "diary.txt", home / ".claude/skills/cheeseless"
    victim.write_text("dear diary")
    names = ("../../../diary.txt", str(victim), "references/../../../../diary.txt", "a\0b", "")
    (copy / skills.RECORD).write_text(json.dumps({n: skills._digest(victim) for n in names}))
    tell("install", "--for", "claude")
    tell("remove", "--force")
    assert victim.exists() and not copy.exists()
    for nonsense in ("[1, 2]", "{", "null", "[" * 100_000):
        tell("install", "--for", "claude")
        (copy / skills.RECORD).write_text(nonsense)
        assert f"current  {copy}\n" in tell("install", "--for", "claude")


def test_the_list_says_what_they_do_and_where_they_are(home: Path, tell: Tell) -> None:
    said = tell()
    assert all(f"{name} " in said and skills.about(name) in said for name in skills.names())
    assert f"claude, in {home}/.claude/skills: not installed\n" in said
    tell("install", "--for", "codex")
    said = tell()
    assert "/.claude/skills: not installed\n" in said and "/.agents/skills: installed\n" in said


def test_a_reader_that_leaves_early_does_not_stop_the_work(home: Path) -> None:
    start = f"{shlex.quote(sys.executable)} -uP -m cheeseless"
    line = f"{start} skills install --for claude --for codex | /usr/bin/head -1"
    done = subprocess.run(["/bin/sh", "-c", line], capture_output=True, text=True)
    assert done.stdout.startswith("written ") and done.stderr == ""
    assert files(home / ".claude/skills") == files(home / ".agents/skills") == OURS


def test_what_was_done_before_it_failed_is_told(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / ".agents").mkdir(parents=True)
    (home / ".agents/skills").write_text("a file")
    assert cli.main(["skills", "install"]) == 1
    printed = capsys.readouterr()
    assert printed.out.count("written ") == len(skills.names())
    assert "cannot install the skills: " in printed.err


def test_a_place_where_nothing_can_be_written(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home.write_text("a file")
    assert cli.main(["skills", "install"]) == 1
    assert "cheeseless: cannot install the skills: " in capsys.readouterr().err


def test_the_doctor_mentions_old_copies_and_only_those(
    home: Path, tell: Tell, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not list(doctor._skills())
    tell("install")
    (home / ".agents/skills/cheeseless/SKILL.md").write_text("mine")
    assert not list(doctor._skills())
    pretend_to_be_older(home / ".claude/skills/cheeseless")
    (found,) = doctor._skills()
    assert found.level == "warn" and "claude" in found.text and "skills install" in found.fix
    monkeypatch.setattr(skills, "_digest", lambda path: path.joinpath("x").read_bytes())
    (found,) = doctor._skills()  # a directory that cannot be read is no reason to fall over
    assert found.level == "warn" and "cannot tell" in found.text


# -- how they get to people --------------------------------------------------------------------


def test_the_wheel_has_them(tmp_path: Path) -> None:
    wheel = pytest.importorskip("hatchling.builders.wheel")
    (built,) = wheel.WheelBuilder(str(ROOT)).build(directory=str(tmp_path), versions=["standard"])
    with zipfile.ZipFile(built) as archive:
        inside = {name: archive.read(name) for name in archive.namelist() if "/skills/" in name}
    assert inside == {f"cheeseless/skills/{name}": data for name, data in OURS.items()}


def test_the_plugin_has_every_skill_and_the_server() -> None:
    """Codex wants each skill named, so a new one is easily forgotten here."""
    (plugin,) = MARKET["plugins"]
    source = ROOT / plugin["source"]
    assert source.resolve() == skills.SOURCE
    assert [Path(path).name for path in plugin["skills"]] == skills.names()
    assert all((source / path / "SKILL.md").is_file() for path in plugin["skills"])
    ((name, server),) = plugin["mcpServers"].items()
    assert name == MARKET["name"] == plugin["name"] == "cheeseless" == server["command"]
    cli._parser().parse_args(server["args"])


def test_the_plugin_does_not_hold_people_on_an_old_version() -> None:
    """Without a version, Claude Code goes by the commit, as ``uv tool upgrade`` does. Once there is
    one, nobody gets a changed skill before it changes, so it has to be the package's.
    """
    package = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    (plugin,) = MARKET["plugins"]
    assert {holder.get("version", package) for holder in (plugin, MARKET)} == {package}
    assert __version__ == package


# -- the real agents ---------------------------------------------------------------------------


@pytest.fixture
def real(tmp_path: Path) -> Callable[..., str]:
    """Run an installed CLI in an empty home, without any login or setting of this machine."""
    programs = tmp_path / "programs"
    programs.mkdir()
    ours = f"export PYTHONPATH={shlex.quote(str(skills.SOURCE.parents[1]))}"
    start = f'exec {shlex.quote(sys.executable)} -P -m cheeseless "$@"'
    (programs / "cheeseless").write_text(f"#!/bin/sh\n{ours}\n{start}\n")
    (programs / "cheeseless").chmod(0o755)
    env = {"HOME": str(tmp_path / "home"), "PATH": f"{programs}:{os.environ['PATH']}"}
    env |= {"TERM": "dumb", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    (tmp_path / "home" / ".codex").mkdir(parents=True)

    def call(*argv: str, **more: str) -> str:
        if shutil.which(argv[0]) is None:
            pytest.skip(f"{argv[0]} is not installed")
        done = subprocess.run(
            argv, env={**env, **more}, cwd=tmp_path, input="Hi.", capture_output=True, text=True
        )
        assert done.returncode == 0, f"{argv}\n{done.stdout}\n{done.stderr}"
        return done.stdout

    return call


def put_copies(tmp_path: Path, agent: str) -> None:
    folder = {"claude": ".claude/skills", "codex": ".agents/skills"}[agent]
    skills.main("install", [str(tmp_path / "home" / folder)], force=False)


def test_claude_finds_nothing_wrong_with_the_plugin(real: Callable[..., str]) -> None:
    assert "Validation passed" in real("claude", "plugin", "validate", "--strict", str(ROOT))


@pytest.mark.parametrize("way", ["copies", "plugin"])
def test_claude_offers_them_to_its_model(
    way: str, tmp_path: Path, real: Callable[..., str], tmp_path_factory: pytest.TempPathFactory
) -> None:
    if shutil.which("openssl") is None:
        pytest.skip("openssl is not installed")
    if way == "copies":
        put_copies(tmp_path, "claude")
    else:
        real("claude", "plugin", "install", "cheeseless", "--marketplace", str(ROOT))
    model = FakeModel(tmp_path_factory.mktemp("tls"))
    model.script(Say("Hello."))
    try:
        key = {"ANTHROPIC_API_KEY": "not-a-key", "NODE_EXTRA_CA_CERTS": str(model.ca)}
        real("claude", "-p", HTTPS_PROXY=model.proxy, **key)
    finally:
        model.close()
    prefix = "cheeseless:" if way == "plugin" else ""
    for name in skills.names():  # with the whole description, or it was too long
        said = json.dumps(f"- {prefix}{name}: {head(name)['description']}")[1:-1]
        assert said in model.requests[0].text
    if way == "plugin":
        assert "mcp__plugin_cheeseless_cheeseless__guide" in model.requests[0].text


@pytest.mark.parametrize("way", ["copies", "plugin"])
def test_codex_offers_them_to_its_model(way: str, tmp_path: Path, real: Callable[..., str]) -> None:
    if way == "copies":
        put_copies(tmp_path, "codex")
    else:
        real("codex", "plugin", "marketplace", "add", str(ROOT))
        real("codex", "plugin", "add", "cheeseless@cheeseless")
        assert "cheeseless" in real("codex", "mcp", "list")
    seen = real("codex", "debug", "prompt-input")
    prefix = "cheeseless:" if way == "plugin" else ""
    assert all(f"- {prefix}{name}: " in seen for name in skills.names())
