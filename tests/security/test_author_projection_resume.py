"""``cheeseless dev --resume``: the author's working tree comes back as it was.

The projection is a throwaway directory, so without a host-side snapshot an uncommitted
contract file written by the author is lost on restart. Fixtures are synthetic.
"""

import os
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.git.repository import GitRepository
from cheeseless.adapters.outbound.runner.pytest_runner import PytestRunner
from cheeseless.adapters.outbound.sandbox.bwrap import BwrapSandbox
from cheeseless.adapters.outbound.store.file_store import FileStore, store_root
from cheeseless.app.author_snapshot import save_author_tree, snapshot_path
from cheeseless.app.freeze import commit, prepare
from cheeseless.bootstrap import host_session
from cheeseless.domain.dev_session import DevPhase, DevState
from tests.requirements import needs
from tests.toy import CANARY, make_repo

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


def _resume(repo, tmp_path, name: str, command=("/bin/true",), **kwargs) -> Path:
    """An author session that stops at once; returns the projection it was given."""
    with host_session(
        state_dir=tmp_path / "state",
        cwd=repo.root,
        projection_dir=tmp_path / name,
        socket_dir=tmp_path / f"{name}-sockets",
        agent_command=list(command),
        role="author",
        dev_lineage=LINEAGE,
        resume_author=kwargs.pop("resume_author", True),
        **kwargs,
    ) as info:
        info["agent_proc"].wait()
        return Path(info["projection_dir"]).joinpath(DRAFT)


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


WRITE = f"mkdir -p acceptance/contract && printf '%s' '{BODY}' > {DRAFT}"


def _state_dir_store(repo, tmp_path) -> FileStore:
    return FileStore(store_root(repo.common_dir(), tmp_path / "state"))


def test_an_uncommitted_contract_file_survives_stop_and_resume(repo, tmp_path):
    _run(repo, tmp_path, "first", WRITE)
    with host_session(
        state_dir=tmp_path / "state",
        cwd=repo.root,
        projection_dir=tmp_path / "second",
        socket_dir=tmp_path / "second-sockets",
        agent_command=["/bin/true"],
        role="author",
        dev_lineage=LINEAGE,
        resume_author=True,
    ) as info:
        assert (Path(info["projection_dir"]) / DRAFT).read_text() == BODY


def test_a_start_that_is_not_an_explicit_resume_restores_nothing(repo, tmp_path):
    _run(repo, tmp_path, "first", WRITE)
    with host_session(
        state_dir=tmp_path / "state",
        cwd=repo.root,
        projection_dir=tmp_path / "second",
        socket_dir=tmp_path / "second-sockets",
        agent_command=["/bin/true"],
        role="author",
        dev_lineage=LINEAGE,
    ) as info:
        assert not (Path(info["projection_dir"]) / DRAFT).exists()


def test_a_plain_author_session_restores_nothing(repo, tmp_path):
    _run(repo, tmp_path, "first", WRITE)
    with host_session(
        state_dir=tmp_path / "state",
        cwd=repo.root,
        projection_dir=tmp_path / "second",
        socket_dir=tmp_path / "second-sockets",
        agent_command=["/bin/true"],
        role="author",
        resume_author=True,
    ) as info:
        assert not (Path(info["projection_dir"]) / DRAFT).exists()


def test_nothing_is_saved_or_restored_once_the_lineage_left_authoring(repo, tmp_path):
    _run(repo, tmp_path, "first", WRITE)
    store = _state_dir_store(repo, tmp_path)
    state = store.dev_state(LINEAGE)
    store.save_dev_state(state.aborted())
    assert state.phase is not DevPhase.ABORTED
    assert not _resume(repo, tmp_path, "second").exists()
    # A session that ends in a terminal phase does not overwrite the snapshot either.
    _run(repo, tmp_path, "third", "printf x > other")
    assert not (snapshot_path(store.root, LINEAGE) / "other").exists()


def test_a_store_error_fails_closed(repo, tmp_path):
    from cheeseless.app.dev_flow import author_tree_open
    from cheeseless.ports.store import StoreError

    class Broken:
        def dev_state(self, lineage):
            raise StoreError("unreadable")

    assert author_tree_open(_state_dir_store(repo, tmp_path), LINEAGE)
    assert not author_tree_open(Broken(), LINEAGE)  # type: ignore[arg-type]


def test_a_failed_setup_does_not_overwrite_a_good_snapshot(repo, tmp_path):
    _run(repo, tmp_path, "first", WRITE)
    with pytest.raises(RuntimeError):
        _resume(repo, tmp_path, "second", extra_env={"HOME": "x"})
    assert _resume(repo, tmp_path, "third").read_text() == BODY


def test_a_lineage_named_like_a_staging_path_does_not_collide(repo, tmp_path):
    store = _state_dir_store(repo, tmp_path)
    src = tmp_path / "src"
    src.mkdir()
    (src / "f").write_text("one")
    save_author_tree(src, Path(store.root), "toy.new")
    save_author_tree(src, Path(store.root), "toy")
    assert (snapshot_path(store.root, "toy.new") / "f").read_text() == "one"
    assert (snapshot_path(store.root, "toy") / "f").read_text() == "one"


def test_the_coder_after_a_freeze_never_sees_a_saved_draft_or_a_hidden_canary(tmp_path):
    repo = GitRepository.discover(make_repo(tmp_path / "repo"))
    store = FileStore(store_root(repo.common_dir(), tmp_path / "state"))
    commit(prepare(repo, PytestRunner(), BwrapSandbox()), store)
    draft = tmp_path / "draft"
    (draft / "acceptance").mkdir(parents=True)
    (draft / "acceptance" / "d.yaml").write_text("SYNTHETIC-AUTHOR-DRAFT-MARK\n")
    save_author_tree(draft, Path(store.root), LINEAGE)
    probe = (
        "grep -rIl -e SYNTHETIC-AUTHOR-DRAFT-MARK -e " + CANARY + " / "
        "--exclude-dir=proc --exclude-dir=sys --exclude-dir=dev > hits.txt 2>/dev/null; "
        "find / -name d.yaml -path '*acceptance*' > files.txt 2>/dev/null; true"
    )
    projection = tmp_path / "coder"
    with host_session(
        state_dir=tmp_path / "state",
        cwd=repo.root,
        task_id=store.active_task_id(),
        projection_dir=projection,
        socket_dir=tmp_path / "coder-sockets",
        agent_command=["/bin/sh", "-c", probe],
        role="implementer",
        resume_author=True,
    ) as info:
        info["agent_proc"].wait()
        hits = (Path(info["projection_dir"]) / "hits.txt").read_text()
        files = (Path(info["projection_dir"]) / "files.txt").read_text()
    # The only hit allowed is the probe's own output file naming nothing sensitive.
    assert "d.yaml" not in files
    assert [line for line in hits.splitlines() if not line.endswith("hits.txt")] == []
