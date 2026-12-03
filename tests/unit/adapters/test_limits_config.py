"""``limits.toml``: trust rules, parsing, defaults."""

from pathlib import Path

import pytest

from cheeseless.adapters.outbound.config.limits import (
    LimitsConfigError,
    default_config_path,
    load_limits,
)
from cheeseless.domain.limits import DEFAULT, ContractLimits


def _write(tmp_path: Path, text: str, mode: int = 0o600) -> Path:
    cfg = tmp_path / "cfg"
    cfg.mkdir(exist_ok=True)
    cfg.chmod(0o700)
    path = cfg / "limits.toml"
    path.write_text(text)
    path.chmod(mode)
    return path


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    assert load_limits(tmp_path / "nope" / "limits.toml") == DEFAULT


def test_reads_keys_and_defaults_the_rest(tmp_path: Path) -> None:
    path = _write(tmp_path, "description_chars = 900\nspec_chars = 1000000\n")
    limits = load_limits(path)
    assert limits == ContractLimits(description_chars=900, spec_chars=1_000_000)


def test_empty_file_is_defaults(tmp_path: Path) -> None:
    assert load_limits(_write(tmp_path, "")) == DEFAULT


@pytest.mark.parametrize(
    "text",
    [
        "bogus = 1",
        "description_chars = 0",
        "description_chars = -4",
        "description_chars = true",
        'description_chars = "500"',
        "description_chars = 1.5",
        "description_chars = [",
    ],
)
def test_bad_content_is_refused(tmp_path: Path, text: str) -> None:
    with pytest.raises(LimitsConfigError):
        load_limits(_write(tmp_path, text))


def test_group_writable_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(LimitsConfigError):
        load_limits(_write(tmp_path, "spec_chars = 9", mode=0o664))


def test_symlink_is_refused(tmp_path: Path) -> None:
    real = _write(tmp_path, "spec_chars = 9")
    link = real.with_name("link.toml")
    link.symlink_to(real)
    with pytest.raises(LimitsConfigError):
        load_limits(link)


def test_file_inside_forbidden_root_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path, "spec_chars = 9")
    with pytest.raises(LimitsConfigError):
        load_limits(path, forbidden=(tmp_path,))


def test_default_path_follows_xdg(tmp_path: Path) -> None:
    assert default_config_path({"XDG_CONFIG_HOME": str(tmp_path)}) == (
        tmp_path / "cheeseless" / "limits.toml"
    )
    assert default_config_path({"XDG_CONFIG_HOME": "rel"}).name == "limits.toml"
