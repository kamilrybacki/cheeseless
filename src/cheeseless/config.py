"""Settings: which agent plays which role, where turns run, and what boxes may use.

Personal settings (commands, paths, credential names) come from the operator's own file,
``~/.config/cheeseless/config.toml``. A repository may carry ``cheeseless.toml``, but only for
settings that cannot reach outside a box: limits, protected paths and whether to use a
reference. A cloned repository can therefore never mount a path or name a credential.
"""

from __future__ import annotations

import os
import re
import shutil
import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from cheeseless.state import AGENTS, CODER, REFERENCE, WRITER, Limits
from cheeseless.trees import ACCEPTANCE, GitError, history_of

PROTECTED = ("acceptance/", ".github/", ".cheeseless/", "cheeseless.toml")
# What agents may use up is the operator's money: a repository can lower it, not raise it. In the
# same way it can do without a reference, but not ask for one.
_COSTLY = {"writer_turns", "reference_turns", "coder_turns", "retries", "turn_minutes"}
_REPO_KEYS = {"limits": "table", "protected": "tuple[str, ...]", "reference": "bool"}
_OWN_KEYS = {
    "engine": "engine",
    "roles": "Mapping[str, str]",
    "agents": "table",
    "sandbox": "table",
}
_USER_KEYS = _REPO_KEYS | _OWN_KEYS
_SHARED_LIMIT = 100_000  # bytes of a repository's cheeseless.toml
Variable = str  # the name of an environment variable, never its value
HostPath = str  # on this machine; starts with / or ~/
Host = str  # a name, or a name and a port. Without a port it is the one of HTTPS


class ConfigError(ValueError):
    """A settings file cannot be used; the message names the file and the key."""


@dataclass(frozen=True, slots=True)
class AgentConfig:
    """One way to start a coding agent. ``driver`` says how to talk to its CLI."""

    name: str
    driver: str
    command: tuple[str, ...] = ()
    model: str = ""
    args: tuple[str, ...] = ()
    env: tuple[Variable, ...] = ()  # handed to the agent when they are set on the host
    secrets: Mapping[Variable, HostPath] = field(default_factory=dict)  # ... or kept in a file
    files: Mapping[str, HostPath] = field(default_factory=dict)  # path in HOME -> file to copy
    hosts: tuple[Host, ...] = ()
    mounts: tuple[HostPath, ...] = ()  # more of the host, read-only


@dataclass(frozen=True, slots=True)
class SandboxConfig:
    """What every box gets on top of /usr: the project's own toolchain."""

    mounts: tuple[HostPath, ...] = ()
    path: tuple[HostPath, ...] = ()
    env: Mapping[Variable, str] = field(default_factory=dict)
    build_hosts: tuple[Host, ...] = ()  # hosts the contract's build steps may reach
    # No setting: the places of this project that hold earlier tests, so no box may mount them.
    tested: tuple[HostPath, ...] = ()


@dataclass(frozen=True, slots=True)
class EngineConfig:
    name: str = "process"
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Config:
    roles: Mapping[str, AgentConfig]
    agents: Mapping[str, AgentConfig] = field(default_factory=dict)  # every one that is known
    engine: EngineConfig = EngineConfig()
    sandbox: SandboxConfig = SandboxConfig()
    limits: Limits = Limits()
    protected: tuple[str, ...] = PROTECTED
    reference: bool = True


BUILTIN = {
    "claude": AgentConfig(
        name="claude",
        driver="claude",
        command=("claude",),
        env=("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"),
        secrets={"CLAUDE_CODE_OAUTH_TOKEN": "~/.config/cheeseless/claude-token"},
        hosts=("api.anthropic.com",),
    ),
    "codex": AgentConfig(
        name="codex",
        driver="codex",
        command=("codex",),
        env=("CODEX_API_KEY",),  # `codex exec` ignores OPENAI_API_KEY
        hosts=("api.openai.com", "chatgpt.com"),  # not auth.openai.com, see drivers.py
    ),
}


def user_file() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    base = base if base.is_absolute() else Path.home() / ".config"
    return base / "cheeseless" / "config.toml"


def _text(value: object) -> bool:
    return isinstance(value, str)


def _variable(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value) is not None


def _host(value: object) -> bool:
    shape = r"([A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(:[1-9][0-9]{0,4})?"
    return isinstance(value, str) and re.fullmatch(shape, value) is not None


def _path(value: object) -> bool:
    return isinstance(value, str) and value.startswith(("/", "~/"))


def _below_home(value: object) -> bool:
    return isinstance(value, str) and value.startswith("~/")


def _named(value: object) -> bool:
    return _text(value.get("name")) if isinstance(value, dict) else _text(value) and value != ""


def _list(item: Callable[[object], bool]) -> Callable[[Any], bool]:
    return lambda value: isinstance(value, list) and all(map(item, value))


def _table(key: Callable[[object], bool], item: Callable[[object], bool]) -> Callable[[Any], bool]:
    return lambda value: (
        isinstance(value, dict) and all(map(key, value)) and all(map(item, value.values()))
    )


# What a setting may hold, by the annotation of its field, and how a message asks for it.
_KINDS: Mapping[str, tuple[Callable[[Any], bool], str]] = {
    "str": (_text, "a text in quotes"),
    "bool": (lambda value: isinstance(value, bool), "true or false, without quotes"),
    "int": (lambda value: type(value) is int and value > 0, "a whole number above 0"),
    "float": (lambda v: type(v) in (int, float) and 0 < v < float("inf"), "a number above 0"),
    "tuple[str, ...]": (_list(_text), 'a list of texts, e.g. ["one", "two"]'),
    "tuple[Variable, ...]": (_list(_variable), 'a list of variable names, e.g. ["API_KEY"]'),
    "tuple[Host, ...]": (
        _list(_host),
        'a list of names, with a port if it is not 443, e.g. ["pypi.org", "git.example:8443"]',
    ),
    "tuple[HostPath, ...]": (_list(_path), "a list of paths that start with / or ~/"),
    "Mapping[str, str]": (_table(_text, _text), 'a table of texts, e.g. {coder = "claude"}'),
    "Mapping[Variable, str]": (
        _table(_variable, _text),
        'a table of variables and texts, e.g. {NAME = "value"}',
    ),
    "Mapping[Variable, HostPath]": (
        _table(_variable, _path),
        'a table of variables and the files that hold their values, e.g. {API_KEY = "~/.key"}',
    ),
    "Mapping[str, HostPath]": (
        lambda value: _list(_below_home)(value) or _table(_text, _path)(value),
        'a list of files in HOME, e.g. ["~/.tool/login.json"], or a table of paths in the HOME of '
        'the box and files, e.g. {".tool/login.json" = "~/other/login.json"}',
    ),
    "table": (lambda value: isinstance(value, dict), "a table"),
    "engine": (_named, 'a name such as "herdr", or a table with a name and its options'),
}


def _checked(data: object, kinds: Mapping[str, str], where: str) -> dict[str, Any]:
    """The settings in one table of a file, once every name and value was found to be right.

    A message never repeats the value: it may be a secret in the wrong place.
    """
    if not isinstance(data, dict):
        raise ConfigError(f"{where} must be a table")
    if unknown := sorted(data.keys() - kinds.keys()):
        # A key can be any text, and this file may have come with somebody's repository.
        plain = (k if re.fullmatch(r"[\w-]{1,40}", k) else repr(k[:40]) for k in unknown[:5])
        allowed = ", ".join(sorted(kinds))
        raise ConfigError(f"{where}: {', '.join(plain)} cannot be set here (allowed: {allowed})")
    for key, value in data.items():
        right, wanted = _KINDS[kinds[key]]
        if not right(value):
            raise ConfigError(f"{where}: {key} must be {wanted}")
    return {key: tuple(value) if isinstance(value, list) else value for key, value in data.items()}


def _kinds(settings: type[Any]) -> dict[str, str]:
    return {f.name: str(f.type) for f in fields(settings)}


def _read(path: Path, kinds: Mapping[str, str], *, cloned: bool = False) -> dict[str, Any]:
    """The settings in one file. ``cloned``: somebody else may have made it."""
    if cloned and (path.is_symlink() or path.is_dir()):  # to /dev/zero, or to a file of yours
        raise ConfigError(f"{path} is no plain file, so it is not read: put the text itself there")
    if not path.exists():
        return {}
    if cloned and path.stat().st_size > _SHARED_LIMIT:
        raise ConfigError(f"{path} has more than {_SHARED_LIMIT} bytes, so it is not read")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    return _checked(data, kinds, str(path))


def kept_logins() -> dict[str, Path]:
    """The files in which claude and codex keep the login that they have on this machine."""
    claude = os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"
    codex = os.environ.get("CODEX_HOME") or "~/.codex"
    return {"claude": Path(claude, ".credentials.json"), "codex": Path(codex, "auth.json")}


def _real(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _servers() -> list[str]:
    """The sockets by which programs on this machine can be talked to."""
    lines = Path("/proc/net/unix").read_text(errors="replace").splitlines()[1:]
    return [name for line in lines for name in line.split(maxsplit=7)[7:] if name[0] == "/"]


def _harmless(mounts: Iterable[HostPath], logins: Iterable[str | Path], where: str) -> None:
    """Refuse a mount that takes away what a box is for, which nobody would notice."""
    for entry in mounts:
        for what, files in (("a login", logins), ("the socket of a server", _servers())):
            if shown := [file for file in files if _real(file).is_relative_to(_real(entry))]:
                raise ConfigError(
                    f"{where} mounts: {entry} has {what} in it, {shown[0]}. Whatever runs in the "
                    "box could use it, read-only or not. Mount a directory that does not have it"
                )


def _agents(data: Mapping[str, Any], where: str) -> dict[str, AgentConfig]:
    """Every agent by name. A configured one starts from the agent that its driver names."""
    agents = dict(BUILTIN)
    kinds = _kinds(AgentConfig)
    del kinds["name"]
    for name in sorted(data, key=lambda name: name not in BUILTIN):  # others may start from them
        place = f"{where} [agents.{name}]"
        table = _checked(data[name], kinds, place)
        if isinstance(files := table.get("files"), tuple):  # the same place in the box
            table["files"] = {file.removeprefix("~/"): file for file in files}
        blank = AgentConfig(name, "")
        base = agents.get(table.get("driver", name)) or agents.get(name) or blank
        agent = replace(base, name=name, **table)
        if not agent.driver or not agent.command:
            raise ConfigError(f"{place} needs a driver and a command")
        agents[name] = agent
    return agents


def _default_agent() -> str:
    return next((name for name in BUILTIN if shutil.which(name)), "claude")


def _engine(value: str | Mapping[str, Any]) -> EngineConfig:
    if isinstance(value, str):
        return EngineConfig(value)
    return EngineConfig(value["name"], {k: v for k, v in value.items() if k != "name"})


def _roles(chosen: Mapping[str, str], known: Iterable[str], where: str) -> dict[str, str]:
    """Every role and its agent: the reference is by default the coder's, and that the writer's."""
    if unknown := sorted(chosen.keys() - set(AGENTS)):
        raise ConfigError(f"{where}: no role {', '.join(unknown)} (roles: {', '.join(AGENTS)})")
    for role, name in chosen.items():
        if name not in known:
            raise ConfigError(f"{where}: {role} is {name!r}, but the agents are {', '.join(known)}")
    writer = chosen.get(WRITER) or _default_agent()
    coder = chosen.get(CODER) or writer
    return {WRITER: writer, REFERENCE: chosen.get(REFERENCE) or coder, CODER: coder}


def _tested(repo: Path) -> tuple[HostPath, ...]:
    """Where the operator's repository has the tests of earlier tasks: in its files and history."""
    try:
        return str(repo / ACCEPTANCE), str(history_of(repo))
    except GitError:  # it is none: `doctor` looks at the settings from anywhere
        return ()


def load(repo: Path, *, user: Path | None = None) -> Config:
    """The operator's settings with the repository's own limits on top."""
    source, shared = user or user_file(), repo / "cheeseless.toml"
    mine, project = _read(source, _USER_KEYS), _read(shared, _REPO_KEYS, cloned=True)
    agents = _agents(mine.get("agents", {}), str(source))
    reference = mine.get("reference", True) and project.get("reference", True)
    roles = _roles(mine.get("roles", {}), agents, f"{source} [roles]")
    limits = Limits(**_checked(mine.get("limits", {}), _kinds(Limits), f"{source} [limits]"))
    theirs = _checked(project.get("limits", {}), _kinds(Limits), f"{shared} [limits]")
    for name in _COSTLY & theirs.keys():
        theirs[name] = min(theirs[name], getattr(limits, name))
    kinds = _kinds(SandboxConfig)
    del kinds["tested"]
    sandbox = _checked(mine.get("sandbox", {}), kinds, f"{source} [sandbox]")
    logins = [f for a in agents.values() for f in (*a.secrets.values(), *a.files.values())]
    logins += map(str, kept_logins().values())
    _harmless(sandbox.get("mounts", ()), logins, f"{source} [sandbox]")
    for agent in agents.values():
        _harmless(agent.mounts, logins, f"{source} [agents.{agent.name}]")
    protected = (*PROTECTED, *mine.get("protected", ()), *project.get("protected", ()))
    return Config(
        roles={role: agents[name] for role, name in roles.items()},
        agents=agents,
        engine=_engine(mine.get("engine", "process")),
        sandbox=SandboxConfig(**sandbox, tested=_tested(repo)),
        limits=replace(limits, **theirs),
        protected=tuple(dict.fromkeys(protected)),
        reference=reference,
    )
