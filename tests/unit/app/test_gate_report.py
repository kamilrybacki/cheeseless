"""The gate-report use case: only an HMAC-verified result is ever reported."""

import pytest

from cheeseless.app.gate_report import NONE_REPORT, ResultUnverifiable, read_gate_report
from cheeseless.domain.dev_session import DevPhase, DevState
from cheeseless.domain.gate_report import Verdict
from cheeseless.domain.result import CriterionResult, Result, sign
from cheeseless.domain.status import Status
from cheeseless.ports.store import StoreError

TASK = "a" * 64
KEY = bytes(range(32))


def _state(proposal: str | None = TASK) -> DevState:
    phase = DevPhase.IMPLEMENT if proposal else DevPhase.TESTS
    return DevState("demo", phase, "d" * 64, proposal)


def _result(task: str = TASK, status: Status = Status.PASS) -> Result:
    return Result(
        task, "b" * 40, "c" * 64, "default", "0.1", status, (CriterionResult("c-1", status),)
    )


class FakePort:
    def __init__(
        self,
        state: DevState | None = None,
        result: Result | None = None,
        key: bytes | None = KEY,
        epoch: float | None = 1_700_000_000.0,
        error: bool = False,
    ) -> None:
        self.state, self.result, self.key, self.epoch, self.error = state, result, key, epoch, error

    def dev_state(self, lineage_id: str) -> DevState | None:
        return self.state

    def latest_result(self, task_id: str) -> Result | None:
        if self.error:
            raise StoreError("corrupt")
        return self.result

    def read_hmac_key(self) -> bytes | None:
        return self.key

    def result_time(self, task_id: str) -> float | None:
        return self.epoch


def test_no_dev_state_or_proposal_or_result_is_none() -> None:
    assert read_gate_report(FakePort(), "demo") is NONE_REPORT
    assert read_gate_report(FakePort(state=_state(None)), "demo") is NONE_REPORT
    assert read_gate_report(FakePort(state=_state()), "demo") is NONE_REPORT


def test_verified_pass_reports_pass_with_timestamp() -> None:
    report = read_gate_report(FakePort(_state(), sign(_result(), KEY)), "demo")
    assert report.verdict is Verdict.PASS
    assert report.at == "2023-11-14T22:13:20Z"


@pytest.mark.parametrize("epoch", [None, float("inf"), 1e30])
def test_unusable_timestamp_is_omitted(epoch: float | None) -> None:
    report = read_gate_report(FakePort(_state(), sign(_result(), KEY), epoch=epoch), "demo")
    assert report.at is None


@pytest.mark.parametrize(
    "port",
    [
        FakePort(_state(), _result()),  # unsigned
        FakePort(_state(), sign(_result(), KEY), key=None),
        FakePort(_state(), sign(_result(), KEY), key=b"short"),
        FakePort(_state(), sign(_result(), bytes(32)), key=KEY),
        FakePort(_state(), sign(_result("e" * 64), KEY)),  # another task's result
        FakePort(_state(), error=True),
    ],
    ids=["unsigned", "no-key", "short-key", "wrong-key", "task-mismatch", "corrupt"],
)
def test_anything_unauthenticated_raises(port: FakePort) -> None:
    with pytest.raises(ResultUnverifiable) as caught:
        read_gate_report(port, "demo")
    assert caught.value.error.code.name == "RESULT_UNVERIFIABLE"
