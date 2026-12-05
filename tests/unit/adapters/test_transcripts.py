"""Transcript adapters: synthetic harness records become role-event drafts (ADR 0031).

Every fixture here is invented. Nothing reads a real transcript.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.transcripts import FORMATS, format_for
from cheeseless.domain.role_events import Draft, Kind


def line(**record: object) -> str:
    return json.dumps(record)


def claude(record: str) -> list[Draft]:
    return FORMATS["claude-jsonl"].parse(record)


def codex(record: str) -> list[Draft]:
    return FORMATS["codex-rollout"].parse(record)


def test_formats_cover_every_declared_profile_name() -> None:
    from cheeseless.domain.launch_delivery import TRANSCRIPT_FORMATS

    assert set(FORMATS) == set(TRANSCRIPT_FORMATS)
    assert format_for("claude-jsonl") is FORMATS["claude-jsonl"]
    assert format_for(None) is None
    with pytest.raises(ValueError, match="transcript"):
        format_for("nope")


# --- Claude Code session jsonl -------------------------------------------------------------


def test_claude_user_string_and_assistant_text() -> None:
    user = claude(line(type="user", timestamp="2026-12-05T10:00:00Z", message={"content": "hi"}))
    assert [(d.kind, d.speaker, d.text, d.ts) for d in user] == [
        (Kind.MESSAGE, "user", "hi", "2026-12-05T10:00:00Z")
    ]
    reply = claude(line(type="assistant", message={"content": [{"type": "text", "text": "on it"}]}))
    assert [(d.kind, d.speaker, d.text, d.ts) for d in reply] == [
        (Kind.MESSAGE, "assistant", "on it", None)
    ]


def test_claude_tool_use_and_result_pair() -> None:
    calls = claude(
        line(
            type="assistant",
            message={
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "Bash",
                        "input": {"command": "ls"},
                    }
                ]
            },
        )
    )
    assert len(calls) == 1
    assert (calls[0].kind, calls[0].tool_call_id, calls[0].tool) == (
        Kind.TOOL_CALL,
        "toolu_1",
        "Bash",
    )
    assert json.loads(calls[0].text) == {"command": "ls"}
    results = claude(
        line(
            type="user",
            message={
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": [
                            {"type": "text", "text": "a.py"},
                            {"type": "text", "text": "b.py"},
                        ],
                        "is_error": True,
                    }
                ]
            },
        )
    )
    assert [(d.kind, d.tool_call_id, d.text, d.is_error) for d in results] == [
        (Kind.TOOL_RESULT, "toolu_1", "a.py\nb.py", True)
    ]


def test_claude_one_record_can_hold_several_blocks_in_order() -> None:
    drafts = claude(
        line(
            type="assistant",
            message={
                "content": [
                    {"type": "text", "text": "running"},
                    {"type": "tool_use", "id": "t", "name": "Read", "input": {}},
                ]
            },
        )
    )
    assert [d.kind for d in drafts] == [Kind.MESSAGE, Kind.TOOL_CALL]


def test_claude_thinking_blocks_are_never_forwarded() -> None:
    drafts = claude(
        line(
            type="assistant",
            message={"content": [{"type": "thinking", "thinking": "SECRET-REASONING"}]},
        )
    )
    assert drafts == []


@pytest.mark.parametrize(
    "record",
    [
        line(type="file-history-snapshot", snapshot={"a": "PAYLOAD"}),
        line(type="queue-operation", content="PAYLOAD"),
        line(type="assistant", message={"content": [{"type": "hologram", "x": "PAYLOAD"}]}),
        "not json at all PAYLOAD",
        "[1, 2, 3]",
        line(no_type="PAYLOAD"),
    ],
)
def test_claude_unknown_records_report_kind_and_size_only(record: str) -> None:
    drafts = claude(record)
    assert len(drafts) == 1
    assert (drafts[0].kind, drafts[0].status) == (Kind.STATUS, "unknown_record")
    assert "PAYLOAD" not in drafts[0].text
    assert f"size={len(record.encode())}" in drafts[0].text


def test_claude_unknown_kind_is_sanitised() -> None:
    drafts = claude(line(type="x" * 500 + "\n<script>"))
    assert len(drafts[0].text) <= 80
    assert "<" not in drafts[0].text


def test_claude_bad_timestamp_is_dropped() -> None:
    drafts = claude(line(type="user", timestamp="yesterday", message={"content": "x"}))
    assert drafts[0].ts is None


def test_claude_non_string_text_is_tolerated() -> None:
    drafts = claude(line(type="user", message={"content": [{"type": "text", "text": 7}]}))
    assert [(d.kind, d.text) for d in drafts] == [(Kind.MESSAGE, "")]


# --- Codex rollout -------------------------------------------------------------------------


def test_codex_messages() -> None:
    out = codex(
        line(
            timestamp="2026-12-05T10:00:00.123Z",
            type="response_item",
            payload={
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "hello"}],
            },
        )
    )
    assert [(d.kind, d.speaker, d.text, d.ts) for d in out] == [
        (Kind.MESSAGE, "assistant", "hello", "2026-12-05T10:00:00.123Z")
    ]
    user = codex(
        line(
            type="response_item",
            payload={
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "q"}],
            },
        )
    )
    assert user[0].speaker == "user"


def test_codex_function_call_and_output() -> None:
    call = codex(
        line(
            type="response_item",
            payload={
                "type": "function_call",
                "name": "shell",
                "arguments": '{"command":["ls"]}',
                "call_id": "c1",
            },
        )
    )
    assert (call[0].kind, call[0].tool, call[0].tool_call_id, call[0].text) == (
        Kind.TOOL_CALL,
        "shell",
        "c1",
        '{"command":["ls"]}',
    )
    out = codex(
        line(
            type="response_item",
            payload={"type": "function_call_output", "call_id": "c1", "output": "ok"},
        )
    )
    assert (out[0].kind, out[0].tool_call_id, out[0].text, out[0].is_error) == (
        Kind.TOOL_RESULT,
        "c1",
        "ok",
        False,
    )


def test_codex_session_meta_is_started_and_bookkeeping_is_silent() -> None:
    started = codex(line(type="session_meta", payload={"id": "PAYLOAD", "cwd": "/x"}))
    assert [(d.kind, d.status, d.text) for d in started] == [(Kind.STATUS, "started", "")]
    for kind in ("event_msg", "turn_context"):
        assert codex(line(type=kind, payload={"type": "token_count"})) == []


def test_codex_reasoning_is_never_forwarded() -> None:
    assert (
        codex(line(type="response_item", payload={"type": "reasoning", "summary": ["PAYLOAD"]}))
        == []
    )


@pytest.mark.parametrize(
    "record",
    [
        line(type="response_item", payload={"type": "web_search_call", "q": "PAYLOAD"}),
        line(type="mystery", payload={"x": "PAYLOAD"}),
        line(
            type="response_item",
            payload={
                "type": "message",
                "role": "developer",
                "content": [{"type": "input_text", "text": "PAYLOAD"}],
            },
        ),
        "garbage PAYLOAD",
    ],
)
def test_codex_unknown_records_report_kind_and_size_only(record: str) -> None:
    drafts = codex(record)
    assert len(drafts) == 1
    assert (drafts[0].kind, drafts[0].status) == (Kind.STATUS, "unknown_record")
    assert "PAYLOAD" not in drafts[0].text
    assert f"size={len(record.encode())}" in drafts[0].text


# --- locating the transcript inside a HOME -------------------------------------------------


def touch(path: Path, mtime: float) -> Path:
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n")
    os.utime(path, (mtime, mtime))
    return path


def test_claude_finder_picks_the_newest_session_file(tmp_path: Path) -> None:
    touch(tmp_path / ".claude/projects/-w/old.jsonl", 100)
    new = touch(tmp_path / ".claude/projects/-w/new.jsonl", 200)
    touch(tmp_path / ".claude/projects/-w/notes.txt", 300)
    assert FORMATS["claude-jsonl"].find(tmp_path) == new
    assert FORMATS["claude-jsonl"].find(tmp_path / "missing") is None


def test_codex_finder_walks_the_dated_tree(tmp_path: Path) -> None:
    touch(tmp_path / ".codex/sessions/2026/12/04/rollout-a.jsonl", 100)
    new = touch(tmp_path / ".codex/sessions/2026/12/05/rollout-b.jsonl", 200)
    touch(tmp_path / ".codex/sessions/2026/12/05/other.jsonl", 300)
    assert FORMATS["codex-rollout"].find(tmp_path) == new


def test_finders_ignore_symlinks(tmp_path: Path) -> None:
    real = touch(tmp_path / "elsewhere/leak.jsonl", 500)
    link_dir = tmp_path / ".claude/projects/-w"
    link_dir.mkdir(parents=True)
    (link_dir / "x.jsonl").symlink_to(real)
    assert FORMATS["claude-jsonl"].find(tmp_path) is None


def test_finders_refuse_symlinked_directory_components(tmp_path: Path) -> None:
    from cheeseless.adapters.outbound.transcripts.common import find_claude, find_codex

    outside = tmp_path / "outside"
    (outside / "projects" / "p").mkdir(parents=True)
    (outside / "projects" / "p" / "s.jsonl").write_text("{}\n")
    home = tmp_path / "home"
    home.mkdir()
    (home / ".claude").symlink_to(outside)
    assert find_claude(home) is None
    day = tmp_path / "cx" / "sessions" / "2026" / "01" / "02"
    day.mkdir(parents=True)
    (day / "rollout-1.jsonl").write_text("{}\n")
    (home / ".codex").symlink_to(tmp_path / "cx")
    assert find_codex(home) is None
