"""``cheeseless dev --resume``: the author's working tree comes back as it was.

The projection is a throwaway directory, so without a host-side snapshot an uncommitted
contract file written by the author is lost on restart. Fixtures are synthetic.
"""

import os
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.git.repository import GitRepository
from cheeseless.adapters.outbound.store.file_store import FileStore, store_root
from cheeseless.bootstrap import host_session
from cheeseless.domain.dev_session import DevState
from tests.requirements import needs
from tests.toy import make_repo

pytestmark = needs(
    os.access("/usr/bin/bwrap", os.X_OK) and os.access("/usr/bin/git", os.X_OK),
    "bwrap and git are required",
)

LINEAGE = "toy"
DRAFT = "acceptance/contract/draft_contract.yaml"
BODY = "synthetic: draft\nnot_committed: true\n"


@pytest.fixture
def repo(tmp_path) -> GitRepository:
    repo = GitRepository.discover(make_repo(tmp_path / "repo"))
    FileStore(store_root(repo.common_dir(), tmp_path / "state")).save_dev_state(DevState(LINEAGE))
    return repo


def _run(repo, tmp_path, name: str, script: str, role: str = "author", **kwargs) -> Path:
    projection = tmp_path / name
    with host_session(
        state_dir=tmp_path / "state",
        cwd=repo.root,
        projection_dir=projection,
        socket_dir=tmp_path / f"{name}-sockets",
        agent_command=["/bin/sh", "-c", script],
        role=role,
        dev_lineage=LINEAGE if role == "author" else None,
        **kwargs,
    ) as info:
        info["agent_proc"].wait()
    return projection


def test_an_uncommitted_contract_file_survives_stop_and_resume(repo, tmp_path):
    write = f"mkdir -p acceptance/contract && printf '%s' '{BODY}' > {DRAFT}"
    _run(repo, tmp_path, "first", write)
    projection = tmp_path / "second"
    with host_session(
        state_dir=tmp_path / "state",
        cwd=repo.root,
        projection_dir=projection,
        socket_dir=tmp_path / "second-sockets",
        agent_command=["/bin/true"],
        role="author",
        dev_lineage=LINEAGE,
    ) as info:
        restored = Path(info["projection_dir"]) / DRAFT
        assert restored.read_text() == BODY


def test_a_plain_author_session_restores_nothing(repo, tmp_path):
    write = f"mkdir -p acceptance/contract && printf x > {DRAFT}"
    _run(repo, tmp_path, "first", write)
    with host_session(
        state_dir=tmp_path / "state",
        cwd=repo.root,
        projection_dir=tmp_path / "second",
        socket_dir=tmp_path / "second-sockets",
        agent_command=["/bin/true"],
        role="author",
    ) as info:
        assert not (Path(info["projection_dir"]) / DRAFT).exists()
