"""The doctor finds what would go wrong later, and says how to fix it."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cheeseless import doctor
from cheeseless.doctor import Check
from tests.e2e.world import CRITERIA, World
from tests.test_operator import settle


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    world = World(tmp_path, monkeypatch)
    settle(world)
    return world


LAUNCHER = '{name = "command", command = ["kity", "{command...}"]}'


def find(world: World, name: str) -> Check:
    """What the doctor says about ``name``; the worst of it when that is more than one line."""
    found = [check for check in doctor.examine(world.repo) if check.name == name]
    return max(found, key=lambda check: ("ok", "warn", "FAIL").index(check.level))


def change(world: World, old: str, new: str) -> None:
    settings = world.root / "config" / "cheeseless" / "config.toml"
    text = settings.read_text()
    assert old in text
    settings.write_text(text.replace(old, new))


def test_a_machine_that_is_ready(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert doctor.main(world.repo) == 0
    lines = capsys.readouterr().out.splitlines()
    names = ("boxes", "git", "state", "settings", "engine", "scripted-coder", "contract")
    assert all(any(f" {name}: " in line for line in lines) for name in names)
    assert not any(line.startswith("FAIL") for line in lines) and lines[-1] == "Ready."


@pytest.mark.parametrize(("uid", "level"), [(0, "warn"), (1000, "ok")])
def test_root_is_warned(
    world: World, monkeypatch: pytest.MonkeyPatch, uid: int, level: str
) -> None:
    monkeypatch.setattr(doctor, "has_overlay", lambda: True)
    monkeypatch.setattr(doctor.os, "geteuid", lambda: uid)
    assert find(world, "boxes").level == level


def test_ubuntu_that_forbids_boxes(
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The error is the one that Ubuntu 24.04 gives; that kernel cannot be had here."""
    forbidden = tmp_path / "bin" / "bwrap"
    forbidden.parent.mkdir()
    forbidden.write_text(
        "#!/bin/sh\necho 'bwrap: setting up uid map: Permission denied' >&2\nexit 1\n"
    )
    forbidden.chmod(0o755)
    monkeypatch.setenv("PATH", str(forbidden.parent), prepend=":")
    switch = tmp_path / "restricted"
    switch.write_text("1\n")
    monkeypatch.setattr(doctor, "_RESTRICTED", switch)
    found = find(world, "boxes")
    assert found.level == "FAIL" and "setting up uid map" in found.text
    assert f"profile bwrap {forbidden} flags=(unconfined)" in found.fix
    command = found.fix.split("\n", 1)[1].split(" | sudo", 1)[0]
    profile = subprocess.run(command, shell=True, capture_output=True, text=True).stdout
    assert profile.splitlines()[-2:] == ["  userns,", "}"] and "/etc/apparmor.d/bwrap" in found.fix
    assert doctor.main(world.repo) == 1
    assert "Something has to be fixed first." in capsys.readouterr().out
    switch.write_text("0\n")
    assert find(world, "boxes").fix == ""


@pytest.mark.skipif(not Path("/usr/bin/bwrap.090").exists(), reason="needs an old bubblewrap")
def test_a_bubblewrap_without_overlays(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "bwrap").symlink_to("/usr/bin/bwrap.090")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=":")
    doctor.has_overlay.cache_clear()
    try:
        found = find(world, "boxes")
    finally:
        doctor.has_overlay.cache_clear()
    assert found.level == "warn" and "0.11" in found.fix


@pytest.mark.parametrize(
    ("old", "new", "name", "reason"),
    [
        ('driver = "command"', 'driver = "telnet"', "scripted-coder", "telnet"),
        ('command = ["python3"', 'command = ["pythom4"', "scripted-coder", "pythom4"),
        ("[roles]", 'engine = "cron"\n[roles]', "engine", "cron"),
        ("[roles]", f"engine = {LAUNCHER}\n[roles]", "engine", "kity is not on PATH"),
        ("[limits]", "[limits]\nluck = 7", "settings", "luck"),
        ("[limits]", '[sandbox]\nmounts = ["/nowhere"]\n[limits]', "scripted-coder", "/nowhere"),
    ],
)
def test_settings_that_cannot_work(
    world: World, old: str, new: str, name: str, reason: str
) -> None:
    change(world, old, new)
    found = find(world, name)
    assert found.level == "FAIL" and reason in found.text


def test_an_agent_without_credentials(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NEEDED_TOKEN", raising=False)
    change(world, "[agents.scripted-coder]", '[agents.scripted-coder]\nenv = ["NEEDED_TOKEN"]')
    found = find(world, "scripted-coder")
    assert found.level == "FAIL" and "set NEEDED_TOKEN" in found.text
    monkeypatch.setenv("NEEDED_TOKEN", "x")
    assert find(world, "scripted-coder").level == "ok"


def test_hosts_that_cannot_be_reached_are_only_a_warning(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HTTPS_PROXY", "https_proxy"):
        monkeypatch.delenv(name, raising=False)
    world.hosts = ("nowhere.invalid",)
    settle(world)
    found = find(world, "scripted-coder")
    assert found.level == "warn" and "cannot reach nowhere.invalid" in found.text


def test_state_inside_the_repository(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(world.repo / ".state"))
    found = find(world, "state")
    assert found.level == "FAIL" and "inside the repository" in found.text


def test_the_directory_of_this_repository_is_named(world: World) -> None:
    """It follows the path: whoever moves a repository has to rename it."""
    assert find(world, "state").text == str(world.project.root)


def test_a_place_that_everybody_on_the_machine_can_change(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All of a Windows drive looks like that under WSL, so it is no reason to refuse work."""
    shared = tmp_path / "shared"
    shared.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(shared))
    for mode, level in ((0o755, "ok"), (0o777, "warn"), (0o1777, "ok")):
        shared.chmod(mode)
        found = find(world, "state")
        assert found.level == level, oct(mode)
        assert (f"may replace what is in {shared}" in found.text) == (level == "warn")


def test_a_disk_that_is_nearly_full(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    left = shutil.disk_usage("/")._replace(free=300_000_000)
    monkeypatch.setattr(doctor.shutil, "disk_usage", lambda _path: left)
    found = find(world, "state")
    assert found.level == "warn" and "has 300 MB left" in found.text


def test_a_contract_that_needs_a_tool_which_no_box_has(world: World) -> None:
    world.contract(criteria=CRITERIA.replace("[python3,", "[pythom3,"))
    found = find(world, "contract")
    assert found.level == "FAIL" and "pythom3: command not found in a box" in found.text


def test_a_contract_with_problems(world: World) -> None:
    world.contract("", "task: slug\n")
    found = find(world, "contract")
    assert found.level == "FAIL" and "spec.md" in found.text


def test_outside_a_repository(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert doctor.main(tmp_path) == 0
    assert "only this machine is checked" in capsys.readouterr().out
    assert shutil.which("bwrap")  # or none of this means anything
