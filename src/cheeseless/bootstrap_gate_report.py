"""``cheeseless gate-report``: the host-only, read-only gate verdict command.

Like ``dev-events`` it builds an :class:`ObserveStore` directly, never ``build_context``,
so nothing is created on disk (the HMAC key is only read, never generated).

Exit codes: 0 a report line (NONE included), 1 the fixed store-error line, 2 usage (or no
repository), 4 the stored result failed HMAC verification, 130 interrupted.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cheeseless.adapters.inbound.cli.gate_report import run_gate_report
from cheeseless.adapters.outbound.git.repository import GitRepository
from cheeseless.adapters.outbound.store.file_store import store_root
from cheeseless.adapters.outbound.store.observe_store import ObserveStore
from cheeseless.bootstrap import _state_home
from cheeseless.domain import ids
from cheeseless.ports.repository import RepositoryError

USAGE_EXIT = 2


def run_gate_report_command(args: argparse.Namespace) -> int:
    try:
        lineage = ids.lineage_id(args.lineage)
    except ValueError as exc:
        print(f"cheeseless gate-report: {exc}", file=sys.stderr)
        return USAGE_EXIT
    try:
        repo = GitRepository.discover(Path.cwd())
    except RepositoryError:
        print("cheeseless gate-report: not inside a git repository", file=sys.stderr)
        return USAGE_EXIT
    state_home = _state_home(getattr(args, "state_dir", None))
    store = ObserveStore(store_root(repo.common_dir(), state_home))
    return run_gate_report(store, lineage, out=sys.stdout, err=sys.stderr)
