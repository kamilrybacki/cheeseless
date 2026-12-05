"""A named, operator-declared way to launch an agent (pure types, no I/O)."""

import re
from dataclasses import dataclass, field

_NAME = re.compile(r"[a-z0-9._-]+")


class LauncherError(ValueError):
    """The launcher config is unusable, or a launch contradicts it. Always a refusal."""


class LauncherProfileError(LauncherError):
    """A launcher's launch profile is invalid. A usage error; it names the key, never a value."""


def check_launcher_name(name: object) -> str:
    if not isinstance(name, str) or _NAME.fullmatch(name) is None:
        raise LauncherError(f"launcher name {name!r} must match [a-z0-9._-]+")
    return name


@dataclass(frozen=True, slots=True)
class LaunchProfile:
    """What one launcher needs around its command: network, mounts, seeds and credentials.

    Shape only. The semantic checks (policy file, seed sources, reserved env names) run in
    the composition root with the same helpers the CLI flags use. ``env`` holds plain values
    and is never a place for secrets; ``credential_env`` holds only the NAMES of host
    variables whose values are passed through at launch.
    """

    egress_policy: str | None = None
    ro: tuple[str, ...] = ()
    home_seed: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    credential_env: tuple[str, ...] = ()
    # How the host hands a view-only agent its first prompt, and which vendor profile
    # pre-trusts the sandbox cwd. Names from ``domain.launch_delivery``; None means off.
    initial_prompt: str | None = None
    trust: str | None = None
    permissions: str | None = None
    # Which transcript format the harness writes in its HOME, for the role-event view
    # (ADR 0031). A name from ``domain.launch_delivery.TRANSCRIPT_FORMATS``; None means off.
    transcript: str | None = None


@dataclass(frozen=True, slots=True)
class Launcher:
    """What the operator declared for one launcher: the command to run and its model.

    The model is the operator's declaration, not something cheeseless can observe.
    """

    name: str
    command: tuple[str, ...]
    model: str
    profile: LaunchProfile = field(default_factory=LaunchProfile)
    # An invalid profile is reported only when this launcher is launched, so one bad table
    # never blocks the others. Names the launcher and key, never a value.
    profile_error: str | None = None

    def __post_init__(self) -> None:
        check_launcher_name(self.name)
        if not self.command or not all(isinstance(a, str) and a for a in self.command):
            raise LauncherError(f"launcher {self.name!r}: command must be non-empty strings")
        if not isinstance(self.model, str) or not self.model.strip():
            raise LauncherError(f"launcher {self.name!r}: model must be a non-empty string")
