from pathlib import Path
from types import SimpleNamespace

from cheeseless.app.contract import (
    contract_paths_have_tests,
    empty_contract_warning,
    has_public_tests,
)


def test_missing_contract_dir_has_no_public_tests(tmp_path: Path):
    assert not has_public_tests(tmp_path)


def test_criteria_and_spec_alone_are_not_public_tests(tmp_path: Path):
    contract = tmp_path / "contract"
    contract.mkdir()
    (contract / "criteria.yaml").write_text("build: []\n")
    (contract / "spec.md").write_text("# spec\n")
    assert not has_public_tests(tmp_path)


def test_nested_python_source_counts(tmp_path: Path):
    nested = tmp_path / "contract" / "pkg"
    nested.mkdir(parents=True)
    (nested / "test_a.py").write_text("def test_a():\n    pass\n")
    assert has_public_tests(tmp_path)


def test_a_directory_named_like_a_module_does_not_count(tmp_path: Path):
    (tmp_path / "contract" / "odd.py").mkdir(parents=True)
    assert not has_public_tests(tmp_path)


def test_a_symlinked_python_file_does_not_count(tmp_path: Path):
    """ADR 0028: the answer must not depend on what a link points at."""
    outside = tmp_path / "outside.py"
    outside.write_text("def test_x():\n    pass\n")
    contract = tmp_path / "acc" / "contract"
    contract.mkdir(parents=True)
    (contract / "test_link.py").symlink_to(outside)
    assert not has_public_tests(tmp_path / "acc")


def test_a_symlinked_directory_is_not_followed(tmp_path: Path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "test_a.py").write_text("def test_a():\n    pass\n")
    contract = tmp_path / "acc" / "contract"
    contract.mkdir(parents=True)
    (contract / "linked").symlink_to(real, target_is_directory=True)
    assert not has_public_tests(tmp_path / "acc")


def test_a_symlinked_contract_directory_is_not_followed(tmp_path: Path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "test_a.py").write_text("def test_a():\n    pass\n")
    (tmp_path / "acc").mkdir()
    (tmp_path / "acc" / "contract").symlink_to(real, target_is_directory=True)
    assert not has_public_tests(tmp_path / "acc")


def test_a_real_file_next_to_a_link_still_counts(tmp_path: Path):
    contract = tmp_path / "contract"
    contract.mkdir()
    (contract / "test_real.py").write_text("def test_r():\n    pass\n")
    (contract / "dangling.py").symlink_to(tmp_path / "missing.py")
    assert has_public_tests(tmp_path)


def test_tree_paths_with_python_source_count():
    assert contract_paths_have_tests(["contract/criteria.yaml", "contract/pkg/test_a.py"])


def test_tree_paths_without_python_source_do_not_count():
    assert not contract_paths_have_tests(["contract/criteria.yaml", "contract/spec.md"])
    assert not contract_paths_have_tests([])


class _Repo:
    def __init__(self, paths):
        self.paths = paths
        self.asked = None

    def blobs_under(self, tree, prefix):
        self.asked = (tree, prefix)
        return tuple(SimpleNamespace(path=p) for p in self.paths)


class _Store:
    def __init__(self, proposal):
        self.proposal = proposal

    def load_proposal(self, proposal_id):
        return self.proposal


_PROPOSAL = SimpleNamespace(acceptance_tree="b" * 40)


def test_freeze_warns_on_an_empty_public_contract():
    repo = _Repo(["contract/criteria.yaml", "contract/spec.md"])
    warning = empty_contract_warning(repo, _Store(_PROPOSAL), "p1")
    assert warning is not None and "smoke" in warning
    assert repo.asked == ("b" * 40, "contract")


def test_freeze_does_not_warn_when_the_contract_has_tests():
    repo = _Repo(["contract/test_a.py"])
    assert empty_contract_warning(repo, _Store(_PROPOSAL), "p1") is None


def test_no_warning_for_an_unknown_proposal():
    """The approval itself reports the unknown proposal; the warning adds nothing."""
    assert empty_contract_warning(_Repo([]), _Store(None), "p1") is None
