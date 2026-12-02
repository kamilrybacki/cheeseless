"""``toolchains.toml``: operator-declared toolchains for the build and candidate sandboxes.

Same trust rules as ``launchers.toml`` (see ``trusted_file``) and the file must live outside
the repository: it is read by the host only, never from the contract. Format::

    default = "uv"                 # optional; used when no toolchain is selected

    [toolchains.uv]
    path = ["/opt/toolchain/bin"]  # prepended to PATH, inside paths only
    [toolchains.uv.env]
    UV_OFFLINE = "1"
    [[toolchains.uv.mounts]]
    host = "~/.local/bin"          # "~" expands; the host path must be absolute afterwards
    inside = "/opt/toolchain/bin"  # always below /opt/toolchain
    mode = "ro"                    # "ro" (default) or "overlay" (discarded copy-on-write)
"""

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cheeseless.adapters.outbound.config.trusted_file import read_trusted
from cheeseless.domain.toolchain import (
    MODE_RO,
    Mount,
    Toolchain,
    ToolchainError,
    check_toolchain_name,
)

ENV_VAR = "CHEESELESS_TOOLCHAIN"
_MOUNT_KEYS = frozenset({"host", "inside", "mode"})
_ENTRY_KEYS = frozenset({"mounts", "path", "env"})


def default_config_path(env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    base = source.get("XDG_CONFIG_HOME")
    root = Path(base) if base and Path(base).is_absolute() else Path.home() / ".config"
    return root / "cheeseless" / "toolchains.toml"


def selected_name(flag: str | None, env: Mapping[str, str] | None = None) -> str | None:
    """``--toolchain`` beats ``CHEESELESS_TOOLCHAIN``; ``None`` leaves the config's default."""
    source = os.environ if env is None else env
    return flag or source.get(ENV_VAR) or None


def _mount(name: str, raw: object) -> Mount:
    if not isinstance(raw, dict) or not {"host", "inside"} <= set(raw) <= _MOUNT_KEYS:
        raise ToolchainError(f"toolchain {name!r}: a mount needs host and inside (and mode)")
    host, inside, mode = raw["host"], raw["inside"], raw.get("mode", MODE_RO)
    if not all(isinstance(v, str) for v in (host, inside, mode)):
        raise ToolchainError(f"toolchain {name!r}: mount values must be strings")
    expanded = str(Path(host).expanduser())
    return Mount(expanded, inside, mode)


def _toolchain(name: str, entry: object) -> Toolchain:
    if not isinstance(entry, dict) or set(entry) - _ENTRY_KEYS:
        raise ToolchainError(f"toolchain {name!r} must be a table with mounts, path and env")
    mounts, path, env = entry.get("mounts"), entry.get("path", []), entry.get("env", {})
    if not isinstance(mounts, list):
        raise ToolchainError(f"toolchain {name!r}: mounts must be a list of tables")
    if not isinstance(path, list) or not all(isinstance(p, str) for p in path):
        raise ToolchainError(f"toolchain {name!r}: path must be a list of strings")
    if not isinstance(env, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in env.items()
    ):
        raise ToolchainError(f"toolchain {name!r}: env must be a table of strings")
    return Toolchain(
        name=name,
        mounts=tuple(_mount(name, m) for m in mounts),
        path=tuple(path),
        env=tuple(env.items()),
    )


def _parse(raw: bytes, path: Path) -> tuple[str | None, dict[str, Toolchain]]:
    try:
        doc: dict[str, Any] = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ToolchainError(f"toolchain config is not valid TOML: {path}") from exc
    if set(doc) - {"default", "toolchains"}:
        raise ToolchainError("toolchain config: only `default` and `toolchains` are allowed")
    table = doc.get("toolchains", {})
    if not isinstance(table, dict):
        raise ToolchainError("`toolchains` must be a table")
    default = doc.get("default")
    if default is not None:
        check_toolchain_name(default)
    return default, {check_toolchain_name(n): _toolchain(n, e) for n, e in table.items()}


class TomlToolchainCatalog:
    """Reads and validates the file on every lookup, like the launcher catalog."""

    def __init__(self, path: Path | None = None, forbidden: tuple[Path, ...] = ()) -> None:
        self._path = path if path is not None else default_config_path()
        self._forbidden = forbidden

    @property
    def path(self) -> Path:
        return self._path

    def get(self, name: str | None) -> Toolchain | None:
        """The named toolchain; with no name, the file's ``default`` or ``None`` (no file read
        happens when nothing is selected and no file exists)."""
        if name is None and not self._path.exists():
            return None
        resolved = self._path.resolve()
        for root in self._forbidden:
            if resolved.is_relative_to(root.resolve()):
                raise ToolchainError(f"toolchain config must live outside the repository: {root}")
        default, found = _parse(
            read_trusted(self._path, "toolchain config", ToolchainError), self._path
        )
        chosen = name if name is not None else default
        if chosen is None:
            return None
        try:
            return found[check_toolchain_name(chosen)]
        except KeyError:
            raise ToolchainError(f"no toolchain named {chosen!r} in {self._path}") from None
