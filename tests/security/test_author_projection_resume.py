"""``cheeseless dev --resume``: the author's working tree comes back as it was.

The projection is a throwaway directory, so without a host-side snapshot an uncommitted
contract file written by the author is lost on restart. Fixtures are synthetic.
"""

import argparse
import os
from dataclasses import replace
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.git.repository import GitRepository
from cheeseless.adapters.outbound.store.file_store import FileStore, store_root
from cheeseless.app import authoring as uc
from cheeseless.app.author_snapshot import restore_author_tree, save_author_tree, snapshot_path
from cheeseless.app.dev_flow import author_tree_open
from cheeseless.bootstrap import host_session
from cheeseless.bootstrap_dev import _preflight
from cheeseless.domain.authoring import AuthoringState
from cheeseless.domain.dev_session import DevPhase, DevState
from tests.presence_fakes import Approving
from tests.requirements import needs
from tests.toy import CANARY, make_repo
from tests.unit.app.test_authoring import _green, _record, _red_sandbox
from tests.unit.app.test_freeze import _FakeSandbox

pytestmark = needs(
    os.access("/usr/bin/bwrap", os.X_OK) and os.access("/usr/bin/git", os.X_OK),
    "bwrap and git are required",
)

LINEAGE = "toy"
GEN = "c" * 32
SPEC = "1" * 64
AUTHOR = "0b7d4c1e-2f3a-4b5c-8d9e-0f1a2b3c4d5e"
DRAFT = "acceptance/contract/draft_contract.yaml"
BODY = "synthetic: draft\nnot_committed: true\n"


@pytest.fixture
def repo(tmp_path) -> GitRepository:
    repo = GitRepository.discover(make_repo(tmp_path / "repo"))
    FileStore(store_root(repo.common_dir(), tmp_path / "state")).save_dev_state(
        DevState(LINEAGE, generation=GEN)
    )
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

    assert author_tree_open(_state_dir_store(repo, tmp_path), LINEAGE, GEN)
    assert not author_tree_open(Broken(), LINEAGE, GEN)  # type: ignore[arg-type]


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
    save_author_tree(src, Path(store.root), "toy.new", GEN)
    save_author_tree(src, Path(store.root), "toy", GEN)
    assert (snapshot_path(store.root, "toy.new") / "tree" / "f").read_text() == "one"
    assert (snapshot_path(store.root, "toy") / "tree" / "f").read_text() == "one"


def test_the_coder_after_a_real_freeze_never_sees_the_draft_or_a_hidden_canary(
    repo, tmp_path, monkeypatch
):
    """Save a draft while authoring, approve the freeze, then `dev --resume` adopts it."""
    store = _state_dir_store(repo, tmp_path)
    spec = uc.spec_of(uc.read_contract(repo, repo.tree_of(repo.head_commit())))
    state = store.dev_state(LINEAGE)
    store.save_dev_state(state.author_started(AUTHOR).spec_done(spec))
    # The author writes a draft carrying a marker; it is saved while the lineage is open.
    _run(
        repo,
        tmp_path,
        "first",
        f"mkdir -p acceptance && printf SYNTHETIC-AUTHOR-DRAFT-MARK > acceptance/d.yaml; {WRITE}",
    )
    assert (snapshot_path(store.root, LINEAGE) / "tree" / "acceptance" / "d.yaml").exists()
    # The real approval path: propose, then `approve_freeze` seals the lineage and must
    # itself invalidate the draft (no hand-made state transition, no hand-made task).
    _record(repo, store)
    _green(repo, store)
    proposal = uc.freeze_propose(repo, store, repo.tree_of(repo.head_commit()))
    result = uc.approve_freeze(
        repo,
        _FakeSandbox(tmp_path / "sb"),
        _red_sandbox(),
        store,
        proposal.proposal_id,
        actor="tester",
        presence=Approving(),
    )
    task_id = result.task_id
    assert store.authoring_state(LINEAGE, spec).closed
    assert not snapshot_path(store.root, LINEAGE).exists()
    # A save that arrives after the freeze is refused.
    late = tmp_path / "late"
    (late / "acceptance").mkdir(parents=True)
    (late / "acceptance" / "late.yaml").write_text("late")
    assert (
        save_author_tree(
            late,
            Path(store.root),
            LINEAGE,
            GEN,
            allowed=lambda: author_tree_open(store, LINEAGE, GEN),
        )
        is None
    )
    # `dev --resume` adopts the freeze and drops the saved draft.
    monkeypatch.chdir(repo.root)
    args = argparse.Namespace(
        lineage=LINEAGE, state_dir=tmp_path / "state", resume=True, launcher=None
    )
    _lineage, adopted, _start, _store = _preflight(args, ["/bin/true"])
    assert adopted.phase is DevPhase.IMPLEMENT
    assert not snapshot_path(store.root, LINEAGE).exists()
    probe = (
        "grep -rIl -e SYNTHETIC-AUTHOR-DRAFT-MARK -e " + CANARY + " / "
        "--exclude-dir=proc --exclude-dir=sys --exclude-dir=dev > hits.txt 2>/dev/null; "
        "find / -name d.yaml -path '*acceptance*' > files.txt 2>/dev/null; true"
    )
    with host_session(
        state_dir=tmp_path / "state",
        cwd=repo.root,
        task_id=task_id,
        projection_dir=tmp_path / "coder",
        socket_dir=tmp_path / "coder-sockets",
        agent_command=["/bin/sh", "-c", probe],
        role="implementer",
        resume_author=True,
    ) as info:
        info["agent_proc"].wait()
        hits = (Path(info["projection_dir"]) / "hits.txt").read_text()
        files = (Path(info["projection_dir"]) / "files.txt").read_text()
    assert "d.yaml" not in files
    assert [line for line in hits.splitlines() if not line.endswith("hits.txt")] == []


def test_a_rejected_approval_keeps_the_authors_draft(repo, tmp_path, monkeypatch):
    """`not_merged` returns the lineage to PROPOSED; the draft saved while authoring survives."""
    store = _state_dir_store(repo, tmp_path)
    spec = uc.spec_of(uc.read_contract(repo, repo.tree_of(repo.head_commit())))
    store.save_dev_state(store.dev_state(LINEAGE).author_started(AUTHOR).spec_done(spec))
    _run(
        repo, tmp_path, "first", f"mkdir -p acceptance && printf KEEP > acceptance/d.yaml; {WRITE}"
    )
    _record(repo, store)
    _green(repo, store)
    proposal = uc.freeze_propose(repo, store, repo.tree_of(repo.head_commit()))

    def refuse(*_args, **_kwargs):
        raise uc.AuthorError("not_merged", "the proposed acceptance tree is not merged")

    monkeypatch.setattr(uc, "_ready", refuse)
    with pytest.raises(uc.AuthorError):
        uc.approve_freeze(
            repo,
            _FakeSandbox(tmp_path / "sb"),
            _red_sandbox(),
            store,
            proposal.proposal_id,
            actor="tester",
            presence=Approving(),
        )
    assert not store.authoring_state(LINEAGE, spec).closed
    assert (snapshot_path(store.root, LINEAGE) / "tree" / "acceptance" / "d.yaml").exists()


def test_the_gate_reads_only_its_own_lineage_even_with_another_active_task(repo, tmp_path):
    store = _state_dir_store(repo, tmp_path)
    store.save_dev_state(store.dev_state(LINEAGE).author_started(AUTHOR).spec_done(SPEC))
    authoring = store.save_authoring_state(AuthoringState(LINEAGE, SPEC))
    assert author_tree_open(store, LINEAGE, GEN)
    assert not author_tree_open(store, LINEAGE, "d" * 32)  # another generation
    sealed = store.save_authoring_state(authoring.proposed().approving())
    assert not author_tree_open(store, LINEAGE, GEN)  # APPROVING is already sealed
    store.save_authoring_state(sealed.frozen())
    assert not author_tree_open(store, LINEAGE, GEN)


def test_a_sealed_lineage_closes_the_gate_even_while_the_dev_phase_is_spec(repo, tmp_path):
    store = _state_dir_store(repo, tmp_path)
    assert store.dev_state(LINEAGE).phase is DevPhase.SPEC
    assert store.dev_state(LINEAGE).spec_digest is None
    assert author_tree_open(store, LINEAGE, GEN)
    authoring = store.save_authoring_state(AuthoringState(LINEAGE, SPEC))
    assert author_tree_open(store, LINEAGE, GEN)
    sealed = store.save_authoring_state(authoring.proposed().approving())
    assert not author_tree_open(store, LINEAGE, GEN)
    store.save_authoring_state(sealed.frozen())
    assert not author_tree_open(store, LINEAGE, GEN)


def test_a_stale_preflight_does_not_clear_a_newer_generations_draft(repo, tmp_path):
    from cheeseless.bootstrap_dev import _drop_stale_author_tree  # noqa: PLC0415

    store = _state_dir_store(repo, tmp_path)
    src = tmp_path / "src"
    src.mkdir()
    (src / "f").write_text("newer draft")
    save_author_tree(src, Path(store.root), LINEAGE, GEN)
    # The lineage was restarted under a new generation after this preflight read its own.
    stale = "e" * 32
    _drop_stale_author_tree(store, LINEAGE, stale, resume=False)
    assert (snapshot_path(store.root, LINEAGE) / "tree" / "f").read_text() == "newer draft"
    _drop_stale_author_tree(store, LINEAGE, GEN, resume=False)
    assert not snapshot_path(store.root, LINEAGE).exists()


def test_a_run_keeps_the_generation_its_preflight_captured(repo, tmp_path):
    """An old invocation must not save into a lineage that was restarted under a new one."""
    store = _state_dir_store(repo, tmp_path)
    store.save_dev_state(replace(store.dev_state(LINEAGE), generation="f" * 32))
    _run(repo, tmp_path, "old", WRITE, dev_generation=GEN)
    assert not snapshot_path(store.root, LINEAGE).exists()


def test_saved_draft_refuses_a_different_projection_base(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    original = tmp_path / "original"
    current = tmp_path / "current"
    original.mkdir()
    current.mkdir()
    (original / "public.txt").write_text("old")
    (current / "public.txt").write_text("new")

    assert save_author_tree(original, store, LINEAGE, GEN, base="a" * 40) == 1
    with pytest.raises(RuntimeError, match="different projection base") as raised:
        restore_author_tree(store, LINEAGE, GEN, current, base="b" * 40)
    assert f"start fresh, or check out {'a' * 40}" in str(raised.value)
    assert (current / "public.txt").read_text() == "new"
    assert restore_author_tree(store, LINEAGE, GEN, current, base="a" * 40) == 1
    assert (current / "public.txt").read_text() == "old"


def test_short_writes_copy_the_entire_draft(tmp_path, monkeypatch):
    store = tmp_path / "store"
    store.mkdir()
    original = tmp_path / "original"
    current = tmp_path / "current"
    original.mkdir()
    current.mkdir()
    contents = b"draft contents" * 100
    (original / "public.txt").write_bytes(contents)
    write = os.write

    def short_write(fd, data):
        return write(fd, data[:17])

    with monkeypatch.context() as patch:
        patch.setattr(os, "write", short_write)
        assert save_author_tree(original, store, LINEAGE, GEN) == 1
    assert restore_author_tree(store, LINEAGE, GEN, current) == 1
    assert (current / "public.txt").read_bytes() == contents


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_an_unreadable_file_is_skipped_without_blocking_the_rest(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    original = tmp_path / "original"
    current = tmp_path / "current"
    original.mkdir()
    current.mkdir()
    (original / "secret.txt").write_text("no")
    (original / "public.txt").write_text("yes")
    (original / "secret.txt").chmod(0)
    try:
        assert save_author_tree(original, store, LINEAGE, GEN) == 1
    finally:
        (original / "secret.txt").chmod(0o600)
    assert restore_author_tree(store, LINEAGE, GEN, current) == 1
    assert (current / "public.txt").read_text() == "yes"
    assert not (current / "secret.txt").exists()
