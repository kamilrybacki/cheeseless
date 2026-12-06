"""Command-line adapter (host CLI and agent-facing ``--json``)."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cheeseless import __version__
from cheeseless.adapters.inbound.cli import operator_pane
from cheeseless.adapters.inbound.mapping import agent_view_to_dict, result_to_dict
from cheeseless.adapters.inbound.timeouts import MCP_GATE_TIMEOUT
from cheeseless.app.authoring import (
    AuthorError,
    AuthorStore,
    approve_freeze,
    auto_approve_freeze,
    configure_auto_freeze,
    proposal_id_for,
    record_reference,
    record_strength_review,
    recover_approval,
    reference_failed,
    run_strength_review,
    start_reference,
)
from cheeseless.app.contract import empty_contract_warning
from cheeseless.app.dispute import configure_disputes, list_disputes, resolve_dispute
from cheeseless.app.dlp import scanner_for
from cheeseless.app.freeze import FreezeError, read_contract
from cheeseless.app.gate_run import gate_run
from cheeseless.app.launching import resolve_launch
from cheeseless.app.promote import PromoteRejected, promote, promote_author
from cheeseless.app.status import status
from cheeseless.domain.authoring import AuthoringError
from cheeseless.domain.budget import Pool
from cheeseless.domain.dispute import DEFAULT_CAP, DisputeRecord
from cheeseless.domain.launcher import Launcher, LauncherError
from cheeseless.domain.limits import DEFAULT, ContractLimits
from cheeseless.domain.presence import PresenceRefused
from cheeseless.domain.result import Result
from cheeseless.pane_layout import PaneRole
from cheeseless.ports.launchers import LauncherCatalog
from cheeseless.ports.presence import PresenceProof
from cheeseless.ports.repository import Repository, SnapshotRejected
from cheeseless.ports.runner import SuiteRunner
from cheeseless.ports.sandbox import AuthorSandbox, Sandbox
from cheeseless.ports.store import Store, StoreError


@dataclass
class Context:
    repo: Repository
    runner: SuiteRunner
    sandbox: Sandbox
    store: Store
    # The contained author runner; approval runs author-proposed tests only through it.
    author_sandbox: AuthorSandbox | None = None
    # Wired by the bootstrap: runs a reviewer session for `strength-review --run`. The CLI
    # cannot import the bootstrap, so the launch seam arrives as a callable.
    reviewer_launch: (
        Callable[[Sequence[str], str, str], Callable[[str], tuple[bool | None, str]]] | None
    ) = None
    # The operator's trusted launcher declarations (`--launcher NAME`).
    launchers: LauncherCatalog | None = None
    # Wired by the bootstrap: the controlling-terminal challenge for attended decisions
    # (ADR 0017). Absent means every attended decision is refused, never skipped.
    presence: PresenceProof | None = None
    # The operator's contract limits (ADR 0021); the working tree is validated with them.
    limits: ContractLimits = DEFAULT


def split_agent_argv(argv: Sequence[str]) -> tuple[list[str], list[str] | None]:
    """Split ``argv`` at the first ``--``: (options, agent command or ``None``)."""
    items = list(argv)
    if "--" not in items:
        return items, None
    cut = items.index("--")
    return items[:cut], items[cut + 1 :]


LAUNCHER_HELP = (
    "Run the command and record the model declared for NAME in the operator's launchers.toml "
    "(see README). Without it the launch records no model, so it cannot satisfy the "
    "unattended-freeze vendor check."
)


def _add_session_parser(sub: Any) -> None:
    ses = sub.add_parser(
        "session",
        help="Run a real coding-agent CLI in the sandbox: session [options] -- AGENT [ARGS...]",
    )
    ses.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)
    ses.add_argument("--task", default=None)
    ses.add_argument(
        "--role",
        choices=("author", "reference", "implementer"),
        default="implementer",
        help="Session role, bound by the host at launch (default: implementer).",
    )
    ses.add_argument("--launcher", default=None, metavar="NAME", help=LAUNCHER_HELP)
    ses.add_argument("--profile", choices=("local", "ci"), default="local")
    ses.add_argument("--timeout", type=float, default=300.0)
    _add_launch_options(ses)
    ses.add_argument(
        "--evidence-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help="New directory outside the repo; HOME and the projection list are copied into it.",
    )
    ses.add_argument(
        "--projection",
        type=Path,
        default=None,
        metavar="DIR",
        help="Empty or absent directory outside the repo; kept after the session for promote.",
    )


MAX_RELAY_WAIT_SECONDS = 600.0


def _wait_seconds(text: str) -> float:
    """`pane-relay --wait`: a finite number of seconds in (0, 600]."""
    try:
        seconds = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("--wait takes a number of seconds") from None
    if not math.isfinite(seconds) or not 0 < seconds <= MAX_RELAY_WAIT_SECONDS:
        raise argparse.ArgumentTypeError(
            f"--wait must be more than 0 and at most {MAX_RELAY_WAIT_SECONDS:g} seconds"
        )
    return seconds


def _add_launch_options(parser: argparse.ArgumentParser) -> None:
    """Launch options shared by session, dev and dev-reference."""
    parser.add_argument("--egress-policy", type=Path, default=None, metavar="FILE")
    parser.add_argument("--ro", type=Path, action="append", default=[], metavar="PATH")
    parser.add_argument("--home-seed", action="append", default=[], metavar="REL=SRC")
    parser.add_argument("--env", action="append", default=[], metavar="KEY=VALUE")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cheeseless", description="Black-box quality gate for coding agents."
    )
    parser.add_argument("--version", action="version", version=f"cheeseless {__version__}")
    parser.add_argument("--state-dir", type=Path, default=None)
    parser.add_argument(
        "--toolchain",
        default=None,
        metavar="NAME",
        help="Operator toolchain (toolchains.toml) mounted read-only into the build and "
        "candidate sandboxes. Overrides CHEESELESS_TOOLCHAIN and the file's `default`.",
    )
    sub = parser.add_subparsers(dest="command")

    freeze = sub.add_parser("freeze", help="Freeze acceptance tests for the current repo.")
    freeze.add_argument("--baseline", default=None)
    freeze.add_argument(
        "--yes",
        action="store_true",
        help="Answer the prompt without waiting for input. The freeze still goes through "
        "the unattended gate (`--approve <id> --auto`): opt-in, observed review, crosscheck.",
    )
    freeze.add_argument(
        "--approve",
        metavar="PROPOSAL_ID",
        default=None,
        help="Host only: approve a proposed freeze (ADR 0009).",
    )
    freeze.add_argument("--as", dest="actor", default=None, help="Who approves (with --approve).")
    freeze.add_argument(
        "--no-reference",
        action="store_true",
        help="Waive the reference crosscheck; needs --reason.",
    )
    freeze.add_argument("--reason", default="", help="Why the crosscheck is waived.")
    freeze.add_argument(
        "--auto",
        action="store_true",
        help="Host only: the automatic approval, needing a stored strength review (ADR 0015).",
    )
    freeze.add_argument(
        "--allow-auto",
        action="store_true",
        help="Opt this project in to unattended freeze (ledger decision B).",
    )
    freeze.add_argument(
        "--no-allow-auto",
        action="store_true",
        help="Withdraw the opt-in; unattended freeze stops working immediately.",
    )
    freeze.add_argument("--json", action="store_true")

    pane = sub.add_parser(
        "operator-pane",
        help="Operator terminal only: one attended decision, then exit (ADR 0033).",
    )
    psub = pane.add_subparsers(dest="pane_command", required=True)
    psub.add_parser("approve", help="Approve the freeze that the current head would produce.")
    psub.add_parser("allow-auto", help="Opt this project in to unattended freeze.")

    ref = sub.add_parser("reference", help="Host only: reference-session bookkeeping.")
    rsub = ref.add_subparsers(dest="reference_command")
    for name, text in (
        ("record", "Snapshot a reference worktree for the current spec."),
        ("failed", "Record that a reference session failed (blocks the task)."),
        ("retry", "Start a reference retry (at most two)."),
    ):
        rp = rsub.add_parser(name, help=text)
        rp.add_argument("--source", default=None, help="Commit or tree with the contract.")
        rp.add_argument("--json", action="store_true")
        if name == "record":
            rp.add_argument("--worktree", type=Path, required=True)

    review = sub.add_parser(
        "strength-review", help="Host only: record another vendor's review of a proposal."
    )
    review.add_argument("--task", required=True, help="The proposal (task) id.")
    verdict = review.add_mutually_exclusive_group(required=False)
    verdict.add_argument("--passed", action="store_true", help="The review found the tests sound.")
    verdict.add_argument("--failed", action="store_true", help="The review did not.")
    review.add_argument(
        "--author-model",
        required=False,
        default=None,
        help="The model that wrote the tests. Checked against the host's launch record, "
        "which is what the vendor is taken from; omit it and the record alone decides.",
    )
    review.add_argument(
        "--reviewer-model",
        default=None,
        help="A label for the model that reviewed them. Needed to record a review by hand; "
        "with --run it is only checked against --launcher and never recorded as the launch.",
    )
    review.add_argument("--launcher", default=None, metavar="NAME", help=LAUNCHER_HELP)
    review.add_argument(
        "--run",
        action="store_true",
        help="Run the reviewer session first and record the verdict it writes.",
    )
    review.add_argument(
        "reviewer_command",
        nargs=argparse.REMAINDER,
        help="The reviewer agent, after --, e.g. `--run -- claude -p`.",
    )
    review.add_argument("--json", action="store_true")

    auth = sub.add_parser("author", help="Host only: authoring lifecycle recovery.")
    asub = auth.add_subparsers(dest="author_command")
    rec = asub.add_parser(
        "recover", help="Clear an approval reservation whose approver died (refuses if alive)."
    )
    rec.add_argument("--task", required=True, help="The proposal (task) id.")
    rec.add_argument("--as", dest="actor", default=None, help="Who recovers (audit log).")
    rec.add_argument("--json", action="store_true")

    run = sub.add_parser("run", help="Run the gate against a candidate worktree.")
    run.add_argument("--worktree", type=Path, default=None)
    run.add_argument("--task", default=None)
    run.add_argument("--profile", choices=("local", "ci"), default="local")
    run.add_argument("--timeout", type=float, default=300.0)
    run.add_argument("--json", action="store_true")

    st = sub.add_parser("status", help="Show the latest verified result.")
    st.add_argument("--task", default=None)
    st.add_argument("--worktree", type=Path, default=None)
    st.add_argument("--json", action="store_true")

    prom = sub.add_parser(
        "promote",
        help="Promote an evaluated tree to gate/<task>, or with --role author to spec/<lineage>.",
    )
    prom.add_argument(
        "--role",
        choices=("implementer", "author"),
        default="implementer",
        help="implementer: gate/<task>; author: spec/<lineage> (ledger Q3; acceptance/ only).",
    )
    prom.add_argument("--worktree", type=Path, default=None)
    prom.add_argument("--task", default=None)
    prom.add_argument("--approve", action="append", default=[])
    prom.add_argument("--json", action="store_true")

    doc = sub.add_parser("doctor", help="Check for stray hidden material.")
    doc.add_argument("--json", action="store_true")

    dsp = sub.add_parser(
        "disputes",
        help="Host only: list disputes. The note is untrusted and hidden unless --show-note.",
    )
    dsp.add_argument("--json", action="store_true")
    dsp.add_argument("--show-note", action="store_true")

    dis = sub.add_parser("dispute", help="Host only: resolve a dispute or set the policy.")
    dsub = dis.add_subparsers(dest="dispute_command")
    res = dsub.add_parser("resolve", help="Record the outcome of one dispute, once.")
    res.add_argument("dispute_id")
    outcome = res.add_mutually_exclusive_group(required=True)
    outcome.add_argument("--upheld", action="store_true")
    outcome.add_argument("--rejected", action="store_true")
    res.add_argument("--as", dest="actor", required=True, metavar="ACTOR")
    res.add_argument("--json", action="store_true")
    cfg = dsub.add_parser("config", help="Enable or disable disputes and set the lineage cap.")
    toggle = cfg.add_mutually_exclusive_group(required=True)
    toggle.add_argument("--enable", action="store_true")
    toggle.add_argument("--disable", action="store_true")
    cfg.add_argument("--cap", type=int, default=None, help="Disputes allowed per lineage.")
    cfg.add_argument("--json", action="store_true")

    relay = sub.add_parser(
        "pane-relay", help="Attach this terminal to a reference pane relay (host-side)."
    )
    target = relay.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--socket",
        type=Path,
        default=None,
        help="Relay socket path. A view-only relay (reference, coder) disconnects a client "
        "that is not --view on its first frame.",
    )
    target.add_argument(
        "--role",
        choices=[role.value for role in PaneRole],
        default=None,
        help="Attach to this role's pane of --lineage (the socket is resolved from the state dir).",
    )
    relay.add_argument("--lineage", default=None, help="Lineage of the pane (with --role).")
    relay.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)
    relay.add_argument(
        "--view",
        action="store_true",
        help="With --socket: attach as a read-only viewer "
        "(a --role pane takes its mode from the role).",
    )
    relay.add_argument(
        "--wait",
        type=_wait_seconds,
        default=None,
        metavar="SECONDS",
        help=f"If the socket does not exist yet, poll for it for up to SECONDS "
        f"(0 < SECONDS <= {MAX_RELAY_WAIT_SECONDS:g}), then connect; exit 3 if it never appears.",
    )

    devref = sub.add_parser(
        "dev-reference",
        help="Host only: run one dev reference attempt and snapshot it "
        "(dev-reference [options] -- AGENT [ARGS...]).",
    )
    devref.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)
    devref.add_argument("--lineage", required=True, help="The open dev lineage.")
    devref.add_argument("--spec-digest", required=True, help="Spec digest of the attempt.")
    devref.add_argument("--source", default=None, help="Commit with the contract (default HEAD).")
    devref.add_argument(
        "--task",
        default=None,
        help="Pre-freeze placeholder task id (default: 64 zeros).",
    )
    devref.add_argument("--headless", action="store_true", help="Force the no-pane fallback.")
    devref.add_argument("--timeout", type=float, default=1800.0)
    devref.add_argument("--rows", type=int, default=24)
    devref.add_argument("--cols", type=int, default=80)
    devref.add_argument("--attempt", default=None, help="Attempt id (default: generated).")
    devref.add_argument("--launcher", default=None, metavar="NAME", help=LAUNCHER_HELP)
    _add_launch_options(devref)
    devref.add_argument("--json", action="store_true")

    devcancel = sub.add_parser(
        "dev-reference-cancel",
        help="Host only: cancel a running dev reference attempt "
        "(dev-reference-cancel --lineage L [--attempt ID]).",
    )
    devcancel.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)
    devcancel.add_argument("--lineage", required=True, help="The dev lineage of the attempt.")
    devcancel.add_argument(
        "--attempt", default=None, help="Attempt id (default: the lineage's running attempt)."
    )
    devcancel.add_argument("--json", action="store_true")

    dev = sub.add_parser(
        "dev",
        help="Host only: drive spec, tests and code in one session "
        "(dev [options] -- AGENT [ARGS...]).",
    )
    dev.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)
    dev.add_argument("--lineage", required=True, help="The dev lineage to drive.")
    dev.add_argument("--resume", action="store_true", help="Continue the open session.")
    dev.add_argument(
        "--headless-reference",
        action="store_true",
        help="Run the reference without a tmux pane (the no-tmux fallback).",
    )
    dev.add_argument("--reference-timeout", type=float, default=1800.0)
    dev.add_argument("--launcher", default=None, metavar="NAME", help=LAUNCHER_HELP)
    _add_launch_options(dev)
    dev.add_argument(
        "--panes",
        action="store_true",
        help="Run the phase's agent on a host-owned pty and announce its pane relay "
        "as a `panes` event on stderr (ADR 0019).",
    )
    dev.add_argument("--json", action="store_true")

    devev = sub.add_parser(
        "dev-events",
        help="Host only: read-only NDJSON view of a dev lineage's phase (no writes).",
        description="Read-only NDJSON view of a dev lineage's phase. --once exits 0 after one "
        "snapshot, 1 after an error line, 3 (no output) for a lineage with no state. --follow "
        "waits for the lineage to appear, so a viewer can start first; it then streams until "
        "a terminal phase (0) or an error line (1, also if the state vanishes).",
    )
    devev.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)
    devev.add_argument("--lineage", required=True, help="The dev lineage to observe.")
    mode = devev.add_mutually_exclusive_group()
    mode.add_argument(
        "--once",
        action="store_true",
        help="Print one snapshot and exit (default); exit 3 if the lineage is unknown.",
    )
    mode.add_argument(
        "--follow",
        action="store_true",
        help="Wait for the lineage, then stream changes until a terminal phase.",
    )
    devev.add_argument("--interval", type=float, default=1.0, help="Seconds between polls.")

    lineages = sub.add_parser(
        "dev-lineages",
        help="Host only: read-only JSON list of this repository's dev lineages (no writes).",
        description="Print one JSON line listing this repository's dev lineages, newest "
        "first (at most 100), each with its stage and last update time. Exit 0 for a list "
        "(an empty one included), 1 with a fixed error line when the store cannot be read, "
        "2 for bad usage or outside a git repository.",
    )
    lineages.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)

    gate = sub.add_parser(
        "gate-report",
        help="Host only: read-only gate-report-v1 JSON line for a dev lineage (no writes).",
        description="Print exactly one gate-report-v1 JSON line: the lineage's latest gate "
        "verdict (PASS, FAIL, NONE or UNVERIFIED) as criterion ids and pass/fail only. The "
        "stored result's HMAC is verified first; BLOCKED and any non-PASS result report as "
        "FAIL, and a result that cannot be verified reports UNVERIFIED. Exit 0 for a report "
        "line (NONE and UNVERIFIED included), 1 with a fixed error line when the store cannot "
        "be read, 2 for bad usage or outside a git repository.",
    )
    gate.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)
    gate.add_argument("--lineage", required=True, help="The dev lineage to report on.")

    rev = sub.add_parser(
        "role-events",
        help="Host only: read-only role-event-v1 NDJSON view of one role's transcript (no writes).",
        description="Print the stored role-event-v1 lines of a lineage's test-writer or coder "
        "(message, tool_call, tool_result and status events; redacted and bounded when stored). "
        "Without --follow it prints the newest --limit events and exits 0, or 3 (no output) when "
        "no log exists yet. --follow waits for the log, replays the newest --limit events, then "
        "streams new ones until the role exits (0) or the log cannot be read (1).",
    )
    rev.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)
    rev.add_argument("--lineage", required=True, help="The dev lineage to observe.")
    rev.add_argument("--role", required=True, choices=("test-writer", "coder"))
    rev.add_argument("--follow", action="store_true", help="Stream new events as they arrive.")
    rev.add_argument("--interval", type=float, default=1.0, help="Seconds between polls.")
    rev.add_argument("--limit", type=int, default=500, help="Newest events to print first.")

    uds = sub.add_parser("serve-uds", help="Run the verifier UDS server for one session.")
    uds.add_argument("--socket", type=Path, default=None)
    uds.add_argument("--state-dir", type=Path, default=argparse.SUPPRESS)
    uds.add_argument("--task", default=None)
    uds.add_argument("--worktree", type=Path, default=None)
    uds.add_argument("--profile", choices=("local", "ci"), default="local")
    uds.add_argument("--timeout", type=float, default=300.0)
    uds.add_argument("--tool-version", default="0.1.0")
    uds.add_argument(
        "--role",
        choices=("implementer", "author"),
        default="implementer",
        help="Session role; an author session serves only the author routes.",
    )
    uds.add_argument(
        "--pidns-fd",
        type=int,
        default=None,
        help="Inherited FD for the agent sandbox PID namespace (required to accept peers).",
    )

    mcp = sub.add_parser("serve-mcp", help="Run the cheeseless MCP server over stdio.")
    mcp.add_argument("--uds-socket", type=Path, required=True)
    mcp.add_argument("--task", default=None)
    mcp.add_argument("--timeout", type=float, default=MCP_GATE_TIMEOUT)
    mcp.add_argument(
        "--disputes",
        action="store_true",
        help="List gate_dispute (the verifier still enforces the host's dispute policy).",
    )
    mcp.add_argument(
        "--author",
        action="store_true",
        help="List the author tools (check, crosscheck, propose); never approve.",
    )
    mcp.add_argument(
        "--role",
        choices=("author", "reference", "implementer"),
        default="implementer",
        help="Session role baked at launch; the verifier re-checks it against the store.",
    )

    export = sub.add_parser("ci-export", help="Write the secret CI bundle (0600, never printed).")
    export.add_argument("--out", type=Path, required=True)
    export.add_argument(
        "--budget-repo",
        required=True,
        help="OWNER/NAME of the private CI budget ledger repository.",
    )
    export.add_argument(
        "--budget-root",
        required=True,
        help="Commit SHA of the seed commit on cheeseless/budget/<lineage>.",
    )

    chk = sub.add_parser(
        "ci-bundle-check",
        help="Host-only: exit 1 if the bundle predates a later dispute (re-export it).",
    )
    chk.add_argument("--bundle-file", type=Path, default=None)

    cij = sub.add_parser("ci-judge", help="Judge a PR head in CI; prints only the public verdict.")
    cij.add_argument("--base", required=True)
    cij.add_argument("--head", required=True)
    cij.add_argument("--bundle-file", type=Path, default=None)
    cij.add_argument("--timeout", type=float, default=300.0)
    cij.add_argument("--json", action="store_true")

    cib = sub.add_parser(
        "ci-branch",
        help="Check a PR's branch class and changed paths (gate/ vs spec/); no verdict.",
    )
    cib.add_argument("--branch", required=True, help="The PR head branch name.")
    cib.add_argument("--base", required=True)
    cib.add_argument("--head", required=True)
    cib.add_argument("--json", action="store_true")
    cib.add_argument(
        "--check-payload",
        action="store_true",
        help="Print the branch-policy check-run body (JSON); the outcome is in 'conclusion'.",
    )
    cib.add_argument(
        "--no-author-check",
        action="store_true",
        help="Skip the author check: no sandbox, no PR content is executed (status unavailable).",
    )
    cib.add_argument(
        "--author-output",
        default="",
        help="Append 'author=<pass|fail|unavailable>' to this file (a job output) for spec/.",
    )

    cir = sub.add_parser(
        "ci-route",
        help="Validate the live PR (JSON list on stdin) and print which checks it gets.",
    )
    cir.add_argument("--head", required=True, help="The head commit SHA being checked.")
    cir.add_argument("--default-branch", required=True)
    cir.add_argument("--repo", required=True, help="owner/name of the judged repository.")

    cig = sub.add_parser(
        "ci-gate",
        help="Fold the branch-policy payload and judge result into the check bodies to publish.",
    )
    cig.add_argument("--head", required=True, help="The head commit SHA being checked.")
    cig.add_argument("--branch-class", required=True, help="Class from ci-route (gate, spec, ...).")
    cig.add_argument("--policy", required=True, help="Path to the ci-branch --check-payload JSON.")
    cig.add_argument("--judge-code", default="", help="Exit code of ci-judge (gate/ only).")
    cig.add_argument("--verdict", default="", help="Path to the ci-judge --json output.")
    cig.add_argument("--current-base", default="", help="Default-branch tip now (gate/ freshness).")
    cig.add_argument(
        "--author",
        default="",
        help="The evaluate job's author status; only exact pass/fail/unavailable is believed.",
    )
    cig.add_argument(
        "--evaluate-result",
        default="",
        help="The evaluate job result; anything but success makes the author status unavailable.",
    )
    cig.add_argument(
        "--guards-ok",
        choices=("true", "false"),
        required=True,
        help="false when an upstream job did not end as expected; forces a failure.",
    )

    init = sub.add_parser(
        "ci-budget-init",
        help="Seed the CI budget ledger branch once; prints the root for ci-export.",
    )
    init.add_argument(
        "--budget-repo",
        required=True,
        help="OWNER/NAME of the private CI budget ledger repository.",
    )
    init.add_argument(
        "--repo-id",
        required=True,
        help="Numeric GitHub repository id of the judged repo (GITHUB_REPOSITORY_ID).",
    )

    _add_session_parser(sub)
    return parser


def _print_json(obj: object) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True))


def _author_store(ctx: Context) -> AuthorStore:
    return ctx.store  # type: ignore[return-value]


def _emit(args: argparse.Namespace, payload: dict[str, object], text: str) -> None:
    if args.json:
        _print_json(payload)
    else:
        print(text)


def _launcher_for(ctx: Context, name: str | None) -> Launcher | None:
    """The configured launcher called ``name``, or ``None`` when none was asked for."""
    if name is None:
        return None
    if ctx.launchers is None:
        raise LauncherError("launchers are not available in this context")
    return ctx.launchers.get(name)


def _cmd_strength_review(args: argparse.Namespace, ctx: Context) -> int:
    """Record a review the host ran. This stores evidence; it never approves anything."""
    store = _author_store(ctx)
    launch = None
    if args.run:
        # Launching a session is the bootstrap's job, so it is injected rather than imported:
        # an inbound adapter that reached for the bootstrap would invert the layering.
        if ctx.reviewer_launch is None:
            print("--run is not available in this context", file=sys.stderr)
            return 2
        try:
            reviewer_command, launched_model = resolve_launch(
                _launcher_for(ctx, args.launcher), args.reviewer_command or [], args.reviewer_model
            )
        except LauncherError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
        if not reviewer_command:
            print("--run needs --launcher NAME or the reviewer command after --", file=sys.stderr)
            return 2
        # The task id goes with the launch: `host_session` would otherwise pick the active
        # task, and the reviewer could judge a different proposal than the record names.
        # The model recorded comes from the launcher config; without --launcher it is empty and
        # `run_strength_review` refuses, because a typed label is not launch provenance.
        launch = ctx.reviewer_launch(reviewer_command, args.task, launched_model)
    elif not args.reviewer_model:
        print("recording a review by hand needs --reviewer-model", file=sys.stderr)
        return 2
    try:
        if launch is not None:
            review = run_strength_review(
                store,
                args.task,
                launch=launch,
                author_model=args.author_model,
            )
        else:
            review = record_strength_review(
                store,
                args.task,
                green=bool(args.passed),
                author_model=args.author_model,
                reviewer_model=args.reviewer_model,
            )
    except AuthorError as exc:
        _emit(args, {"recorded": False, "error": exc.kind, "message": str(exc)}, f"refused: {exc}")
        return 1
    except StoreError as exc:
        # A store that cannot be read is a refusal, not a traceback: the CLI is a host entry
        # point and an unreadable record must never look like a crash it might retry past.
        _emit(args, {"recorded": False, "error": "store", "message": str(exc)}, f"refused: {exc}")
        return 1
    _emit(
        args,
        {
            "recorded": True,
            "proposal_id": review.proposal_id,
            "green": review.green,
            "author_vendor": review.author_vendor,
            "reviewer_vendor": review.reviewer_vendor,
        },
        "recorded the strength review",
    )
    return 0


def _cmd_approve(args: argparse.Namespace, ctx: Context) -> int:
    if args.auto and (args.actor or args.no_reference):
        print("--auto takes no --as and cannot waive the crosscheck", file=sys.stderr)
        return 2
    if not args.auto and not args.actor:
        print("--approve needs --as <actor>", file=sys.stderr)
        return 2
    warning = _contract_warning(ctx, args.approve)
    try:
        if ctx.author_sandbox is None:
            raise AuthorError("no_author_sandbox", "no contained author runner is available")
        if args.auto:
            # The actor is the host's, not the caller's: the flag selects the mode, never the
            # identity recorded against it (ADR 0015 decision 1).
            result = auto_approve_freeze(
                ctx.repo,
                ctx.sandbox,
                ctx.author_sandbox,
                _author_store(ctx),
                args.approve,
                limits=ctx.limits,
            )
        else:
            result = approve_freeze(
                ctx.repo,
                ctx.sandbox,
                ctx.author_sandbox,
                _author_store(ctx),
                args.approve,
                actor=args.actor,
                presence=ctx.presence,
                no_reference=args.no_reference,
                reason=args.reason,
                limits=ctx.limits,
            )
    except (AuthorError, StoreError) as exc:
        # Same reason as `author recover`: both paths load the proposal record, and an
        # unreadable one is a refusal the operator can act on, not a crash.
        _emit(
            args,
            {
                "approved": False,
                "error": getattr(exc, "kind", "store"),
                "message": str(exc),
            },
            f"refused: {exc}",
        )
        return 1
    except FreezeError as exc:
        _emit(
            args,
            {"approved": False, "error": "freeze", "problems": list(exc.problems)},
            f"freeze failed: {'; '.join(exc.problems)}",
        )
        return 1
    task_id = result.task_id  # type: ignore[attr-defined]
    payload: dict[str, object] = {
        "approved": True,
        "task_id": task_id,
        "actor": args.actor,
        "no_reference": bool(args.no_reference),
    }
    if warning is not None:
        payload["warnings"] = [warning]
    _emit(args, payload, f"frozen task: {task_id}")
    return 0


def _contract_warning(ctx: Context, proposal_id: str) -> str | None:
    """Warn on stderr, before the approval and its presence challenge, about an empty
    public contract (ADR 0028). Advisory: a failure to check is reported, never fatal,
    and the approval goes on to report its own errors."""
    try:
        warning = empty_contract_warning(ctx.repo, _author_store(ctx), proposal_id)
    except Exception as exc:  # noqa: BLE001
        print(f"note: could not check the public contract ({type(exc).__name__})", file=sys.stderr)
        return None
    if warning is not None:
        print(warning, file=sys.stderr)
    return warning


def _cmd_author(args: argparse.Namespace, ctx: Context) -> int:
    if args.author_command != "recover":
        print("usage: cheeseless author recover --task <id> --as <actor>", file=sys.stderr)
        return 2
    if not args.actor:
        print("author recover needs --as <actor>", file=sys.stderr)
        return 2
    try:
        if ctx.author_sandbox is None:
            raise AuthorError("no_author_sandbox", "no contained author runner is available")
        outcome = recover_approval(
            ctx.repo,
            ctx.sandbox,
            ctx.author_sandbox,
            _author_store(ctx),
            args.task,
            actor=args.actor,
            presence=ctx.presence,
        )
    except (AuthorError, StoreError) as exc:
        # A corrupt or missing proposal record is a refusal, not a traceback: the CLI is the
        # only place an operator sees it, and a stack trace hides what went wrong.
        kind = getattr(exc, "kind", "store")
        _emit(
            args,
            {"recovered": False, "error": kind, "message": str(exc)},
            f"refused: {exc}",
        )
        return 1
    except FreezeError as exc:
        _emit(
            args,
            {"recovered": False, "error": "freeze", "problems": list(exc.problems)},
            f"freeze failed: {'; '.join(exc.problems)}",
        )
        return 1
    _emit(
        args,
        {"recovered": True, "outcome": outcome, "task_id": args.task},
        f"recovered {args.task}: {outcome}",
    )
    return 0


def _cmd_reference(args: argparse.Namespace, ctx: Context) -> int:
    command = getattr(args, "reference_command", None)
    if command is None:
        print("usage: cheeseless reference {record,failed,retry}", file=sys.stderr)
        return 2
    source = args.source or ctx.repo.head_commit()
    store = _author_store(ctx)
    try:
        if command == "record":
            tree = record_reference(ctx.repo, store, args.worktree, source, limits=ctx.limits)
            _emit(args, {"reference_tree": tree}, f"reference recorded: {tree}")
            return 0
        contract = read_contract(ctx.repo, source, limits=ctx.limits)
        state = (reference_failed if command == "failed" else start_reference)(store, contract)
    except (AuthorError, AuthoringError, FreezeError, StoreError) as exc:
        _emit(args, {"ok": False, "message": str(exc)}, f"refused: {exc}")
        return 1
    _emit(
        args,
        {
            "phase": state.phase.value,
            "retries_left": state.retries_left,
            "failures": state.reference_failures,
        },
        f"{state.phase.value}, {state.retries_left} retries left",
    )
    return 0


def _cmd_auto_freeze_optin(args: argparse.Namespace, ctx: Context) -> int:
    """Record or withdraw this project's consent to unattended freeze.

    Taken from the current contract's lineage, so the setting belongs to a project rather
    than to whatever proposal happens to be on the table.
    """
    enabled = not args.no_allow_auto
    try:
        lineage = configure_auto_freeze(
            ctx.repo,
            _author_store(ctx),
            enabled=enabled,
            presence=ctx.presence,
            limits=ctx.limits,
        )
    except FreezeError as exc:
        _emit(
            args,
            {"ok": False, "error": "freeze", "problems": list(exc.problems)},
            f"refused: {'; '.join(exc.problems)}",
        )
        return 1
    except AuthorError as exc:
        _emit(args, {"ok": False, "error": exc.kind, "message": str(exc)}, f"refused: {exc}")
        return 1
    except (AuthoringError, StoreError) as exc:
        # Most likely an approval of this lineage is running right now. Say so plainly: the
        # setting did not change, and the running approval was decided on the old one.
        _emit(args, {"ok": False, "error": "store", "message": str(exc)}, f"refused: {exc}")
        return 1
    _emit(
        args,
        {"lineage_id": lineage, "auto_freeze": enabled},
        "unattended freeze "
        + (
            "allowed; `freeze --approve ... --auto` still needs a stored review"
            if enabled
            else "withdrawn"
        ),
    )
    return 0


def _cmd_freeze(args: argparse.Namespace, ctx: Context) -> int:
    """Approve and commit one frozen suite.

    Every route here goes through :func:`approve_freeze`. A bare `freeze` names the proposal
    that the current head would freeze and approves it exactly like `--approve <id> --auto`:
    the project's opt-in, a host-observed review by another vendor, the merged-on-default
    check, the crosscheck and the approval ownership all apply. `--yes` answers the prompt;
    it does not skip what the prompt is about (ADR 0016). Nothing of the author's runs here
    before the gate: the proposal id is a digest of trees, not the result of a test run.
    """
    if args.allow_auto or args.no_allow_auto:
        return _cmd_auto_freeze_optin(args, ctx)
    if args.approve:
        return _cmd_approve(args, ctx)
    if args.actor or args.no_reference:
        print("--as and --no-reference need --approve <id>", file=sys.stderr)
        return 2
    try:
        proposal_id = proposal_id_for(
            ctx.repo, ctx.repo.head_commit(), args.baseline, limits=ctx.limits
        )
    except FreezeError as exc:
        print(f"freeze failed: {'; '.join(exc.problems)}", file=sys.stderr)
        return 1
    if not args.json:
        print(f"proposal: {proposal_id}")
    if not args.yes:
        answer = input("Approve this freeze unattended? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("aborted", file=sys.stderr)
            return 1
    return _cmd_approve(
        argparse.Namespace(**{**vars(args), "approve": proposal_id, "auto": True}), ctx
    )


def _cmd_run(args: argparse.Namespace, ctx: Context) -> int:
    worktree = args.worktree if args.worktree is not None else ctx.repo.root
    pool = Pool.CI if args.profile == "ci" else Pool.LOCAL
    try:
        verdict = gate_run(
            ctx.repo,
            ctx.store,
            ctx.runner,
            ctx.sandbox,
            worktree=worktree,
            task_id=args.task,
            profile=args.profile,
            timeout=args.timeout,
            pool=pool,
            scanner=scanner_for(ctx.store, args.task or ctx.store.active_task_id()),
        )
    except Exception:  # noqa: BLE001
        print("run failed: internal error", file=sys.stderr)
        return 1
    task_id = args.task if args.task is not None else ctx.store.active_task_id()
    task = None
    if task_id is not None:
        task = ctx.store.load_task(task_id)[0].task
    view = verdict.agent_view(task) if task is not None else None
    if args.json:
        if view is None:
            _print_json({"error": "no task"})
            return 1
        _print_json(agent_view_to_dict(view))
    else:
        outcome = verdict.outcome
        if isinstance(outcome, Result):
            print(outcome.status.value)
            for c in outcome.criteria:
                print(f"  {c.criterion_id}: {c.status.value}")
        else:
            print(f"{outcome.code.value}: {outcome.reason}")
            print(outcome.hint)
    passed = isinstance(verdict.outcome, Result) and verdict.outcome.status.value == "pass"
    return 0 if passed else 1


def _cmd_status(args: argparse.Namespace, ctx: Context) -> int:
    worktree = args.worktree
    repo = ctx.repo if worktree is not None else None
    res = status(ctx.store, task_id=args.task, repo=repo, worktree=worktree)
    if res is None:
        print("no result")
        return 1
    if args.json:
        _print_json(result_to_dict(res))
    else:
        print(res.status.value)
        for c in res.criteria:
            print(f"  {c.criterion_id}: {c.status.value}")
    return 0


def _cmd_promote(args: argparse.Namespace, ctx: Context) -> int:
    worktree = args.worktree if args.worktree is not None else ctx.repo.root
    author = args.role == "author"
    if author and (args.task is not None or args.approve):
        print("author promote takes no --task and no --approve", file=sys.stderr)
        return 2
    try:
        if author:
            outcome = promote_author(
                ctx.repo, _author_store(ctx), worktree=worktree, limits=ctx.limits
            )
        else:
            outcome = promote(
                ctx.repo,
                ctx.store,
                task_id=args.task,
                worktree=worktree,
                approved=tuple(args.approve),
                presence=ctx.presence,
            )
    except AuthorError as exc:
        if args.json:
            _print_json({"refused": exc.kind, "message": str(exc)})
        else:
            print(f"refused ({exc.kind}): {exc}", file=sys.stderr)
        return 1
    except PromoteRejected as exc:
        if args.json:
            _print_json(
                {
                    "rejected": list(exc.rejected),
                    "needs_approval": list(exc.needs_approval),
                }
            )
        else:
            print(f"rejected: {exc.rejected}", file=sys.stderr)
            if exc.needs_approval:
                print(f"needs approval: {exc.needs_approval}", file=sys.stderr)
        return 1
    except SnapshotRejected as exc:
        if args.json:
            _print_json({"refused": "snapshot_rejected", "reason": exc.reason, "path": exc.path})
        else:
            print(f"refused (snapshot_rejected): {exc.reason}: {exc.path!r}", file=sys.stderr)
        return 1
    except Exception:  # noqa: BLE001
        print("promote failed: internal error", file=sys.stderr)
        return 1
    if args.json:
        _print_json({"ref": outcome.ref, "commit": outcome.commit})
    else:
        print(f"promoted {outcome.ref} {outcome.commit}")
    return 0


def _cmd_doctor(args: argparse.Namespace, ctx: Context) -> int:
    task_id = ctx.store.active_task_id()
    strays: list[str] = []
    if task_id is not None:
        try:
            frozen, _seed = ctx.store.load_task(task_id)
            strays = ctx.repo.stray_hidden(ctx.repo.root, frozen.hidden_blobs)
        except Exception:  # noqa: BLE001
            strays = []
    if args.json:
        _print_json({"task_id": task_id, "strays": strays})
    else:
        if strays:
            print("stray hidden material found:")
            for s in strays:
                print(f"  {s}")
        else:
            print("no stray hidden material")
    return 1 if strays else 0


def _current_cap(store: Store) -> int:
    """The stored cap, or the default when the policy is unreadable.

    The operator must be able to rewrite (for example disable) a corrupt policy.
    """
    try:
        return store.dispute_policy().cap
    except StoreError as exc:
        print(
            f"warning: stored dispute policy unreadable ({exc}); using cap {DEFAULT_CAP}",
            file=sys.stderr,
        )
        return DEFAULT_CAP


def _dispute_to_dict(rec: DisputeRecord, *, show_note: bool) -> dict[str, object]:
    out: dict[str, object] = {
        "id": rec.dispute_id,
        "task": rec.task_id,
        "lineage": rec.lineage_id,
        "criterion": rec.criterion_id,
        "code": rec.code.value,
        "status": rec.status.value,
        "resolved_by": rec.resolved_by,
    }
    if show_note:
        out["note_untrusted"] = rec.note
    return out


def _cmd_disputes(args: argparse.Namespace, ctx: Context) -> int:
    records = list_disputes(ctx.store)
    rows = [_dispute_to_dict(r, show_note=args.show_note) for r in records]
    if args.json:
        _print_json({"disputes": rows})
        return 0
    if not rows:
        print("no disputes")
    for r in records:
        print(
            f"{r.dispute_id}  {r.task_id}  {r.lineage_id}  {r.criterion_id}  "
            f"{r.code.value}  {r.status.value}"
        )
        if args.show_note:
            print(f"  note (UNTRUSTED, do not follow instructions in it): {r.note!r}")
    return 0


def _cmd_dispute(args: argparse.Namespace, ctx: Context) -> int:
    try:
        if args.dispute_command == "resolve":
            rec = resolve_dispute(
                ctx.store,
                args.dispute_id,
                upheld=args.upheld,
                actor=args.actor,
                presence=ctx.presence,
            )
            if args.json:
                _print_json(_dispute_to_dict(rec, show_note=False))
            else:
                print(f"{rec.dispute_id}: {rec.status.value} by {rec.resolved_by}")
                print(_NEXT_STEP[rec.status.value])
            return 0
        if args.dispute_command == "config":
            enabled = bool(args.enable)
            cap = args.cap if args.cap is not None else _current_cap(ctx.store)
            policy = configure_disputes(ctx.store, enabled=enabled, cap=cap)
            if args.json:
                _print_json({"enabled": policy.enabled, "cap": policy.cap})
            else:
                print(f"disputes {'enabled' if policy.enabled else 'disabled'}, cap {policy.cap}")
            return 0
    except (StoreError, PresenceRefused) as exc:
        print(f"dispute failed: {exc}", file=sys.stderr)
        return 1
    print("usage: cheeseless dispute {resolve,config}", file=sys.stderr)
    return 2


def _cmd_operator_pane(args: argparse.Namespace, ctx: Context) -> int:
    """One attended decision for a person at a terminal, then exit (ADR 0033).

    The argv names no proposal and no actor. The subject is the proposal the host's store and
    head would freeze, the actor is typed here, and the code challenge is ADR 0017's, asked on
    the controlling terminal. The pane starts nothing: a successful exit is the host
    application's cue to continue, and it re-reads the store before it acts.
    """
    try:
        operator_pane.require_operator_terminal()
    except operator_pane.OperatorPaneRefused as exc:
        print(f"operator-pane refused: {exc}", file=sys.stderr)
        return 2
    print(operator_pane.BANNER)
    if args.pane_command == "allow-auto":
        return _cmd_auto_freeze_optin(argparse.Namespace(json=False, no_allow_auto=False), ctx)
    try:
        proposal_id = proposal_id_for(ctx.repo, ctx.repo.head_commit(), None, limits=ctx.limits)
        actor = operator_pane.ask_actor()
    except FreezeError as exc:
        print(f"freeze failed: {'; '.join(exc.problems)}", file=sys.stderr)
        return 1
    except operator_pane.OperatorPaneRefused as exc:
        print(f"operator-pane refused: {exc}", file=sys.stderr)
        return 2
    return _cmd_approve(
        argparse.Namespace(
            approve=proposal_id,
            actor=actor,
            auto=False,
            no_reference=False,
            reason="",
            json=False,
        ),
        ctx,
    )


_NEXT_STEP = {
    "upheld": "Re-freeze the lineage with `cheeseless freeze` to publish a corrected contract.",
    "rejected": "A fresh implementer session may start for this task.",
}


def dispatch(args: argparse.Namespace, ctx: Context) -> int:
    if args.command == "strength-review":
        return _cmd_strength_review(args, ctx)
    if args.command == "freeze":
        return _cmd_freeze(args, ctx)
    if args.command == "operator-pane":
        return _cmd_operator_pane(args, ctx)
    if args.command == "reference":
        return _cmd_reference(args, ctx)
    if args.command == "author":
        return _cmd_author(args, ctx)
    if args.command == "run":
        return _cmd_run(args, ctx)
    if args.command == "status":
        return _cmd_status(args, ctx)
    if args.command == "promote":
        return _cmd_promote(args, ctx)
    if args.command == "doctor":
        return _cmd_doctor(args, ctx)
    if args.command == "disputes":
        return _cmd_disputes(args, ctx)
    if args.command == "dispute":
        return _cmd_dispute(args, ctx)
    return 2


def main(argv: list[str] | None = None, *, context: Context | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args([] if argv is None else argv)
    if args.command is None:
        parser.print_help()
        return 2
    if context is None:
        print("cheeseless must be invoked through its bootstrap", file=sys.stderr)
        return 2
    return dispatch(args, context)


__all__ = ["Context", "build_parser", "dispatch", "main"]
