"""First-prompt delivery and cwd pre-trust: pure helpers, validated by name."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.config.launchers import TomlLauncherCatalog
from cheeseless.domain.launch_delivery import (
    PERMISSION_PROFILES,
    PROMPT_MODES,
    TRUST_PROFILES,
    LaunchDeliveryError,
    bypass_claude_settings,
    first_prompt_delivery,
    trusted_claude_json,
)
from cheeseless.domain.launcher import LaunchProfile
from cheeseless.session_options import SessionOptionError


def _catalog(tmp_path: Path, body: str) -> TomlLauncherCatalog:
    config = tmp_path / "cfg"
    config.mkdir(mode=0o700)
    toml = config / "launchers.toml"
    toml.write_text(body)
    toml.chmod(0o600)
    return TomlLauncherCatalog(toml)


def test_known_values() -> None:
    assert "argv" in PROMPT_MODES
    assert "claude-json" in TRUST_PROFILES
    assert "claude-bypass" in PERMISSION_PROFILES


def test_config_parses_new_keys(tmp_path: Path) -> None:
    cat = _catalog(
        tmp_path,
        '[launchers.a]\ncommand = ["a"]\nmodel = "m"\n'
        'initial_prompt = "argv"\ntrust = "claude-json"\npermissions = "claude-bypass"\n',
    )
    profile = cat.get("a").profile
    assert (profile.initial_prompt, profile.trust, profile.permissions) == (
        "argv",
        "claude-json",
        "claude-bypass",
    )


def test_absent_keys_default_to_none(tmp_path: Path) -> None:
    cat = _catalog(tmp_path, '[launchers.a]\ncommand = ["a"]\nmodel = "m"\n')
    assert cat.get("a").profile == LaunchProfile()
    assert cat.get("a").profile_error is None


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ('initial_prompt = "stdin"', "initial_prompt"),
        ("initial_prompt = 3", "initial_prompt"),
        ('trust = "vendor-x"', "trust"),
        ("trust = true", "trust"),
        ('permissions = "vendor-x"', "permissions"),
        ('permissions = ["claude-bypass"]', "permissions"),
        ('permissions = "claude-bypass"', "initial_prompt"),
    ],
)
def test_invalid_values_fail_clearly(tmp_path: Path, line: str, key: str) -> None:
    cat = _catalog(tmp_path, f'[launchers.a]\ncommand = ["a"]\nmodel = "m"\n{line}\n')
    error = cat.get("a").profile_error
    assert error is not None
    assert "'a'" in error
    assert key in error
    assert "stdin" not in error
    assert "vendor-x" not in error


def test_trusted_claude_json_from_nothing() -> None:
    out = json.loads(trusted_claude_json(None, "/work/proj"))
    assert out["projects"]["/work/proj"]["hasTrustDialogAccepted"] is True
    assert out["hasCompletedOnboarding"] is True


def test_trusted_claude_json_keeps_other_keys_and_projects() -> None:
    seed = json.dumps(
        {"theme": "dark", "projects": {"/other": {"allowedTools": ["x"]}, "/work/proj": {"k": 1}}}
    ).encode()
    out = json.loads(trusted_claude_json(seed, "/work/proj"))
    assert out["theme"] == "dark"
    assert out["projects"]["/other"] == {"allowedTools": ["x"]}
    assert out["projects"]["/work/proj"] == {"k": 1, "hasTrustDialogAccepted": True}


def test_trusted_claude_json_does_not_mutate_input() -> None:
    seed = b'{"projects": {}}'
    trusted_claude_json(seed, "/w")
    assert seed == b'{"projects": {}}'


@pytest.mark.parametrize(
    "bad", [b"not json", b"[1]", b'{"projects": 3}', b'{"projects": {"/w": 1}}']
)
def test_trusted_claude_json_refuses_malformed_seed(bad: bytes) -> None:
    with pytest.raises(LaunchDeliveryError):
        trusted_claude_json(bad, "/w")


def test_small_prompt_goes_to_argv_verbatim() -> None:
    delivery = first_prompt_delivery("do it", stage_dir="/home/x", limit=100)
    assert delivery.argv == "do it"
    assert delivery.staged is None


def test_large_prompt_is_staged_and_argv_points_at_it() -> None:
    delivery = first_prompt_delivery("x" * 500, stage_dir="/home/x", limit=100)
    assert delivery.staged is not None
    rel, data = delivery.staged
    assert data == b"x" * 500
    assert not rel.startswith("/")
    assert f"/home/x/{rel}" in delivery.argv
    assert len(delivery.argv) < 300


def test_plan_delivery_is_a_no_op_without_keys() -> None:
    from cheeseless.session_delivery import plan_delivery

    seeds = ((".claude.json", b"{}"),)
    plan = plan_delivery(
        seeds, home="/h", cwd="/w", trust_profile=None, prompt_delivery=None, first_prompt="p"
    )
    assert plan.seeds == seeds
    assert plan.extra_argv == ()


def test_plan_delivery_replaces_the_operator_seed_content_not_the_seed() -> None:
    from cheeseless.session_delivery import plan_delivery

    seeds = ((".claude.json", b'{"theme": "dark"}'), ("other", b"x"))
    plan = plan_delivery(
        seeds,
        home="/h",
        cwd="/w",
        trust_profile="claude-json",
        prompt_delivery=None,
        first_prompt=None,
    )
    names = [rel for rel, _ in plan.seeds]
    assert names.count(".claude.json") == 1
    doc = json.loads(dict(plan.seeds)[".claude.json"])
    assert doc["theme"] == "dark"
    assert doc["projects"]["/w"]["hasTrustDialogAccepted"] is True
    assert seeds[0][1] == b'{"theme": "dark"}'


def test_plan_delivery_appends_prompt_and_stages_a_large_one() -> None:
    from cheeseless.session_delivery import plan_delivery

    small = plan_delivery(
        (), home="/h", cwd="/w", trust_profile=None, prompt_delivery="argv", first_prompt="go"
    )
    assert small.extra_argv == ("go",)
    big = plan_delivery(
        (),
        home="/h",
        cwd="/w",
        trust_profile=None,
        prompt_delivery="argv",
        first_prompt="y" * 5000,
    )
    assert len(big.extra_argv) == 1 and "/h/" in big.extra_argv[0]
    assert len(big.seeds) == 1


def test_plan_delivery_refuses_unknown_names() -> None:
    from cheeseless.session_delivery import plan_delivery

    with pytest.raises(SessionOptionError):
        plan_delivery(
            (), home="/h", cwd="/w", trust_profile="x", prompt_delivery=None, first_prompt=None
        )


def test_bypass_claude_settings_from_nothing() -> None:
    assert json.loads(bypass_claude_settings(None)) == {"skipDangerousModePermissionPrompt": True}


def test_bypass_claude_settings_keeps_other_keys() -> None:
    seed = b'{"env": {"DISABLE_AUTOUPDATER": "1"}, "skipDangerousModePermissionPrompt": false}'
    out = json.loads(bypass_claude_settings(seed))
    assert out == {"env": {"DISABLE_AUTOUPDATER": "1"}, "skipDangerousModePermissionPrompt": True}


@pytest.mark.parametrize("bad", [b"not json", b"[1]", b"\xff"])
def test_bypass_claude_settings_refuses_malformed_seed(bad: bytes) -> None:
    with pytest.raises(LaunchDeliveryError) as info:
        bypass_claude_settings(bad)
    assert "not json" not in str(info.value)


def _bypass_plan(seeds: tuple[tuple[str, bytes], ...] = (), first_prompt: str | None = "go"):
    from cheeseless.session_delivery import plan_delivery

    return plan_delivery(
        seeds,
        home="/h",
        cwd="/w",
        trust_profile=None,
        prompt_delivery="argv",
        first_prompt=first_prompt,
        permission_profile="claude-bypass",
    )


def test_plan_delivery_bypass_puts_the_mode_before_the_prompt_and_stages_consent() -> None:
    plan = _bypass_plan()
    assert plan.extra_argv == ("--permission-mode", "bypassPermissions", "go")
    settings = dict(plan.seeds)[".claude/settings.json"]
    assert json.loads(settings)["skipDangerousModePermissionPrompt"] is True


def test_plan_delivery_bypass_merges_into_the_operator_settings_seed() -> None:
    seeds = ((".claude/settings.json", b'{"theme": "dark"}'),)
    plan = _bypass_plan(seeds)
    names = [rel for rel, _ in plan.seeds]
    assert names.count(".claude/settings.json") == 1
    doc = json.loads(dict(plan.seeds)[".claude/settings.json"])
    assert doc == {"theme": "dark", "skipDangerousModePermissionPrompt": True}
    assert seeds[0][1] == b'{"theme": "dark"}'


@pytest.mark.parametrize("first_prompt", [None, ""])
def test_plan_delivery_bypass_needs_a_host_prompt(first_prompt: str | None) -> None:
    seeds = ((".claude/settings.json", b"{}"),)
    plan = _bypass_plan(seeds, first_prompt=first_prompt)
    assert plan.extra_argv == ()
    assert plan.seeds == seeds


def test_plan_delivery_bypass_needs_the_prompt_delivery_key() -> None:
    from cheeseless.session_delivery import plan_delivery

    plan = plan_delivery(
        (),
        home="/h",
        cwd="/w",
        trust_profile=None,
        prompt_delivery=None,
        first_prompt="go",
        permission_profile="claude-bypass",
    )
    assert plan.extra_argv == ()
    assert plan.seeds == ()


def test_plan_delivery_refuses_an_unknown_permission_profile() -> None:
    from cheeseless.session_delivery import plan_delivery

    with pytest.raises(SessionOptionError):
        plan_delivery(
            (),
            home="/h",
            cwd="/w",
            trust_profile=None,
            prompt_delivery=None,
            first_prompt=None,
            permission_profile="yolo",
        )


def test_plan_delivery_bypass_reports_a_malformed_settings_seed() -> None:
    with pytest.raises(SessionOptionError):
        _bypass_plan(((".claude/settings.json", b"[]"),))


@pytest.mark.parametrize("rel", [".claude", ".claude/settings.json/x"])
def test_plan_delivery_bypass_refuses_a_seed_that_clashes_with_the_settings_file(
    rel: str,
) -> None:
    with pytest.raises(SessionOptionError) as info:
        _bypass_plan(((rel, b"secret-ish"),))
    assert rel in str(info.value)
    assert "secret-ish" not in str(info.value)


def test_plan_delivery_bypass_keeps_sibling_claude_seeds() -> None:
    seeds = ((".claude/commands/x.md", b"cmd"),)
    plan = _bypass_plan(seeds)
    assert dict(plan.seeds)[".claude/commands/x.md"] == b"cmd"
    assert ".claude/settings.json" in dict(plan.seeds)


def test_trust_refuses_a_seed_below_claude_json() -> None:
    from cheeseless.session_delivery import plan_delivery

    with pytest.raises(SessionOptionError):
        plan_delivery(
            ((".claude.json/x", b"{}"),),
            home="/h",
            cwd="/w",
            trust_profile="claude-json",
            prompt_delivery=None,
            first_prompt=None,
        )
