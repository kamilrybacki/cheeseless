"""First-prompt delivery and cwd pre-trust for agents nobody can type to (pure, no I/O).

A view-only pane cannot answer a trust dialog or send a first message, so the host
delivers both. Vendor specifics are named profiles chosen in ``launchers.toml``; an unknown
name is a configuration error, never a guess.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


class LaunchDeliveryError(ValueError):
    """A prompt or trust input cannot be used. Never carries a file's content."""


PROMPT_MODES = frozenset({"argv"})
TRUST_PROFILES = frozenset({"claude-json"})
PERMISSION_PROFILES = frozenset({"claude-bypass"})
TRANSCRIPT_FORMATS = frozenset({"claude-jsonl", "codex-rollout"})

PROMPT_ARGV_LIMIT = 2000
STAGED_PROMPT_REL = ".cheeseless/first-prompt.md"


@dataclass(frozen=True, slots=True)
class PromptDelivery:
    """The last argv element, plus an optional ``(home-relative path, bytes)`` to stage."""

    argv: str
    staged: tuple[str, bytes] | None = None


def first_prompt_delivery(
    prompt: str, *, stage_dir: str, limit: int = PROMPT_ARGV_LIMIT
) -> PromptDelivery:
    """Pass a short prompt as is; stage a long one and point the agent at the file."""
    if len(prompt.encode()) <= limit:
        return PromptDelivery(argv=prompt)
    path = f"{stage_dir.rstrip('/')}/{STAGED_PROMPT_REL}"
    return PromptDelivery(
        argv=f"Read {path} and follow the instructions in it.",
        staged=(STAGED_PROMPT_REL, prompt.encode()),
    )


def _object(value: Any, what: str, profile: str = "trust profile") -> dict[str, Any]:
    if not isinstance(value, dict):
        raise LaunchDeliveryError(f"{profile}: {what} must be a JSON object")
    return value


def trusted_claude_json(existing: bytes | None, cwd: str) -> bytes:
    """A new ``.claude.json`` that trusts ``cwd``; the input and its other keys are kept."""
    if existing is None:
        doc: dict[str, Any] = {}
    else:
        try:
            doc = _object(json.loads(existing), "the home seed .claude.json")
        except (ValueError, UnicodeDecodeError):
            raise LaunchDeliveryError("trust profile: .claude.json is not valid JSON") from None
    projects = _object(doc.get("projects", {}), "projects")
    entry = _object(projects.get(cwd, {}), "the project entry")
    merged = {
        **doc,
        "hasCompletedOnboarding": True,
        "projects": {**projects, cwd: {**entry, "hasTrustDialogAccepted": True}},
    }
    return json.dumps(merged, indent=2, sort_keys=True).encode()


def bypass_claude_settings(existing: bytes | None) -> bytes:
    """A new ``.claude/settings.json`` that skips the bypass-mode consent dialog.

    Claude Code shows a blocking "Bypass Permissions mode" warning unless the user
    settings carry ``skipDangerousModePermissionPrompt``; a view-only pane cannot answer
    it. The input and its other keys are kept.
    """
    profile = "permission profile"
    if existing is None:
        doc: dict[str, Any] = {}
    else:
        try:
            doc = _object(json.loads(existing), "the home seed settings.json", profile)
        except (ValueError, UnicodeDecodeError):
            raise LaunchDeliveryError(f"{profile}: settings.json is not valid JSON") from None
    merged = {**doc, "skipDangerousModePermissionPrompt": True}
    return json.dumps(merged, indent=2, sort_keys=True).encode()
