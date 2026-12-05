"""Facts about the public contract of a frozen acceptance tree (ADR 0025, ADR 0028)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from cheeseless.domain.authoring import Proposal
from cheeseless.domain.freeze import HiddenBlob

EMPTY_CONTRACT_WARNING = (
    "warning: the public contract holds no test source (.py); the smoke step will be "
    "skipped and every gate call will spend a hidden run (ADR 0025)"
)


class _TreeReader(Protocol):
    def blobs_under(self, tree: str, prefix: str) -> tuple[HiddenBlob, ...]: ...


class _ProposalReader(Protocol):
    def load_proposal(self, proposal_id: str) -> Proposal | None: ...


def has_public_tests(acc_root: Path) -> bool:
    """Whether the exported acceptance tree carries any public contract test source.

    A contract of only ``criteria.yaml`` and ``spec.md`` has nothing to smoke-test, so
    the smoke step is vacuous and the gate goes straight to the hidden run. A contract
    that does hold ``.py`` files but collects nothing still fails smoke.

    Only regular files count, and symlinks are never followed, neither to files nor to
    directories (``contract`` itself included): the answer depends on the tree alone,
    not on what a link happens to point at when the gate runs (ADR 0028).
    """
    contract = acc_root / "contract"
    if contract.is_symlink() or not contract.is_dir():
        return False
    for dirpath, _dirnames, filenames in contract.walk(follow_symlinks=False):
        for name in filenames:
            path = dirpath / name
            if name.endswith(".py") and not path.is_symlink() and path.is_file():
                return True
    return False


def contract_paths_have_tests(paths: Iterable[str]) -> bool:
    """The same rule over the paths of a git tree's ``contract`` entries."""
    return any(path.endswith(".py") for path in paths)


def empty_contract_warning(
    repo: _TreeReader, store: _ProposalReader, proposal_id: str
) -> str | None:
    """The operator-facing warning for freezing a contract with no public tests, or None.

    Advisory only (ADR 0028): a refusal would strand lineages already frozen this way.
    An unknown proposal gives no warning; the approval reports it itself.
    """
    proposal = store.load_proposal(proposal_id)
    if proposal is None:
        return None
    blobs = repo.blobs_under(proposal.acceptance_tree, "contract")
    if contract_paths_have_tests(blob.path for blob in blobs):
        return None
    return EMPTY_CONTRACT_WARNING
