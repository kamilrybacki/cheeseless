from pathlib import Path

from cheeseless.app.contract import has_public_tests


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
