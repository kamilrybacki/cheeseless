"""An operator-declared toolchain: extra mounts plus env for the build and candidate profiles.

Pure types and string checks, no I/O (the host-side checks that need the filesystem live in
``adapters/outbound/sandbox/toolchain.py``). A toolchain is trusted operator configuration. It
is never read from the contract, which an agent writes.

Inside paths are fixed under ``/opt/toolchain``: the sandbox view never depends on where the
tools happen to live on the host, so ``host`` may be anywhere that passes the host guard and
``inside`` may equal ``host`` only when the host path is itself under ``/opt/toolchain``.
"""

import posixpath
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from cheeseless.domain.contract import check_env_entry

INSIDE_ROOT = "/opt/toolchain"
RESERVED_HOSTS = ("/proc", "/dev", "/sys")
MODE_RO = "ro"
# A copy-on-write view that starts from the host directory and is discarded afterwards. For
# caches that a tool insists on locking or writing; the host directory is never modified.
MODE_OVERLAY = "overlay"
MODES = (MODE_RO, MODE_OVERLAY)
_NAME = re.compile(r"[a-z0-9._-]{1,64}")
_MAX_MOUNTS = 32
_MAX_PATH = 16


class ToolchainError(ValueError):
    """The toolchain config is unusable. Always a refusal, never a fallback."""


def check_toolchain_name(name: object) -> str:
    if not isinstance(name, str) or _NAME.fullmatch(name) is None:
        raise ToolchainError(f"toolchain name {name!r} must match [a-z0-9._-]{{1,64}}")
    return name


def _under(root: str, path: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _clean(path: object, what: str) -> str:
    if not isinstance(path, str) or not path or not path.isprintable():
        raise ToolchainError(f"{what} must be a non-empty printable path")
    if not path.startswith("/") or posixpath.normpath(path) != path:
        raise ToolchainError(f"{what} must be an absolute, normalised path: {path!r}")
    return path


@dataclass(frozen=True, slots=True)
class Mount:
    host: str
    inside: str
    mode: str = MODE_RO

    def __post_init__(self) -> None:
        host = _clean(self.host, "mount host")
        inside = _clean(self.inside, "mount inside")
        if host == "/":
            raise ToolchainError("refusing to mount /")
        if any(_under(reserved, host) for reserved in RESERVED_HOSTS):
            raise ToolchainError(f"refusing to mount {host}: the sandbox provides its own")
        if inside == INSIDE_ROOT or not _under(INSIDE_ROOT, inside):
            raise ToolchainError(f"mount inside {inside!r} must be below {INSIDE_ROOT}/")
        if self.mode not in MODES:
            raise ToolchainError(f"mount mode must be one of {', '.join(MODES)}")


@dataclass(frozen=True, slots=True)
class Toolchain:
    """``path`` entries are prepended to PATH; ``env`` is added after the contract's env."""

    name: str
    mounts: tuple[Mount, ...]
    path: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        check_toolchain_name(self.name)
        if not self.mounts or len(self.mounts) > _MAX_MOUNTS:
            raise ToolchainError(f"toolchain {self.name!r} needs 1 to {_MAX_MOUNTS} mounts")
        insides = [m.inside for m in self.mounts]
        for i, first in enumerate(insides):
            if any(_under(first, other) or _under(other, first) for other in insides[i + 1 :]):
                raise ToolchainError(f"toolchain {self.name!r}: mounts overlap or repeat")
        if len(self.path) > _MAX_PATH:
            raise ToolchainError(f"toolchain {self.name!r}: too many path entries")
        for entry in self.path:
            _clean(entry, "path entry")
            if ":" in entry or not any(_under(i, entry) for i in insides):
                raise ToolchainError(f"path entry {entry!r} must be inside one of the mounts")
        keys = [k for k, _ in self.env]
        if len(set(keys)) != len(keys):
            raise ToolchainError(f"toolchain {self.name!r}: env repeats a name")
        for key, value in self.env:
            try:
                check_env_entry(key, value)
            except ValueError as exc:
                hint = " (use `path` to extend PATH)" if key == "PATH" else ""
                raise ToolchainError(f"toolchain {self.name!r}: {exc}{hint}") from exc

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "mounts": [[m.host, m.inside, m.mode] for m in self.mounts],
            "path": list(self.path),
            "env": [[k, v] for k, v in self.env],
        }

    @classmethod
    def from_json(cls, raw: Mapping[str, Any]) -> "Toolchain":
        try:
            return cls(
                name=raw["name"],
                mounts=tuple(Mount(*_strings(m, 3)) for m in raw["mounts"]),
                path=tuple(_strings(raw["path"])),
                env=tuple(tuple(_strings(e, 2)) for e in raw["env"]),  # type: ignore[misc]
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, ToolchainError):
                raise
            raise ToolchainError(f"invalid toolchain spec: {exc}") from exc


def _strings(value: object, size: int | None = None) -> list[str]:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, str)
        or (size is not None and len(value) != size)
        or not all(isinstance(v, str) for v in value)
    ):
        raise TypeError("expected a list of strings")
    return list(value)
