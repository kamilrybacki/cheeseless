"""``cheeseless role-events``: the host-only, read-only role-event viewer (ADR 0031).

The composition root for the viewer. It builds a :class:`FileRoleLog` and hands the inbound
adapter only its ``RoleLogReader`` face, so the adapter cannot write. The log lives under the
state home (like the pane sockets), not in a repository, so no repository is needed and
nothing is created on disk: a missing log is simply exit 3.

Exit codes: 0 normal, 1 the fixed error line, 2 usage, 3 no log yet (without ``--follow``),
130 interrupted.
"""

from __future__ import annotations

import argparse
import sys
import time

from cheeseless.adapters.inbound.cli.role_events import run_role_events
from cheeseless.adapters.outbound.store.role_log import FileRoleLog
from cheeseless.bootstrap import _state_home, role_log_root
from cheeseless.domain import ids
from cheeseless.domain.role_events import Role

USAGE_EXIT = 2
MAX_INTERVAL_SECONDS = 60.0


def run_role_events_command(args: argparse.Namespace) -> int:
    try:
        lineage = ids.lineage_id(args.lineage)
        role = Role(args.role)
    except ValueError as exc:
        print(f"cheeseless role-events: {exc}", file=sys.stderr)
        return USAGE_EXIT
    if not 0 < args.interval <= MAX_INTERVAL_SECONDS:  # also rejects nan
        print(
            "cheeseless role-events: --interval must be above 0 and at most "
            f"{MAX_INTERVAL_SECONDS:g}",
            file=sys.stderr,
        )
        return USAGE_EXIT
    if args.limit < 0:
        print("cheeseless role-events: --limit must not be negative", file=sys.stderr)
        return USAGE_EXIT
    log = FileRoleLog(role_log_root(_state_home(getattr(args, "state_dir", None))))
    return run_role_events(
        log,
        lineage,
        role.value,
        follow=bool(args.follow),
        interval=float(args.interval),
        out=sys.stdout,
        err=sys.stderr,
        sleep=time.sleep,
        limit=int(args.limit),
    )
