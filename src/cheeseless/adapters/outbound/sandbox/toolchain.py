"""Host-side checks for a toolchain's mounts, failing closed (cf. ``_interpreter_roots``).

The domain type already refuses ``/`` and the pseudo-filesystems by name. This adds what needs
the filesystem: symlinks are resolved first, so a link cannot smuggle a forbidden tree in.
A mount is refused when its resolved host path

* does not exist,
* equals or contains ``$HOME`` (a subdirectory of HOME such as ``~/.local/bin`` is allowed),
* equals, contains or lies inside any protected path (the trusted store, the repository,
  the operator config directory), because mounting any part of those would hand the unapproved
  suite trusted material.
"""

import os
from collections.abc import Sequence
from pathlib import Path

from cheeseless.domain.toolchain import RESERVED_HOSTS, Toolchain, ToolchainError


def _related(a: Path, b: Path) -> bool:
    return a == b or a in b.parents or b in a.parents


def check_host(toolchain: Toolchain, protected: Sequence[Path], home: str | None = None) -> None:
    """Raise ToolchainError unless every mount's host path is safe to expose read-only."""
    home = os.environ.get("HOME") if home is None else home
    guarded = [Path(os.path.realpath(p)) for p in protected]
    root = Path("/")
    for mount in toolchain.mounts:
        host = Path(os.path.realpath(mount.host))
        if not host.exists():
            raise ToolchainError(f"toolchain {toolchain.name!r}: {mount.host} does not exist")
        if host == root or any(_related(Path(r), host) for r in RESERVED_HOSTS):
            raise ToolchainError(f"toolchain {toolchain.name!r}: refusing to mount {host}")
        if home:
            home_path = Path(os.path.realpath(home))
            if host == home_path or host in home_path.parents:
                raise ToolchainError(
                    f"toolchain {toolchain.name!r}: {host} is or contains the home directory"
                )
        if any(_related(host, g) for g in guarded):
            raise ToolchainError(
                f"toolchain {toolchain.name!r}: {host} would expose the trusted store, "
                "the repository or the operator config"
            )
