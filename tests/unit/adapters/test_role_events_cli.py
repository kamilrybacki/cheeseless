"""The host-only ``role-events`` viewer: NDJSON out, read-only, bounded follow."""

import json
from dataclasses import dataclass, field
from io import StringIO

import pytest

from cheeseless.adapters.inbound.cli.main import build_parser
from cheeseless.adapters.inbound.cli.role_events import run_role_events
from cheeseless.domain.role_log import Entry
from cheeseless.ports.store import StoreError

LINEAGE = "demo"


def line(seq: int, kind: str = "message", **extra: object) -> Entry:
    body: dict[str, object] = {
        "schema": "role-event-v1",
        "seq": seq,
        "ts": "2026-12-05T10:00:00Z",
        "role": "coder",
        "kind": kind,
        **extra,
    }
    return Entry(seq, json.dumps(body, separators=(",", ":")))


def exited(seq: int) -> Entry:
    return line(seq, "status", status="exited", detail="")


@dataclass
class ScriptedLog:
    """One snapshot per poll (last repeats). A read-only reader: no write method exists."""

    snapshots: list[list[Entry] | None]
    error: Exception | None = None
    polls: int = 0
    asked: list[tuple[str, str]] = field(default_factory=list)

    def read(self, lineage: str, role: str) -> list[Entry] | None:
        self.asked.append((lineage, role))
        self.polls += 1
        if self.error is not None:
            raise self.error
        return self.snapshots[min(self.polls - 1, len(self.snapshots) - 1)]


@dataclass
class Sleeper:
    slept: list[float] = field(default_factory=list)

    def __call__(self, seconds: float) -> None:
        self.slept.append(seconds)


def run(
    log: ScriptedLog,
    *,
    follow: bool = False,
    limit: int = 500,
    max_polls: int | None = None,
) -> tuple[int, list[str], str]:
    out, err, sleeper = StringIO(), StringIO(), Sleeper()
    code = run_role_events(
        log,
        LINEAGE,
        "coder",
        follow=follow,
        interval=0.5,
        out=out,
        err=err,
        sleep=sleeper,
        limit=limit,
        max_polls=max_polls,
    )
    return code, out.getvalue().splitlines(), err.getvalue()


def seqs(lines: list[str]) -> list[int]:
    return [json.loads(item)["seq"] for item in lines]


def test_once_prints_the_log_oldest_first() -> None:
    log = ScriptedLog([[line(1), line(2), line(3)]])
    code, lines, err = run(log)
    assert (code, seqs(lines), err) == (0, [1, 2, 3], "")
    assert log.asked == [(LINEAGE, "coder")]


def test_once_without_a_log_prints_nothing_and_exits_3() -> None:
    code, lines, err = run(ScriptedLog([None]))
    assert (code, lines, err) == (3, [], "")


def test_limit_keeps_the_newest_entries() -> None:
    log = ScriptedLog([[line(n) for n in range(1, 8)]])
    assert seqs(run(log, limit=3)[1]) == [5, 6, 7]


def test_limit_zero_prints_nothing_and_exits_0() -> None:
    code, lines, _ = run(ScriptedLog([[line(1)]]), limit=0)
    assert (code, lines) == (0, [])


def test_empty_log_exits_0() -> None:
    assert run(ScriptedLog([[]]))[:2] == (0, [])


def test_follow_waits_for_the_log_then_replays_and_stops_at_exit() -> None:
    log = ScriptedLog([None, None, [line(1), exited(2)]])
    code, lines, _ = run(log, follow=True)
    assert (code, seqs(lines)) == (0, [1, 2])
    assert log.polls == 3


def test_follow_prints_only_new_entries_after_the_replay() -> None:
    log = ScriptedLog(
        [[line(1), line(2)], [line(1), line(2)], [line(1), line(2), line(3), exited(4)]]
    )
    code, lines, _ = run(log, follow=True)
    assert (code, seqs(lines)) == (0, [1, 2, 3, 4])


def test_follow_replay_honours_limit_then_streams_everything_new() -> None:
    log = ScriptedLog(
        [[line(n) for n in range(1, 6)], [line(n) for n in range(1, 8)] + [exited(8)]]
    )
    assert seqs(run(log, follow=True, limit=2)[1]) == [4, 5, 6, 7, 8]


def test_follow_stops_when_no_transcript_was_found() -> None:
    status = line(1, "status", status="no_transcript", detail="")
    assert run(ScriptedLog([[status]]), follow=True)[:2] == (0, [status.line])


def test_follow_does_not_stop_on_other_statuses() -> None:
    idle = line(1, "status", status="idle", detail="")
    log = ScriptedLog([[idle], [idle, exited(2)]])
    assert seqs(run(log, follow=True)[1]) == [1, 2]


def test_follow_is_bounded_by_max_polls() -> None:
    log = ScriptedLog([[line(1)]])
    code, lines, _ = run(log, follow=True, max_polls=4)
    assert (code, seqs(lines), log.polls) == (0, [1], 4)


def test_follow_sleeps_the_interval_between_polls() -> None:
    sleeper = Sleeper()
    out = StringIO()
    run_role_events(
        ScriptedLog([None]),
        LINEAGE,
        "coder",
        follow=True,
        interval=0.5,
        out=out,
        err=StringIO(),
        sleep=sleeper,
        limit=5,
        max_polls=3,
    )
    assert sleeper.slept == [0.5, 0.5, 0.5]


def test_follow_reports_a_log_that_vanishes_as_an_error() -> None:
    log = ScriptedLog([[line(1)], None])
    code, lines, err = run(log, follow=True)
    assert (code, seqs(lines)) == (1, [1])
    assert err == "cheeseless role-events: cannot read the role log\n"


def test_follow_survives_a_restarted_seq_counter() -> None:
    log = ScriptedLog([[line(1), line(2), line(3)], [line(1)], [line(1), line(2), exited(3)]])
    assert seqs(run(log, follow=True)[1]) == [1, 2, 3, 1, 2, 3]


@pytest.mark.parametrize(
    "error", [StoreError("secret path /x"), OSError("secret"), ValueError("s")]
)
def test_errors_become_one_fixed_line_without_the_message(error: Exception) -> None:
    code, lines, err = run(ScriptedLog([None], error=error))
    assert (code, lines) == (1, [])
    assert err == "cheeseless role-events: cannot read the role log\n"
    assert "secret" not in err


def test_interrupt_exits_130_silently() -> None:
    code, lines, err = run(ScriptedLog([None], error=KeyboardInterrupt()), follow=True)
    assert (code, lines, err) == (130, [], "")


def test_closed_pipe_exits_0() -> None:
    class Closed(StringIO):
        def write(self, text: str, /) -> int:
            raise BrokenPipeError

    code = run_role_events(
        ScriptedLog([[line(1)]]),
        LINEAGE,
        "coder",
        follow=False,
        interval=1.0,
        out=Closed(),
        err=StringIO(),
        sleep=Sleeper(),
    )
    assert code == 0


def test_output_is_the_stored_lines_verbatim() -> None:
    entry = line(1, "tool_call", tool_call_id="t1", tool="Bash", input="ls")
    assert run(ScriptedLog([[entry]]))[1] == [entry.line]


def test_parser_accepts_role_events_options() -> None:
    args = build_parser().parse_args(
        ["role-events", "--lineage", "L", "--role", "test-writer", "--follow", "--limit", "7"]
    )
    assert (args.command, args.lineage, args.role, args.follow, args.limit) == (
        "role-events",
        "L",
        "test-writer",
        True,
        7,
    )
    assert args.interval == 1.0


def test_parser_defaults_limit_and_rejects_unknown_roles() -> None:
    parser = build_parser()
    assert parser.parse_args(["role-events", "--lineage", "L", "--role", "coder"]).limit == 500
    with pytest.raises(SystemExit):
        parser.parse_args(["role-events", "--lineage", "L", "--role", "author"])
    with pytest.raises(SystemExit):
        parser.parse_args(["role-events", "--role", "coder"])
