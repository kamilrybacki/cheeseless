"""Host-side home entries and argv for a view-only agent's first prompt and cwd trust.

Everything lands in the staged HOME copy; the operator's own files are never opened here.
The seed bytes arrive already read and pinned by ``session_options``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from cheeseless.domain.launch_delivery import (
    PERMISSION_PROFILES,
    PROMPT_MODES,
    TRUST_PROFILES,
    LaunchDeliveryError,
    bypass_claude_settings,
    first_prompt_delivery,
    trusted_claude_json,
)
from cheeseless.session_options import SessionOptionError

CLAUDE_JSON_REL = ".claude.json"
CLAUDE_SETTINGS_REL = ".claude/settings.json"
BYPASS_ARGV = ("--permission-mode", "bypassPermissions")


@dataclass(frozen=True, slots=True)
class HomeDelivery:
    """Seeds to stage in HOME (replacing same-named operator seeds) and the extra argv."""

    seeds: tuple[tuple[str, bytes], ...]
    extra_argv: tuple[str, ...] = ()


def plan_delivery(
    seeds: Sequence[tuple[str, bytes]],
    *,
    home: str,
    cwd: str,
    trust_profile: str | None,
    prompt_delivery: str | None,
    first_prompt: str | None,
    permission_profile: str | None = None,
) -> HomeDelivery:
    """The final seed list and trailing argv; unchanged seeds and no argv when all are off.

    ``permission_profile`` applies only when the host delivers a first prompt (a view-only
    session nobody can answer a permission dialog in); interactive sessions keep the
    agent's own permission prompts.
    """
    if trust_profile is not None and trust_profile not in TRUST_PROFILES:
        raise SessionOptionError("unknown trust profile")
    if prompt_delivery is not None and prompt_delivery not in PROMPT_MODES:
        raise SessionOptionError("unknown prompt delivery mode")
    if permission_profile is not None and permission_profile not in PERMISSION_PROFILES:
        raise SessionOptionError("unknown permission profile")
    out = tuple(seeds)
    argv: tuple[str, ...] = ()
    try:
        if trust_profile == "claude-json":
            out = _replace_seed(out, CLAUDE_JSON_REL, lambda data: trusted_claude_json(data, cwd))
        if prompt_delivery == "argv" and first_prompt:
            delivery = first_prompt_delivery(first_prompt, stage_dir=home)
            argv = (delivery.argv,)
            if delivery.staged is not None:
                out = (*out, delivery.staged)
            if permission_profile == "claude-bypass":
                out = _replace_seed(out, CLAUDE_SETTINGS_REL, bypass_claude_settings)
                argv = (*BYPASS_ARGV, *argv)
    except LaunchDeliveryError as exc:
        raise SessionOptionError(str(exc)) from None
    return HomeDelivery(seeds=out, extra_argv=argv)


def _replace_seed(
    seeds: tuple[tuple[str, bytes], ...], rel: str, build: Callable[[bytes | None], bytes]
) -> tuple[tuple[str, bytes], ...]:
    """``seeds`` with ``rel`` rebuilt from its current bytes (or from nothing), others kept.

    A seed that is a parent or a child of ``rel`` could not coexist with it in HOME, so it
    is refused here with a clear message rather than when the files are written.
    """
    for name, _ in seeds:
        if name.startswith(f"{rel}/") or rel.startswith(f"{name}/"):
            raise LaunchDeliveryError(f"home seed {name} conflicts with the staged {rel}")
    existing = next((data for name, data in seeds if name == rel), None)
    rest = tuple(item for item in seeds if item[0] != rel)
    return (*rest, (rel, build(existing)))
