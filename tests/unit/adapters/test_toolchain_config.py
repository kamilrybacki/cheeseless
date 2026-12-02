"""``toolchains.toml``: trust rules, parsing and name selection."""

from pathlib import Path

import pytest

from cheeseless.adapters.outbound.config.toolchains import (
    TomlToolchainCatalog,
    default_config_path,
    selected_name,
)
from cheeseless.domain.toolchain import ToolchainError

GOOD = """
default = "t"
[toolchains.t]
path = ["/opt/toolchain/bin"]
[toolchains.t.env]
UV_OFFLINE = "1"
[[toolchains.t.mounts]]
host = "{host}"
inside = "/opt/toolchain/bin"
[[toolchains.t.mounts]]
host = "{host}"
inside = "/opt/toolchain/cache"
mode = "overlay"
"""


def _write(tmp_path: Path, text: str, mode: int = 0o600) -> Path:
    cfg = tmp_path / "cfg"
    cfg.mkdir(exist_ok=True)
    cfg.chmod(0o700)
    path = cfg / "toolchains.toml"
    path.write_text(text)
    path.chmod(mode)
    return path


def test_loads_default_and_named(tmp_path: Path) -> None:
    path = _write(tmp_path, GOOD.format(host=tmp_path))
    cat = TomlToolchainCatalog(path)
    tc = cat.get(None)
    assert tc is not None and tc.name == "t"
    assert tc.mounts[1].mode == "overlay"
    assert dict(tc.env) == {"UV_OFFLINE": "1"}
    assert cat.get("t") == tc


def test_tilde_expands(tmp_path: Path) -> None:
    text = GOOD.format(host="~/x").replace('host = "~/x"', 'host = "~/x"')
    tc = TomlToolchainCatalog(_write(tmp_path, text)).get("t")
    assert tc is not None
    assert tc.mounts[0].host == str(Path.home() / "x")


def test_no_file_and_no_name_is_none(tmp_path: Path) -> None:
    assert TomlToolchainCatalog(tmp_path / "nope.toml").get(None) is None


def test_named_but_missing_file_refused(tmp_path: Path) -> None:
    with pytest.raises(ToolchainError):
        TomlToolchainCatalog(tmp_path / "cfg" / "nope.toml").get("t")


def test_unknown_name_refused(tmp_path: Path) -> None:
    path = _write(tmp_path, GOOD.format(host=tmp_path))
    with pytest.raises(ToolchainError, match="no toolchain named"):
        TomlToolchainCatalog(path).get("other")


@pytest.mark.parametrize(
    "text",
    [
        "not toml [",
        "extra = 1\n",
        "[toolchains.t]\nmounts = []\nbogus = 1\n",
        '[toolchains.t]\nmounts = [{host = "/a"}]\n',
        '[toolchains.t]\nmounts = [{host = "/a", inside = "/opt/toolchain/a", x = "y"}]\n',
        '[toolchains.t]\npath = "x"\nmounts = [{host = "/a", inside = "/opt/toolchain/a"}]\n',
        '[toolchains.t]\nmounts = [{host = "/a", inside = "/etc/a"}]\n',
        '[toolchains.t.env]\nPATH = "x"\n[[toolchains.t.mounts]]\nhost = "/a"\n'
        'inside = "/opt/toolchain/a"\n',
        '[toolchains."Bad Name"]\nmounts = []\n',
    ],
)
def test_malformed_refused(tmp_path: Path, text: str) -> None:
    with pytest.raises(ToolchainError):
        TomlToolchainCatalog(_write(tmp_path, text)).get("t")


def test_group_writable_refused(tmp_path: Path) -> None:
    path = _write(tmp_path, GOOD.format(host=tmp_path), mode=0o660)
    with pytest.raises(ToolchainError, match="writable"):
        TomlToolchainCatalog(path).get("t")


def test_symlink_refused(tmp_path: Path) -> None:
    real = _write(tmp_path, GOOD.format(host=tmp_path))
    link = real.parent / "link.toml"
    link.symlink_to(real)
    with pytest.raises(ToolchainError):
        TomlToolchainCatalog(link).get("t")


def test_file_inside_forbidden_root_refused(tmp_path: Path) -> None:
    path = _write(tmp_path, GOOD.format(host=tmp_path))
    with pytest.raises(ToolchainError, match="outside the repository"):
        TomlToolchainCatalog(path, forbidden=(tmp_path,)).get("t")


def test_selection_precedence() -> None:
    assert selected_name("flag", {"CHEESELESS_TOOLCHAIN": "env"}) == "flag"
    assert selected_name(None, {"CHEESELESS_TOOLCHAIN": "env"}) == "env"
    assert selected_name(None, {}) is None


def test_default_path_honours_xdg() -> None:
    assert default_config_path({"XDG_CONFIG_HOME": "/x"}) == Path("/x/cheeseless/toolchains.toml")
    assert default_config_path({}) == Path.home() / ".config" / "cheeseless" / "toolchains.toml"
