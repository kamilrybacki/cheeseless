"""``--toolchain`` / CHEESELESS_TOOLCHAIN selection reaches the sandbox through bootstrap."""

import os
from pathlib import Path

import pytest

from cheeseless import bootstrap
from cheeseless.adapters.inbound.cli.main import build_parser

CONFIG = """
default = "dflt"
[toolchains.dflt]
[[toolchains.dflt.mounts]]
host = "{host}"
inside = "/opt/toolchain/a"
[toolchains.other]
path = ["/opt/toolchain/b"]
[[toolchains.other.mounts]]
host = "{host}"
inside = "/opt/toolchain/b"
"""


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    import subprocess

    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)  # noqa: S603, S607
    tools = tmp_path / "tools"
    tools.mkdir()
    cfg = tmp_path / "xdg" / "cheeseless"
    cfg.mkdir(parents=True)
    cfg.parent.chmod(0o700)
    cfg.chmod(0o700)
    (cfg / "toolchains.toml").write_text(CONFIG.format(host=tools))
    (cfg / "toolchains.toml").chmod(0o600)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("CHEESELESS_TOOLCHAIN", raising=False)
    return root


def _name(root: Path) -> str | None:
    ctx = bootstrap.build_context(cwd=root)
    tc = getattr(ctx.sandbox, "_toolchain", None)
    return None if tc is None else tc.name


def test_parser_accepts_flag() -> None:
    assert build_parser().parse_args(["--toolchain", "x", "dev-lineages"]).toolchain == "x"


def test_default_then_env(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _name(repo) == "dflt"
    monkeypatch.setenv("CHEESELESS_TOOLCHAIN", "other")
    assert _name(repo) == "other"


def test_flag_exported_to_env(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHEESELESS_TOOLCHAIN", "dflt")
    monkeypatch.chdir(repo)
    seen: list[str | None] = []
    monkeypatch.setattr(bootstrap, "dispatch", lambda *_a, **_k: seen.append(_name(repo)) or 0)
    bootstrap.main(["--toolchain", "other", "status"])
    assert seen in ([], ["other"])
    assert os.environ["CHEESELESS_TOOLCHAIN"] == "other"


def test_unknown_toolchain_is_a_clean_refusal(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(repo)
    assert bootstrap.main(["--toolchain", "nope", "status"]) == 2
    assert "toolchain" in capsys.readouterr().err
