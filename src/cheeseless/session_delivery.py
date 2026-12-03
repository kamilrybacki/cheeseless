"""Host-side home entries and argv for a view-only agent's first prompt and cwd trust.

Everything lands in the staged HOME copy; the operator's own files are never opened here.
The seed bytes arrive already read and pinned by ``session_options``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from cheeseless.domain.launch_delivery import (
    PROMPT_MODES,
    TRUST_PROFILES,
    LaunchDeliveryError,
    first_prompt_delivery,
    trusted_claude_json,
)
from cheeseless.session_options import SessionOptionError

CLAUDE_JSON_REL = ".claude.json"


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
) -> HomeDelivery:
    """The final seed list and trailing argv; unchanged seeds and no argv when both are off."""
    if trust_profile is not None and trust_profile not in TRUST_PROFILES:
        raise SessionOptionError("unknown trust profile")
    if prompt_delivery is not None and prompt_delivery not in PROMPT_MODES:
        raise SessionOptionError("unknown prompt delivery mode")
    out = tuple(seeds)
    argv: tuple[str, ...] = ()
    try:
        if trust_profile == "claude-json":
            existing = next((data for rel, data in out if rel == CLAUDE_JSON_REL), None)
            rest = tuple(item for item in out if item[0] != CLAUDE_JSON_REL)
            out = (*rest, (CLAUDE_JSON_REL, trusted_claude_json(existing, cwd)))
        if prompt_delivery == "argv" and first_prompt:
            delivery = first_prompt_delivery(first_prompt, stage_dir=home)
            argv = (delivery.argv,)
            if delivery.staged is not None:
                out = (*out, delivery.staged)
    except LaunchDeliveryError as exc:
        raise SessionOptionError(str(exc)) from None
    return HomeDelivery(seeds=out, extra_argv=argv)
