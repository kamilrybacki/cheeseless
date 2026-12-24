"""A small project, a contract and three scripted agents, wired to the real loop."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path
from textwrap import dedent
from typing import Any

from cheeseless import engines
from cheeseless import loop as loops
from cheeseless.config import BUILTIN, AgentConfig, Config, EngineConfig, SandboxConfig
from cheeseless.project import Project, Task
from cheeseless.state import AGENTS, CODER, REFERENCE, WRITER, Limits, State, Step

ACTOR = Path(__file__).with_name("actor.py")

SPEC = """\
# slug

`slug.py` reads one line from stdin and prints a slug: lower case, words joined with `-`.
With `--sep X` words are joined with X instead. An empty line prints `n/a`.
"""

CRITERIA = """\
task: slug
run: [python3, slug.py]
criteria:
  - id: join
    description: Words are lower-cased and joined with a dash.
  - id: sep
    description: --sep replaces the dash.
"""

TESTS = """\
import pytest

CANARY = "CANARY-7f3a-hidden"


@pytest.mark.criterion("join", hint="several words")
def test_two_words(candidate):
    assert candidate.run(stdin="Quiet Harbour\\n").stdout == "quiet-harbour\\n"


@pytest.mark.criterion("join")
def test_many_spaces(candidate):
    assert candidate.run(stdin="  Low   Tide Mark \\n").stdout == "low-tide-mark\\n"


@pytest.mark.criterion("join", hint="nothing to join")
def test_empty(candidate):
    assert candidate.run(stdin="\\n").stdout == "n/a\\n"


@pytest.mark.criterion("sep", hint="another separator")
def test_underscore(candidate):
    assert candidate.run(["--sep", "_"], stdin="Grey Seal\\n").stdout == "grey_seal\\n"


@pytest.mark.criterion("sep")
def test_long_separator(candidate):
    assert candidate.run(["--sep", "::"], stdin="Buoy Nine\\n").stdout == "buoy::nine\\n"
"""

GOOD = """\
import sys

args = sys.argv[1:]
sep = args[args.index("--sep") + 1] if "--sep" in args else "-"
print(sep.join(sys.stdin.readline().lower().split()) or "n/a")
"""

IGNORES_SEP = GOOD.replace('args[args.index("--sep") + 1] if "--sep" in args else "-"', '"-"')


def writes(path: str, text: str) -> str:
    """A scene that writes one file."""
    return f"write({path!r}, {text!r})\n"


class World:
    def __init__(self, root: Path, monkeypatch: Any) -> None:
        self.root = root
        # Nothing of the real user is visible, least of all a login that somebody pays for.
        monkeypatch.setenv("HOME", str(root / "operator"))
        places = ("CLAUDE_CONFIG_DIR", "CODEX_HOME")
        for name in (*places, *BUILTIN["claude"].env, *BUILTIN["codex"].env):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("XDG_STATE_HOME", str(root / "state"))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(root / "config"))
        monkeypatch.setattr(loops, "_POLL_SECONDS", 0.05)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Operator")
        self.git("config", "user.email", "operator@example.com")
        self.put("README.md", "# slug\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        self.contract()
        self.scenes = root / "scenes"
        for role in AGENTS:
            (self.scenes / role).mkdir(parents=True)
        self.limits: dict[str, Any] = {"review_after": 2, "turn_minutes": 1, "suite_minutes": 2}
        self.reference = True
        self.hosts: tuple[str, ...] = ()
        self.sandbox = SandboxConfig()  # the operator's own tools

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    def put(self, path: str, text: str) -> None:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def contract(self, spec: str = SPEC, criteria: str = CRITERIA) -> None:
        self.put("acceptance/contract/spec.md", spec)
        self.put("acceptance/contract/criteria.yaml", criteria)

    def play(self, role: str, *scenes: str) -> None:
        """What ``role`` does in its next turns, one Python source per turn."""
        folder = self.scenes / role
        for scene in scenes:
            number = len(list(folder.iterdir())) + 1
            (folder / f"{number}.py").write_text(dedent(scene))

    def happy(self) -> None:
        self.play(WRITER, writes("acceptance/hidden/test_slug.py", TESTS))
        self.play(REFERENCE, writes("slug.py", GOOD))
        self.play(CODER, writes("slug.py", GOOD))

    def config(self) -> Config:
        agents: Mapping[str, AgentConfig] = {
            role: AgentConfig(
                name=f"scripted-{role}",
                driver="command",
                command=("python3", str(ACTOR), str(self.scenes / role)),
                hosts=self.hosts,
                mounts=(str(ACTOR), str(self.scenes / role)),
            )
            for role in AGENTS
        }
        return Config(
            roles=agents,
            agents={agent.name: agent for agent in agents.values()},
            engine=EngineConfig("process"),
            sandbox=self.sandbox,
            limits=Limits(**self.limits),
            reference=self.reference,
        )

    @property
    def project(self) -> Project:
        return Project.find(self.repo)

    @property
    def task(self) -> Task:
        return self.project.task(latest=True) or self.project.open(reference=self.reference)

    @property
    def state(self) -> State:
        return self.task.state()

    def loop(self, *, auto_approve: bool = True) -> loops.Loop:
        config = self.config()
        engine = engines.load(config.engine)
        return loops.Loop(self.task, config, engine, auto_approve=auto_approve)

    def run(self, *, auto_approve: bool = True, one: bool = False) -> Step:
        return self.loop(auto_approve=auto_approve).run(one=one)

    def finish(self) -> None:
        """Run to the end, or say where it stopped and why."""
        step = self.run()
        turns = [event for event in self.task.journal.events() if event["type"] == "turn"]
        failed = [turn for turn in turns if not turn["ok"]]
        assert step.kind == "done", f"{step}\n{self.steps()}\nfailed turns: {failed}"

    def prompts(self, role: str) -> list[str]:
        folder = self.task.root / "home" / role / "prompts"
        files = sorted(folder.glob("*.md"), key=lambda p: int(p.stem)) if folder.is_dir() else []
        return [path.read_text() for path in files]

    def steps(self) -> list[str]:
        return [line["step"] for line in self.task.journal.lines()]
