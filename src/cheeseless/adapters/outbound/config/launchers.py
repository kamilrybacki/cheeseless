"""``launchers.toml``: host-owned declarations of which command runs which model.

The file lives outside the repository, in the operator's config directory. It is refused
unless it is a regular file owned by the current user that nobody else can write, in a
directory that is likewise ours and not writable by others; otherwise another account could
change which model cheeseless believes it launched.
"""

import os
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cheeseless.adapters.outbound.config.trusted_file import read_trusted
from cheeseless.domain.launch_delivery import (
    PERMISSION_PROFILES,
    PROMPT_MODES,
    TRANSCRIPT_FORMATS,
    TRUST_PROFILES,
)
from cheeseless.domain.launcher import (
    Launcher,
    LauncherError,
    LauncherProfileError,
    LaunchProfile,
    check_launcher_name,
)

_KEYS = frozenset(
    {
        "command",
        "model",
        "egress_policy",
        "ro",
        "home_seed",
        "env",
        "credential_env",
        "initial_prompt",
        "trust",
        "permissions",
        "transcript",
    }
)
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def default_config_path(env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    base = source.get("XDG_CONFIG_HOME")
    root = Path(base) if base and Path(base).is_absolute() else Path.home() / ".config"
    return root / "cheeseless" / "launchers.toml"


def _read_trusted(path: Path) -> bytes:
    return read_trusted(path, "launcher config", LauncherError)


def _parse(raw: bytes, path: Path) -> dict[str, Launcher]:
    try:
        doc: dict[str, Any] = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise LauncherError(f"launcher config is not valid TOML: {path}") from exc
    table = doc.get("launchers", {})
    if not isinstance(table, dict):
        raise LauncherError("`launchers` must be a table")
    found: dict[str, Launcher] = {}
    for name, entry in table.items():
        check_launcher_name(name)
        if not isinstance(entry, dict):
            raise LauncherError(f"launcher {name!r} must be a table")
        command = entry.get("command")
        if not isinstance(command, list) or not all(isinstance(a, str) for a in command):
            raise LauncherError(f"launcher {name!r}: command must be a list of strings")
        model = entry.get("model")
        if not isinstance(model, str):
            raise LauncherError(f"launcher {name!r}: model must be a string")
        try:
            unknown = sorted(set(entry) - _KEYS)
            if unknown:
                raise LauncherProfileError(f"launcher {name!r}: unknown key {unknown[0]!r}")
            profile, error = _profile(name, entry), None
        except LauncherProfileError as exc:
            profile, error = LaunchProfile(), str(exc)
        found[name] = Launcher(
            name=name,
            command=tuple(command),
            model=model,
            profile=profile,
            profile_error=error,
        )
    return found


def _strings(name: str, entry: dict[str, Any], key: str) -> tuple[str, ...]:
    value = entry.get(key, [])
    if not isinstance(value, list) or not all(isinstance(i, str) and i for i in value):
        raise LauncherProfileError(f"launcher {name!r}: {key} must be a list of non-empty strings")
    return tuple(value)


def _path(name: str, key: str, raw: str) -> str:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise LauncherProfileError(f"launcher {name!r}: {key} must hold absolute paths")
    return str(path)


def _choice(name: str, entry: dict[str, Any], key: str, allowed: frozenset[str]) -> str | None:
    value = entry.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or value not in allowed:
        raise LauncherProfileError(f"launcher {name!r}: {key} must be one of {sorted(allowed)}")
    return value


def _profile(name: str, entry: dict[str, Any]) -> LaunchProfile:
    """The optional launch profile of one entry; errors name the launcher and the key only."""
    policy = entry.get("egress_policy")
    if policy is not None and (not isinstance(policy, str) or not policy):
        raise LauncherProfileError(f"launcher {name!r}: egress_policy must be a path string")
    env = entry.get("env", {})
    if not isinstance(env, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in env.items()
    ):
        raise LauncherProfileError(f"launcher {name!r}: env must be a table of strings")
    credentials = _strings(name, entry, "credential_env")
    if not all(_ENV_NAME.fullmatch(c) for c in credentials):
        raise LauncherProfileError(f"launcher {name!r}: credential_env must hold variable names")
    if len(set(credentials)) != len(credentials):
        raise LauncherProfileError(f"launcher {name!r}: credential_env repeats a name")
    initial_prompt = _choice(name, entry, "initial_prompt", PROMPT_MODES)
    permissions = _choice(name, entry, "permissions", PERMISSION_PROFILES)
    if permissions is not None and initial_prompt is None:
        # Applied only with a host-built first prompt; alone it would silently do nothing
        # and leave a view-only agent stuck at a permission dialog (ADR 0023).
        raise LauncherProfileError(f"launcher {name!r}: permissions needs initial_prompt")
    return LaunchProfile(
        initial_prompt=initial_prompt,
        trust=_choice(name, entry, "trust", TRUST_PROFILES),
        permissions=permissions,
        transcript=_choice(name, entry, "transcript", TRANSCRIPT_FORMATS),
        egress_policy=_path(name, "egress_policy", policy) if policy else None,
        ro=tuple(_path(name, "ro", p) for p in _strings(name, entry, "ro")),
        home_seed=_strings(name, entry, "home_seed"),
        env=tuple(env.items()),
        credential_env=credentials,
    )


class TomlLauncherCatalog:
    """Reads and validates the file on every lookup, so an edit takes effect at once."""

    def __init__(self, path: Path | None = None, forbidden: tuple[Path, ...] = ()) -> None:
        self._path = path if path is not None else default_config_path()
        self._forbidden = forbidden

    @property
    def path(self) -> Path:
        return self._path

    def get(self, name: str) -> Launcher:
        check_launcher_name(name)
        resolved = self._path.resolve()
        for root in self._forbidden:
            if resolved.is_relative_to(root.resolve()):
                raise LauncherError(f"launcher config must live outside the repository: {root}")
        launchers = _parse(_read_trusted(self._path), self._path)
        try:
            return launchers[name]
        except KeyError:
            raise LauncherError(f"no launcher named {name!r} in {self._path}") from None
