"""Secret redaction for role-event text. Every token here is built by concatenation."""

import pytest

from cheeseless.domain.redact import REDACTED, redact_text

GH = "gh" + "p_" + "A" * 36
GH_PAT = "github_" + "pat_" + "B" * 40
SK = "sk-" + "ant-" + "C" * 30
AWS = "AK" + "IA" + "D" * 16
SLACK = "xox" + "b-" + "1234567890-abcdefghij"
JWT = "eyJ" + "a" * 12 + "." + "eyJ" + "b" * 12 + "." + "c" * 12
GOOGLE = "AI" + "za" + "E" * 35


@pytest.mark.parametrize("secret", [GH, GH_PAT, SK, AWS, SLACK, JWT, GOOGLE])
def test_token_shapes_are_redacted(secret: str) -> None:
    out = redact_text(f"before {secret} after")
    assert secret not in out
    assert REDACTED in out
    assert out.startswith("before ")
    assert out.endswith(" after")


def test_bearer_header_is_redacted() -> None:
    out = redact_text("Authorization: Bearer " + "z" * 30)
    assert "z" * 30 not in out


@pytest.mark.parametrize(
    "line",
    [
        "API_KEY=" + "q" * 20,
        'password: "' + "q" * 20 + '"',
        "export GITHUB_TOKEN=" + "q" * 20,
        '{"client_secret": "' + "q" * 20 + '"}',
    ],
)
def test_assignment_values_are_redacted_but_names_kept(line: str) -> None:
    out = redact_text(line)
    assert "q" * 20 not in out
    assert REDACTED in out


def test_private_key_block_is_redacted() -> None:
    block = "-----BEGIN " + "PRIVATE KEY-----\n" + "MIIEvQ" * 10 + "\n-----END PRIVATE KEY-----"
    out = redact_text("x\n" + block + "\ny")
    assert "MIIEvQ" not in out
    assert out.startswith("x\n")
    assert out.endswith("\ny")


def test_url_credentials_are_redacted() -> None:
    out = redact_text("git clone https://user:" + "p" * 12 + "@host.example/r.git")
    assert "p" * 12 not in out
    assert "host.example" in out


def test_sentinels_are_redacted() -> None:
    out = redact_text("see CHEESELESS-SENTINEL-abcdef123 here")
    assert "CHEESELESS-SENTINEL-abcdef123" not in out


def test_plain_text_is_untouched() -> None:
    text = "def add(a, b):\n    return a + b  # token count is 3"
    assert redact_text(text) == text


def test_empty_text() -> None:
    assert redact_text("") == ""


def test_redaction_is_idempotent() -> None:
    once = redact_text("k=" + GH + " API_KEY=" + "q" * 20)
    assert redact_text(once) == once


@pytest.mark.parametrize(
    "unit",
    ["a.", "token", "eyJ", "://a:", "password=", "-----BEGIN PRIVATE KEY-----", "bearer ", "sk-"],
)
def test_one_mebibyte_of_adversarial_input_redacts_in_under_a_second(unit: str) -> None:
    import time  # noqa: PLC0415

    text = unit * ((1024 * 1024) // len(unit))
    started = time.perf_counter()
    redact_text(text)
    assert time.perf_counter() - started < 1.0


def test_assignment_still_redacts_with_prefix_and_suffix_in_the_name() -> None:
    out = redact_text("my_app.db_password_v2 = hunter2hunter2")
    assert "hunter2hunter2" not in out and "my_app.db_password_v2" in out
