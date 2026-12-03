"""Stage a toy repository and a dev lineage at one phase, for the T3 tab acceptance run.

``phase5_stage.py REPO STATE LINEAGE {spec,tests,implement}`` builds the toy repository in
REPO (an existing empty ``git init`` is fine), then writes the dev state a real
``cheeseless dev`` run needs to start in that phase. It stages only; it never runs an
agent. The state dir must be a short path outside REPO (AF_UNIX paths are limited and the
tree has to stay clean).

Test support only: it imports ``tests.toy`` from a source checkout.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from cheeseless.adapters.outbound.git.repository import GitRepository  # noqa: E402
from cheeseless.adapters.outbound.store.file_store import FileStore, store_root  # noqa: E402
from cheeseless.app.freeze import commit, prepare  # noqa: E402
from cheeseless.bootstrap import build_context  # noqa: E402
from cheeseless.domain.dev_session import DevState  # noqa: E402
from tests.toy import make_repo  # noqa: E402

DIGEST = "a" * 64
PHASES = ("spec", "tests", "implement")


def stage(repo: Path, state: Path, lineage: str, phase: str) -> None:
    make_repo(repo)
    store = FileStore(store_root(GitRepository.discover(repo).common_dir(), state))
    if phase == "spec":
        return  # a fresh lineage starts in SPEC
    dev = DevState(lineage).spec_done(DIGEST)
    if phase == "implement":
        ctx = build_context(state, cwd=repo)
        committed = commit(prepare(ctx.repo, ctx.runner, ctx.sandbox), ctx.store)
        dev = dev.proposed(committed.task_id).frozen(committed.task_id)
    store.save_dev_state(dev)


def main(argv: list[str]) -> int:
    if len(argv) != 4 or argv[3] not in PHASES:
        print(f"usage: phase5_stage.py REPO STATE LINEAGE {{{','.join(PHASES)}}}", file=sys.stderr)
        return 2
    stage(Path(argv[0]), Path(argv[1]), argv[2], argv[3])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
