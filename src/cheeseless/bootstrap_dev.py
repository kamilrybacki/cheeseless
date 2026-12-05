"""``cheeseless dev``: the host command that drives one dev lineage (ADR 0013).

This module only *sequences*. It asks :mod:`cheeseless.app.dev_flow` who runs next and
what the phase requires, then hands the session to the existing composition root
(``host_session``) with the role and flags that phase allows. Nothing here decides a
trust question: the domain refuses a move out of order, and the phase decides the role.
An agent can reach none of it.

Stopping points, on purpose:

* the spec phase ends when the agent calls ``spec_done`` (the host store records it);
* the tests phase needs a reference attempt, which ADR 0014 runs as its own host process
  (``cheeseless dev-reference``), so this command reports what to run next rather than
  nesting a second sandbox;
* the implement phase is a fresh implementer with no reference and no author session.

Exit codes: 0 the phase's session ended normally, 1 a refusal or a failed session,
2 usage.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from cheeseless.app.author_snapshot import clear_author_tree
from cheeseless.app.dev_flow import (
    CREDENTIAL_VAR,
    DevFlowError,
    FreezeRecords,
    PhaseStart,
    adopt_freeze,
    author_tree_open,
    reference_ready,
    require_clean_tree,
    require_token,
    start_phase,
)
from cheeseless.app.dev_session import open_session
from cheeseless.app.first_prompt import coder_prompt
from cheeseless.bootstrap import (
    LaunchOptions,
    _signals_raise,
    _state_home,
    _Terminated,
    build_context,
    check_launch_credentials,
    host_session,
    resolve_cli_plan,
)
from cheeseless.domain.dev_session import DevPhase, DevSessionError, DevState
from cheeseless.domain.egress_policy import PolicyError
from cheeseless.domain.launcher import LauncherProfileError
from cheeseless.pane_layout import PaneRole, panes_event_line
from cheeseless.ports.dev_session import DevSessionStore
from cheeseless.ports.reference_attempt import ReferenceAttemptStore
from cheeseless.session_options import SessionOptionError

# Only the author interviews the user, so only it needs the user's own CLI credential.
_AUTHOR_ROLE = "author"


def _emit(args: argparse.Namespace, payload: dict[str, Any], text: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(payload, sort_keys=True))
    else:
        print(text)


def _next_instruction(start: PhaseStart, lineage: str) -> str:
    if start.reference:
        return (
            "run the reference for this spec, then resume:\n"
            f"  cheeseless dev-reference --lineage {lineage} "
            f"--spec-digest {start.spec_digest} -- <reference agent>"
        )
    if start.role == _AUTHOR_ROLE:
        return "the author interviews you and writes the spec; the phase ends on /spec-done"
    return "the implementer works against the frozen gate; it never sees the tests"


def _drop_stale_author_tree(store: Any, lineage: str, generation: str, *, resume: bool) -> None:
    """Keep the saved author tree only for a `--resume` of a lineage that is still authoring.

    A fresh start, an abort followed by a new start, and an adopted freeze all invalidate it;
    an error here stops the start rather than risk restoring a stale draft.
    """
    if resume and author_tree_open(cast(FreezeRecords, store), lineage, generation):
        return

    def same_generation() -> bool:
        # Under the snapshot lock: a stale preflight must not delete a newer generation's draft.
        current = store.dev_state(lineage)
        return current is not None and current.generation == generation

    try:
        clear_author_tree(Path(store.root), lineage, allowed=same_generation)
    except OSError as exc:
        raise DevFlowError(f"could not clear the saved author tree: {type(exc).__name__}") from exc


def _preflight(
    args: argparse.Namespace, agent: Sequence[str] | None
) -> tuple[str, DevState, PhaseStart, DevSessionStore]:
    """Everything that must hold before a phase is staged; raises ``DevFlowError``."""
    lineage = args.lineage
    ctx = build_context(getattr(args, "state_dir", None), None)
    require_clean_tree(ctx.repo.is_clean)
    if not agent:
        raise DevFlowError("no agent command: put it after --, e.g. `cheeseless dev -- claude`")
    store = cast(DevSessionStore, ctx.store)
    state, _target = open_session(store, lineage, resume=bool(args.resume))
    # A freeze approved through `freeze --approve` is recorded on the authoring side only;
    # adopt it here so a resumed lineage leaves the tests phase (ADR 0009, ADR 0013).
    state = adopt_freeze(cast(FreezeRecords, ctx.store), lineage)
    _drop_stale_author_tree(ctx.store, lineage, state.generation, resume=bool(args.resume))
    start = start_phase(store, lineage)
    if start.generation != state.generation:
        raise DevFlowError("the dev session was restarted while it was being prepared")
    if start.role == _AUTHOR_ROLE and getattr(args, "launcher", None) is None:
        # A bare `-- cmd` launch keeps the historical credential: the author's token comes
        # from the environment only (ADR 0013). A named launcher declares its own
        # `credential_env`, already required (by name, never value) when its plan resolved.
        require_token(os.environ.get(CREDENTIAL_VAR))
    return lineage, state, start, store


def run_dev_command(args: argparse.Namespace, agent: Sequence[str] | None) -> int:
    """Drive one dev phase. ``agent`` is the argv after ``--``, as for ``session``."""
    try:
        agent, agent_model, options = resolve_cli_plan(args, agent, check_credentials=False)
    except (SessionOptionError, PolicyError, LauncherProfileError) as exc:
        print(f"dev: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"dev: {exc}", file=sys.stderr)
        return 1
    try:
        lineage, state, start, store = _preflight(args, agent)
    except DevFlowError as exc:
        print(f"dev: {exc}", file=sys.stderr)
        return 1
    except DevSessionError as exc:
        print(f"dev: {exc}", file=sys.stderr)
        return 1

    if not start.reference and getattr(args, "launcher", None) is not None:
        # Credentials are needed only where an agent starts: the tests phase launches none.
        try:
            check_launch_credentials(args.launcher, options)
        except LauncherProfileError as exc:
            print(f"dev: {exc}", file=sys.stderr)
            return 2

    _emit(
        args,
        {
            "lineage": lineage,
            "phase": state.phase.value,
            "role": start.role,
            "spec_digest": start.spec_digest,
            "reference_required": start.reference,
        },
        f"{lineage}: {state.phase.value} phase, running the {start.role}\n"
        + _next_instruction(start, lineage),
    )
    if start.reference:
        return _tests_phase(args, lineage, start, store)
    return _run_session(args, start, list(agent or ()), lineage, store, agent_model, options)


def _tests_phase(
    args: argparse.Namespace, lineage: str, start: PhaseStart, store: DevSessionStore
) -> int:
    """The tests phase cannot close without a done reference (ADR 0013 point 3).

    The reference is its own host process (ADR 0014), so this reports the next command
    rather than nesting a second sandbox. It still never approves a freeze: the automatic
    approval needs a per-proposal `StrengthReview`, and nothing in this phase has run a
    reviewer yet. `cheeseless freeze --approve … --auto` is where that gate applies
    (ADR 0015, D13-6a).
    """
    digest = start.spec_digest or ""
    try:
        ready = reference_ready(cast(ReferenceAttemptStore, store), lineage, digest)
    except DevFlowError as exc:
        print(f"dev: {exc}\n{_next_instruction(start, lineage)}", file=sys.stderr)
        return 1
    _emit(
        args,
        {
            "lineage": lineage,
            "reference_ready": ready,
            "spec_digest": digest,
            "strength_review": (
                "cheeseless strength-review --run --task <proposal> "
                "--author-model <as launched> --reviewer-model <as launched> -- <reviewer agent>"
            ),
        },
        "the reference is done for this spec:\n"
        "  1. `cheeseless freeze` freezes the tests directly, unless an approval is "
        "pending; `cheeseless freeze --approve <proposal> --auto` is the path that needs a "
        "strength review, and it refuses without one the host ran itself\n"
        "  2. `cheeseless strength-review --run --task <proposal> --author-model ... "
        "--reviewer-model ... -- <reviewer agent>` has another vendor review the tests, and "
        "refuses to record anything if the reviewer writes no verdict",
    )
    return 0 if ready else 1


def _phase_of(store: DevSessionStore, lineage: str) -> str:
    state = store.dev_state(lineage)
    return state.phase.value if state is not None else "unknown"


_PANE_ROWS, _PANE_COLS = 24, 80
_PANE_OF_ROLE = {"author": PaneRole.TEST_WRITER, "implementer": PaneRole.CODER}


def _coder_first_prompt(role: str, options: LaunchOptions) -> str | None:
    """The implementer's first prompt, only for a launcher that asked for one."""
    return coder_prompt() if role == "implementer" and options.initial_prompt else None


def _run_paned_session(
    args: argparse.Namespace,
    start: PhaseStart,
    agent: Sequence[str],
    lineage: str,
    agent_model: str,
    options: LaunchOptions,
) -> tuple[int, bool]:
    """Run the agent on a pty behind a host relay and wait for it to end; returns its status.

    The ``panes`` event goes to stderr, never to ``dev-events``: that stream is a closed,
    byte-scanned schema with no paths in it (ADR 0019). The pane is announced before the
    wait so a viewer can attach while the agent runs.
    """
    pane = _PANE_OF_ROLE.get(start.role)
    if pane is None:
        raise ValueError(f"the {start.role} phase has no pane")
    state_dir = getattr(args, "state_dir", None)
    with host_session(
        state_dir=state_dir,
        agent_command=list(agent),
        role=start.role,
        dev_lineage=start.dev_lineage,
        dev_generation=start.generation,
        resume_author=bool(getattr(args, "resume", False)),
        agent_model=agent_model,
        agent_pty=(_PANE_ROWS, _PANE_COLS),
        pane_lineage=lineage,
        first_prompt=_coder_first_prompt(start.role, options),
        **options.host_kwargs(),
    ) as info:
        print(
            panes_event_line(_state_home(state_dir), lineage, (pane,)), file=sys.stderr, flush=True
        )
        return _wait_agent(info)


def _wait_agent(info: dict[str, Any]) -> tuple[int, bool]:
    """``(exit status, blocked)``; an interrupt from the operator is a clean stop.

    ``blocked`` is the host's DLP flag: the egress filter refused something the agent sent.
    """
    try:
        status = int(info["agent_proc"].wait())
    except KeyboardInterrupt:
        status = 0
    blocked = info.get("blocked")
    return status, bool(blocked is not None and blocked.is_set())


def _run_session(
    args: argparse.Namespace,
    start: PhaseStart,
    agent: Sequence[str],
    lineage: str,
    store: DevSessionStore,
    agent_model: str = "",
    options: LaunchOptions | None = None,
) -> int:
    """Launch the one session this phase allows, with the flags that phase grants.

    ``dev_lineage`` is set only for an author, and that one flag is what gives the agent
    ``spec_done``; the implementer is started fresh and never inherits a session id.
    """
    options = options or LaunchOptions()
    try:
        with _signals_raise():
            return _run_session_inner(args, start, agent, lineage, store, agent_model, options)
    except _Terminated as exc:
        print(f"dev: terminated by signal {exc.signum}; cleaned up", file=sys.stderr)
        return 128 + exc.signum


def _run_session_inner(
    args: argparse.Namespace,
    start: PhaseStart,
    agent: Sequence[str],
    lineage: str,
    store: DevSessionStore,
    agent_model: str,
    options: LaunchOptions,
) -> int:
    try:
        if getattr(args, "panes", False):
            status, blocked = _run_paned_session(args, start, agent, lineage, agent_model, options)
        else:
            with host_session(
                state_dir=getattr(args, "state_dir", None),
                agent_command=list(agent),
                role=start.role,
                dev_lineage=start.dev_lineage,
                dev_generation=start.generation,
                resume_author=bool(getattr(args, "resume", False)),
                agent_model=agent_model,
                **options.host_kwargs(),
            ) as info:
                status, blocked = _wait_agent(info)
        if blocked:
            # Mirror `session`: a blocked egress is a failure even when the agent exits 0.
            print(
                "dev: the egress filter blocked a request; the session is not clean",
                file=sys.stderr,
            )
            return 1
        if status != 0:
            # Only the status: the agent's pty output never reaches the host's stderr.
            print(f"dev: the agent exited with status {status}", file=sys.stderr)
            return 1
        if start.role == "implementer":
            _emit(
                args,
                {"lineage": lineage, "phase": _phase_of(store, lineage)},
                _implement_report(store, lineage),
            )
    except (ValueError, RuntimeError) as exc:
        print(f"dev: {exc}", file=sys.stderr)
        # A refused launch option is a usage error, as it is for `session`.
        refused = options.given and isinstance(exc, SessionOptionError)
        return 2 if refused else 1
    except DevSessionError as exc:
        print(f"dev: {exc}", file=sys.stderr)
        return 1
    return 0


def _implement_report(store: DevSessionStore, lineage: str) -> str:
    """What the implement phase did, including the count that will force a re-freeze."""
    state = store.dev_state(lineage)
    if state is None:
        return ""
    if state.needs_refreeze:
        return (
            f"the holdout failed {state.holdout_failures} times: re-freeze with the author "
            "or abort; the gate will not judge again"
        )
    if state.phase is DevPhase.DONE:
        return "the implement phase passed: the dev session is done"
    return f"{state.phase.value} phase ({state.holdout_failures} holdout failures so far)"


__all__ = ["run_dev_command"]
