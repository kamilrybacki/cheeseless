"""The journal must survive crashes, damage and two processes at once."""

from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from cheeseless.journal import Journal, JournalError, exclusive


def _mail(text: str) -> dict[str, str]:
    return {"type": "mail", "text": text}


def _texts(journal: Journal) -> list[str]:
    return [event["text"] for event in journal.events()]


@contextmanager
def _child(code: str, *args: object, pass_fds: tuple[int, ...] = ()) -> Iterator[subprocess.Popen]:
    """A Python child that has printed its first line; it is gone when the block ends."""
    argv = [sys.executable, "-c", code, *map(str, args)]
    with subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, pass_fds=pass_fds
    ) as process:
        assert process.stdout is not None
        process.stdout.readline()
        try:
            yield process
        finally:
            process.kill()


# -- reading and writing -------------------------------------------------------------------


def test_events_come_back_in_order(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "task" / "journal.jsonl")
    assert list(journal.lines()) == []
    journal.append("open", [_mail("one"), _mail("two")])
    journal.append("tell", [_mail("three")])
    assert _texts(journal) == ["one", "two", "three"]
    assert [line["step"] for line in journal.lines()] == ["open", "tell"]


def test_any_text_comes_back_as_it_was(tmp_path: Path) -> None:
    """Also line separators, NUL and the surrogates that stand for a file name's odd bytes."""
    journal = Journal(tmp_path / "journal.jsonl")
    texts = [
        "zażółć 🧀",
        "a\nb\r\nc\u2028d\x85e",
        "nul \0 end",
        b"caf\xe9.txt".decode(errors="surrogateescape"),
    ]
    for text in texts:
        journal.append("tell", [_mail(text)])
    assert _texts(journal) == texts
    assert "zażółć" in journal.path.read_text(errors="replace")  # readable for people, too


def test_only_the_owner_can_read_it(tmp_path: Path) -> None:
    old = os.umask(0)
    try:
        journal = Journal(tmp_path / "journal.jsonl")
        journal.append("open", [])
        with exclusive(tmp_path / "lock"):
            pass
    finally:
        os.umask(old)
    for name in ("journal.jsonl", "lock"):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600


# -- crashes and damage --------------------------------------------------------------------


@pytest.mark.parametrize("cut", [1, 10, -1])
def test_a_half_written_line_never_happened(tmp_path: Path, cut: int) -> None:
    journal = Journal(tmp_path / "journal.jsonl")
    journal.append("open", [_mail("one")])
    whole = journal.path.read_bytes()
    journal.path.write_bytes(whole + whole[:cut])
    assert _texts(journal) == ["one"]
    journal.append("tell", [_mail("two")])
    assert _texts(journal) == ["one", "two"]


def test_a_journal_with_nothing_but_half_a_line_is_empty(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal.jsonl")
    journal.path.write_bytes(b'{"at": "2026')
    assert journal.events() == []
    journal.append("open", [_mail("one")])
    assert _texts(journal) == ["one"]


@pytest.mark.parametrize(
    "damage", [b'{"at": "20', b"", b"null", b"[1]", b'{"at": "x"}', b'{"events": 1}', b"\xff\xfe\0"]
)
def test_damage_in_the_middle_is_reported_with_its_place(tmp_path: Path, damage: bytes) -> None:
    journal = Journal(tmp_path / "journal.jsonl")
    for text in ("one", "two", "three"):
        journal.append("tell", [_mail(text)])
    lines = journal.path.read_bytes().split(b"\n")
    lines[1] = damage
    journal.path.write_bytes(b"\n".join(lines))
    with pytest.raises(JournalError, match=r"journal\.jsonl: line 2 is damaged .*Delete it and"):
        journal.events()
    # What the message says to do works.
    journal.path.write_bytes(lines[0] + b"\n")
    assert _texts(journal) == ["one"]


def test_an_event_that_is_not_json_leaves_the_journal_alone(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal.jsonl")
    journal.append("open", [_mail("one")])
    with pytest.raises(TypeError):
        journal.append("tell", [{"type": "mail", "text": Path("x")}])
    assert _texts(journal) == ["one"]


# -- more than one process -----------------------------------------------------------------

_APPENDER = """
import sys
from pathlib import Path
from cheeseless.journal import Journal
journal, name = Journal(Path(sys.argv[1])), sys.argv[2]
print("ready", flush=True)
sys.stdin.readline()
for number in range(60):
    journal.append("tell", [{"type": "mail", "text": f"{name}{number} " + "x" * 5000}])
"""


def test_two_processes_can_append_at_once(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    with _child(_APPENDER, path, "a") as one, _child(_APPENDER, path, "b") as two:
        for process in (one, two):
            assert process.stdin is not None
            process.stdin.write(b"go\n")
            process.stdin.close()
        assert (one.wait(60), two.wait(60)) == (0, 0)
    names = [text.split()[0] for text in _texts(Journal(path))]
    for name in "ab":
        assert [n for n in names if n[0] == name] == [f"{name}{number}" for number in range(60)]
    assert len(names) == 120


_HOLDER = """
import sys, time
from pathlib import Path
from cheeseless.journal import exclusive
with exclusive(Path(sys.argv[1])):
    print("held", flush=True)
    time.sleep(60)
"""


def test_the_lock_dies_with_its_holder(tmp_path: Path) -> None:
    lock = tmp_path / "task" / "lock"
    with _child(_HOLDER, lock) as holder:
        with pytest.raises(JournalError, match="another run"), exclusive(lock):
            pytest.fail("two runs at once")
        holder.send_signal(signal.SIGKILL)
        holder.wait()
        with exclusive(lock) as handle:
            assert lock.read_text() == ""
            print("the pid of a child", file=handle, flush=True)
    with exclusive(lock):
        assert lock.read_text() == ""


def test_the_lock_is_free_after_an_error_inside(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    with pytest.raises(ZeroDivisionError), exclusive(lock):
        raise ZeroDivisionError
    with exclusive(lock):
        pass


_HEIR = """
import sys
print("mine", flush=True)
sys.stdin.readline()
"""


def test_a_child_that_inherits_the_lock_keeps_it(tmp_path: Path) -> None:
    """The operator's command takes the lock and hands it to the worker without a gap."""
    lock = tmp_path / "lock"
    with exclusive(lock) as handle:
        heir = _child(_HEIR, pass_fds=(handle.fileno(),))
        process = heir.__enter__()
    try:
        with pytest.raises(JournalError), exclusive(lock):
            pytest.fail("the lock was lost when the first holder left")
        process.kill()
        process.wait()
        with exclusive(lock):
            pass
    finally:
        heir.__exit__(None, None, None)


def test_a_child_that_was_not_handed_the_lock_does_not_hold_it(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    with exclusive(lock):
        bystander = _child(_HEIR)
        bystander.__enter__()
    try:
        with exclusive(lock):
            pass
    finally:
        bystander.__exit__(None, None, None)


def test_a_line_is_plain_json(tmp_path: Path) -> None:
    """Other tools may read the journal: one object per line, with a time and the step."""
    journal = Journal(tmp_path / "journal.jsonl")
    written = journal.append("check", [{"type": "checked", "problems": []}])
    [line] = journal.path.read_text().splitlines()
    assert json.loads(line) == written
    assert written["step"] == "check" and written["at"].endswith("+00:00")
