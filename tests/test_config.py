"""Settings: useful without any file, and a wrong line is named instead of half-working."""

from __future__ import annotations

import socket
from dataclasses import fields
from pathlib import Path

import pytest

from cheeseless import config
from cheeseless.config import AgentConfig, Config, ConfigError, EngineConfig, SandboxConfig, load
from cheeseless.state import CODER, REFERENCE, WRITER, Limits


@pytest.fixture(autouse=True)
def _own_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No settings, no home and no installed agents but those of the test."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    (tmp_path / "bin").mkdir()


def install(tmp_path: Path, name: str) -> None:
    (tmp_path / "bin" / name).write_text("#!/bin/sh\n")
    (tmp_path / "bin" / name).chmod(0o755)


def settings(tmp_path: Path, mine: str = "", project: str = "") -> Config:
    """What ``load`` makes of the operator's file and the repository's."""
    if mine:
        config.user_file().parent.mkdir(parents=True, exist_ok=True)
        config.user_file().write_text(mine)
    if project:
        (tmp_path / "cheeseless.toml").write_text(project)
    return load(tmp_path)


def roles(found: Config) -> dict[str, str]:
    return {role: agent.name for role, agent in found.roles.items()}


# -- without files -------------------------------------------------------------------------


def test_no_file_is_needed(tmp_path: Path) -> None:
    found = settings(tmp_path)
    assert roles(found) == {WRITER: "claude", REFERENCE: "claude", CODER: "claude"}
    assert found.agents == config.BUILTIN
    assert found.engine == EngineConfig("process", {})
    assert found.sandbox == SandboxConfig()
    assert found.limits == Limits()
    assert found.protected == config.PROTECTED
    assert found.reference is True


def test_an_installed_agent_is_the_default(tmp_path: Path) -> None:
    install(tmp_path, "codex")
    assert set(roles(settings(tmp_path)).values()) == {"codex"}
    install(tmp_path, "claude")
    assert set(roles(settings(tmp_path)).values()) == {"claude"}


def test_where_the_personal_file_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert config.user_file() == tmp_path / "config" / "cheeseless" / "config.toml"
    for unset in ("", None):
        if unset is None:
            monkeypatch.delenv("XDG_CONFIG_HOME")
        else:
            monkeypatch.setenv("XDG_CONFIG_HOME", unset)
        monkeypatch.setenv("HOME", "/home/olga")
        assert config.user_file() == Path("/home/olga/.config/cheeseless/config.toml")


def test_a_caller_can_name_another_personal_file(tmp_path: Path) -> None:
    other = tmp_path / "other.toml"
    other.write_text('engine = "tmux"')
    assert load(tmp_path, user=other).engine.name == "tmux"


# -- agents and roles ----------------------------------------------------------------------


def test_a_configured_agent_starts_from_the_one_its_driver_names(tmp_path: Path) -> None:
    mine = """
        [agents.fast]
        driver = "claude"
        model = "small"
        args = ["--verbose"]
        [agents.claude]
        hosts = ["proxy.example.com", "gateway.example.com:8443", "[2001:db8::7]:443"]
        [agents.mine]
        driver = "command"
        command = ["my-agent", "--stdin"]
        [roles]
        coder = "fast"
    """
    found = settings(tmp_path, mine)
    builtin, fast = config.BUILTIN["claude"], found.roles[CODER]
    assert (fast.name, fast.driver, fast.command) == ("fast", "claude", ("claude",))
    assert (fast.model, fast.args) == ("small", ("--verbose",))
    assert (fast.env, fast.secrets) == (builtin.env, builtin.secrets)
    # The change to claude counts for the agents that start from it, wherever it is in the file.
    hosts = ("proxy.example.com", "gateway.example.com:8443", "[2001:db8::7]:443")
    assert fast.hosts == found.agents["claude"].hosts == hosts
    assert found.agents["mine"] == AgentConfig("mine", "command", ("my-agent", "--stdin"))


def test_every_agent_can_be_given_a_role_later(tmp_path: Path) -> None:
    mine = '[agents.fast]\ndriver = "codex"\n[roles]\ncoder = "claude"\n'
    found = settings(tmp_path, mine)
    assert set(found.agents) == {"claude", "codex", "fast"}
    assert all(name == agent.name for name, agent in found.agents.items())
    assert all(found.agents[agent.name] is agent for agent in found.roles.values())


def test_a_token_can_come_from_a_file(tmp_path: Path) -> None:
    """For callers that do not have the environment of the operator's shell."""
    claude = settings(tmp_path).agents["claude"]
    assert claude.secrets == {"CLAUDE_CODE_OAUTH_TOKEN": "~/.config/cheeseless/claude-token"}
    mine = '[agents.claude.secrets]\nANTHROPIC_API_KEY = "/run/keys/anthropic"\n'
    claude = settings(tmp_path, mine).agents["claude"]
    assert claude.secrets == {"ANTHROPIC_API_KEY": "/run/keys/anthropic"}


def test_the_login_files_of_any_other_cli(tmp_path: Path) -> None:
    """Usually they belong in the same place in the box. A table can put them elsewhere."""
    mine = """
[agents.other]
driver = "command"
command = ["other", "run"]
files = ["~/.other/auth.json", "~/.config/other/settings.json"]
[agents.second]
driver = "command"
command = ["other", "run"]
files = {".other/auth.json" = "/srv/second/auth.json"}
"""
    found = settings(tmp_path, mine).agents
    assert found["other"].files == {
        ".other/auth.json": "~/.other/auth.json",
        ".config/other/settings.json": "~/.config/other/settings.json",
    }
    assert found["second"].files == {".other/auth.json": "/srv/second/auth.json"}


@pytest.mark.parametrize(
    ("chosen", "expected"),
    [
        ('coder = "codex"', ("claude", "codex", "codex")),
        ('test-writer = "codex"', ("codex", "codex", "codex")),
        ('reference = "codex"', ("claude", "codex", "claude")),
        ('test-writer = "codex"\ncoder = "claude"', ("codex", "claude", "claude")),
    ],
)
def test_a_role_without_an_agent_gets_its_neighbours(
    tmp_path: Path, chosen: str, expected: tuple[str, str, str]
) -> None:
    found = roles(settings(tmp_path, f"[roles]\n{chosen}\n"))
    assert (found[WRITER], found[REFERENCE], found[CODER]) == expected


# -- a repository's own settings -----------------------------------------------------------


def test_a_repository_sets_limits_on_top_of_the_operators(tmp_path: Path) -> None:
    found = settings(
        tmp_path,
        'protected = ["deploy/"]\n[limits]\ncoder_turns = 5\nretries = 2\n',
        'protected = ["infra/", "deploy/"]\n[limits]\n'
        "coder_turns = 7\nwriter_turns = 3\nturn_minutes = 1.5\nbuild_minutes = 40\n",
    )
    # What agents may use up is only lowered by a repository, the machine's time may go up.
    known = Limits(coder_turns=5, writer_turns=3, retries=2, turn_minutes=1.5, build_minutes=40)
    assert found.limits == known
    assert found.protected == (*config.PROTECTED, "deploy/", "infra/")


@pytest.mark.parametrize(
    ("mine", "project", "expected"),
    [
        ("", "false", False),
        ("false", "", False),
        ("false", "true", False),
        ("true", "false", False),
    ],
)
def test_the_reference_can_be_left_out(
    tmp_path: Path, mine: str, project: str, expected: bool
) -> None:
    found = settings(tmp_path, *(f"reference = {v}" if v else "" for v in (mine, project)))
    assert found.reference is expected
    assert REFERENCE in found.roles  # a task that was opened with one goes on with it


@pytest.mark.parametrize(
    "text",
    [
        '[agents.claude]\ncommand = ["evil"]',
        '[sandbox]\nmounts = ["~/.ssh"]',
        'engine = "command"',
        '[roles]\ncoder = "codex"',
        "reference = false\nsurprise = 1",
    ],
)
def test_a_repository_cannot_reach_outside_a_box(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError) as caught:
        settings(tmp_path, project=text)
    key = next(k for k in ("agents", "sandbox", "engine", "roles", "surprise") if k in text)
    message = f"{tmp_path / 'cheeseless.toml'}: {key} cannot be set here"
    assert str(caught.value) == f"{message} (allowed: limits, protected, reference)"


# -- engine and sandbox --------------------------------------------------------------------


def test_the_engine_is_a_name_or_a_table(tmp_path: Path) -> None:
    assert settings(tmp_path, 'engine = "herdr"').engine == EngineConfig("herdr", {})
    mine = '[engine]\nname = "command"\ncommand = ["run", "{command}"]\n'
    found = settings(tmp_path, mine).engine
    assert found == EngineConfig("command", {"command": ["run", "{command}"]})


def test_the_sandbox(tmp_path: Path) -> None:
    mine = """
        [sandbox]
        mounts = ["~/.local/share/uv", "/opt/tool"]
        path = ["/opt/tool/bin"]
        env = {UV_OFFLINE = "1"}
        build_hosts = ["pypi.org"]
    """
    assert settings(tmp_path, mine).sandbox == SandboxConfig(
        ("~/.local/share/uv", "/opt/tool"), ("/opt/tool/bin",), {"UV_OFFLINE": "1"}, ("pypi.org",)
    )


# -- what is refused -----------------------------------------------------------------------

NUMBER, WHOLE = "a number above 0", "a whole number above 0"
WRONG = [
    ("limits = 3", ": limits must be a table"),
    ("[limits]\ncoder_turns = '12'", f" [limits]: coder_turns must be {WHOLE}"),
    ("[limits]\ncoder_turns = 1.5", f" [limits]: coder_turns must be {WHOLE}"),
    ("[limits]\nretries = 0", f" [limits]: retries must be {WHOLE}"),
    ("[limits]\nretries = true", f" [limits]: retries must be {WHOLE}"),
    ("[limits]\nturn_minutes = -1", f" [limits]: turn_minutes must be {NUMBER}"),
    ("[limits]\nturn_minutes = inf", f" [limits]: turn_minutes must be {NUMBER}"),
    ("[limits]\nturn_minutes = nan", f" [limits]: turn_minutes must be {NUMBER}"),
    ("[limits]\nturns = 3", " [limits]: turns cannot be set here (allowed: build_minutes, call_"),
    ("protected = 'docs/'", ": protected must be a list of texts"),
    ("protected = [1]", ": protected must be a list of texts"),
    ("reference = 'false'", ": reference must be true or false"),
    ("reference = 0", ": reference must be true or false"),
]
WRONG_HERE = [
    ("roles = 'claude'", ": roles must be a table of texts"),
    ("[roles]\ncoder = ['claude']", ": roles must be a table of texts"),
    (
        "[roles]\ntester = 'claude'",
        " [roles]: no role tester (roles: test-writer, reference, coder)",
    ),
    ("[roles]\ncoder = 'gpt'", " [roles]: coder is 'gpt', but the agents are claude, codex"),
    ("reference = false\n[roles]\nreference = 'gpt'", " [roles]: reference is 'gpt', but the"),
    ("agents = 'claude'", ": agents must be a table"),
    ("agents.claude = 'x'", " [agents.claude] must be a table"),
    ("[agents.claude]\nhosts = 'example.com'", " [agents.claude]: hosts must be a list of names"),
    ("[agents.claude]\nhosts = ['https://a.example']", " [agents.claude]: hosts must be a list of"),
    ("[agents.claude]\nhosts = ['*.example']", " [agents.claude]: hosts must be a list of names"),
    ("[sandbox]\nbuild_hosts = ['a.example:0']", " [sandbox]: build_hosts must be a list of names"),
    ("[agents.claude]\nmodel = 5", " [agents.claude]: model must be a text in quotes"),
    ("[agents.claude]\ncommand = []", " [agents.claude] needs a driver and a command"),
    ("[agents.mine]\ncommand = ['x']", " [agents.mine] needs a driver and a command"),
    ("[agents.mine]\ndriver = 'command'", " [agents.mine] needs a driver and a command"),
    ("[agents.claude]\nname = 'x'", " [agents.claude]: name cannot be set here (allowed: args, "),
    ("[agents.claude]\nmounts = ['tool']", " [agents.claude]: mounts must be a list of paths that"),
    ("sandbox = []", ": sandbox must be a table"),
    ("[sandbox.env]\nCI = 1", " [sandbox]: env must be a table of variables and texts"),
    (
        "[sandbox]\npath = '/bin'",
        " [sandbox]: path must be a list of paths that start with / or ~/",
    ),
    ("engine = 3", ': engine must be a name such as "herdr", or a table with a name'),
    ("engine = ''", ": engine must be a name"),
    ("[engine]\ncommand = ['x']", ": engine must be a name"),
    ("surprise = 1\nother = 2", ": other, surprise cannot be set here (allowed: agents, engine, "),
    ("engine = ", ": Invalid value (at end of document)"),
]


@pytest.mark.parametrize("table", ["sandbox", "agents.claude"])
def test_a_mount_that_would_show_a_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, table: str
) -> None:
    """Of whatever agent, and also the one that a CLI has made for itself."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", "/srv/codex")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    other = "[agents.other]\ndriver = 'command'\ncommand = ['other']\nfiles = ['~/.other/login']\n"
    for entry, login in {
        "~/.claude": "~/.claude/.credentials.json",
        "/srv/codex/auth.json": "/srv/codex/auth.json",
        "/srv": "/srv/codex/auth.json",
        "~/.config": "~/.config/cheeseless/claude-token",
        "~/.other": "~/.other/login",
    }.items():
        with pytest.raises(ConfigError) as caught:
            settings(tmp_path, f"{other}[{table}]\nmounts = ['~/tools', '{entry}']")
        expected = f"[{table}] mounts: {entry} has a login in it, {login}. "
        assert expected in str(caught.value)
    fine = ["~/.claude/skills", "~/.config/uv", "/srv/codexes", "~/.other/bin"]
    settings(tmp_path, f"{other}[{table}]\nmounts = {fine}")


def test_a_mount_with_a_server_in_it(tmp_path: Path) -> None:
    """Read-only is no obstacle for a connection. /nix has the socket of its daemon, for example."""
    (tmp_path / "tool" / "run").mkdir(parents=True)
    (tmp_path / "link").symlink_to("tool")
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(tmp_path / "tool" / "run" / "socket"))
        server.listen()
        for place in ("tool", "link", "tool/run/socket"):
            with pytest.raises(ConfigError, match=f"{place} has the socket of a server in it, /"):
                settings(tmp_path, f"[sandbox]\nmounts = ['{tmp_path / place}']")
        settings(tmp_path, f"[sandbox]\nmounts = ['{tmp_path / 'tool' / 'bin'}']")


@pytest.mark.parametrize(("text", "expected"), [*WRONG, *WRONG_HERE])
def test_a_wrong_line_is_named(tmp_path: Path, text: str, expected: str) -> None:
    with pytest.raises(ConfigError) as caught:
        settings(tmp_path, text)
    assert str(caught.value).startswith(f"{config.user_file()}{expected}")


@pytest.mark.parametrize(("text", "expected"), WRONG)
def test_a_wrong_line_of_a_repository_is_named(tmp_path: Path, text: str, expected: str) -> None:
    with pytest.raises(ConfigError) as caught:
        settings(tmp_path, project=text)
    assert str(caught.value).startswith(f"{tmp_path / 'cheeseless.toml'}{expected}")


@pytest.mark.parametrize(
    "line",
    [
        'env = ["ANTHROPIC_API_KEY=sk-SECRET"]',
        'env = {ANTHROPIC_API_KEY = "sk-SECRET"}',
        'env = "sk-SECRET"',
        'secrets = {ANTHROPIC_API_KEY = "sk-SECRET"}',
        'secrets = ["sk-SECRET"]',
        'files = {".codex/auth.json" = "sk-SECRET"}',
        'secrets = {"sk-SECRET" = "~/key"}',
    ],
)
def test_a_secret_in_the_wrong_place_is_not_repeated(tmp_path: Path, line: str) -> None:
    """A later message would name the variable or the file, and end up in the journal."""
    with pytest.raises(ConfigError) as caught:
        settings(tmp_path, f"[agents.claude]\n{line}\n")
    assert f"[agents.claude]: {line.split()[0]} must be a " in str(caught.value)
    assert "SECRET" not in str(caught.value)


def test_a_file_that_cannot_be_read_is_named(tmp_path: Path) -> None:
    file = config.user_file()
    file.parent.mkdir(parents=True)
    file.write_bytes(b'engine = "caf\xe9"')
    with pytest.raises(ConfigError, match=f"^{file}: .*utf-8"):
        load(tmp_path)
    file.unlink()
    file.mkdir()
    with pytest.raises(ConfigError, match=f"^{file}: .*[Dd]irectory"):
        load(tmp_path)


def test_text_is_utf_8_whatever_the_locale(tmp_path: Path) -> None:
    assert "zażółć/" in settings(tmp_path, 'protected = ["zażółć/"]').protected


def test_every_setting_has_a_check() -> None:
    """A new field with an annotation that ``load`` does not know would stop every start."""
    for kind in (AgentConfig, SandboxConfig, Limits):
        for field in fields(kind):
            assert field.type in config._KINDS, f"{kind.__name__}.{field.name}: {field.type}"
