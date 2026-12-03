import pytest

from cheeseless.app import author_gate
from cheeseless.app.authoring import AuthorCheckResult, AuthorError
from cheeseless.domain.authoring import AuthoringState, TaskPhase
from cheeseless.domain.errors import ErrorCode, GateError
from cheeseless.domain.limits import DEFAULT, ContractLimits, ContractRule, ContractValidationError


class _Repo:
    def snapshot(self, worktree):
        return "a" * 40


def _boom(kind):
    def raiser(*args, **kwargs):
        raise AuthorError(kind, "x")

    return raiser


def test_check_returns_the_result(monkeypatch):
    result = AuthorCheckResult(True, (), 3)
    monkeypatch.setattr(author_gate, "author_check", lambda *a, **k: result)
    assert author_gate.gate_author_check(_Repo(), object(), object(), "wt") == result


@pytest.mark.parametrize("kind", ["frozen", "not_proposed", "no_reference"])
def test_refusals_map_to_author_refused(monkeypatch, kind):
    monkeypatch.setattr(author_gate, "freeze_propose", _boom(kind))
    out = author_gate.gate_freeze_propose(_Repo(), object(), "wt")
    assert isinstance(out, GateError) and out.code is ErrorCode.AUTHOR_REFUSED


def test_missing_reference_while_blocked_reports_reference_blocked(monkeypatch):
    class Store:
        def authoring_state(self, lineage, spec):
            return AuthoringState(lineage, "b" * 64, TaskPhase.REFERENCE_BLOCKED, 1, 0)

    monkeypatch.setattr(author_gate, "author_crosscheck", _boom("no_reference"))
    monkeypatch.setattr(
        author_gate, "read_contract", lambda *a, **k: type("C", (), {"lineage_id": "l"})()
    )
    monkeypatch.setattr(author_gate, "spec_of", lambda c: "b" * 64)
    out = author_gate.gate_author_crosscheck(_Repo(), object(), Store(), "wt")
    assert isinstance(out, GateError) and out.code is ErrorCode.REFERENCE_BLOCKED


def test_unexpected_failures_are_infra_errors(monkeypatch):
    def raiser(*a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(author_gate, "author_check", raiser)
    out = author_gate.gate_author_check(_Repo(), object(), object(), "wt")
    assert isinstance(out, GateError) and out.code is ErrorCode.INFRA_ERROR
    assert "secret" not in repr(out)


def test_infra_errors_log_the_cause_without_the_message(monkeypatch, caplog):
    def raiser(*a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(author_gate, "author_crosscheck", raiser)
    with caplog.at_level("ERROR", logger=author_gate.__name__):
        out = author_gate.gate_author_crosscheck(_Repo(), object(), object(), "wt")
    assert out.code is ErrorCode.INFRA_ERROR
    assert "author_crosscheck" in caplog.text and "RuntimeError" in caplog.text
    assert "test_author_gate.py" in caplog.text
    assert "secret" not in caplog.text


def test_spec_done_returns_the_saved_state(monkeypatch):
    saved = object()
    seen = {}

    def fake(repo, store, source, lineage, *, limits):
        seen.update(source=source, lineage=lineage, limits=limits)
        return saved

    monkeypatch.setattr(author_gate, "record_spec_done", fake)
    assert author_gate.gate_spec_done(_Repo(), object(), "wt", "demo") is saved
    assert seen == {"source": "a" * 40, "lineage": "demo", "limits": DEFAULT}


def test_spec_done_refusals_map_to_author_refused(monkeypatch):
    from cheeseless.domain.dev_session import DevSessionError

    def raiser(*a, **k):
        raise DevSessionError("not allowed in the tests phase")

    monkeypatch.setattr(author_gate, "record_spec_done", raiser)
    out = author_gate.gate_spec_done(_Repo(), object(), "wt", "demo")
    assert isinstance(out, GateError) and out.code is ErrorCode.AUTHOR_REFUSED
    assert "tests phase" not in repr(out)


def test_spec_done_unexpected_failures_are_infra_errors(monkeypatch):
    def raiser(*a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(author_gate, "record_spec_done", raiser)
    out = author_gate.gate_spec_done(_Repo(), object(), "wt", "demo")
    assert isinstance(out, GateError) and out.code is ErrorCode.INFRA_ERROR
    assert "secret" not in repr(out)


def _violation():
    return ContractValidationError(
        ContractRule.DESCRIPTION_CHARS, criterion_id="c1", limit=10, actual=99
    )


def _call(gate):
    repo, other, worktree = _Repo(), object(), "wt"
    return {
        "check": lambda: author_gate.gate_author_check(repo, other, other, worktree),
        "crosscheck": lambda: author_gate.gate_author_crosscheck(repo, other, other, worktree),
        "propose": lambda: author_gate.gate_freeze_propose(repo, other, worktree),
        "spec_done": lambda: author_gate.gate_spec_done(repo, other, worktree, "demo"),
    }[gate]()


_TARGETS = {
    "check": "author_check",
    "crosscheck": "author_crosscheck",
    "propose": "freeze_propose",
    "spec_done": "record_spec_done",
}


@pytest.mark.parametrize("gate", sorted(_TARGETS))
def test_contract_violation_maps_to_author_refused_with_diagnostic(monkeypatch, gate):
    def raiser(*a, **k):
        raise _violation()

    monkeypatch.setattr(author_gate, _TARGETS[gate], raiser)
    out = _call(gate)
    assert isinstance(out, GateError) and out.code is ErrorCode.AUTHOR_REFUSED
    assert out.details.contract_rule == "description_chars"
    assert (out.details.criterion_id, out.details.limit, out.details.actual) == ("c1", 10, 99)


@pytest.mark.parametrize("gate", sorted(_TARGETS))
def test_other_exceptions_stay_infra_error(monkeypatch, gate):
    def raiser(*a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(author_gate, _TARGETS[gate], raiser)
    out = _call(gate)
    assert out.code is ErrorCode.INFRA_ERROR and out.details.contract_rule == ""


@pytest.mark.parametrize("gate", sorted(_TARGETS))
def test_operator_limits_reach_the_use_case(monkeypatch, gate):
    seen = {}

    def spy(*a, **k):
        seen.update(k)
        return "ok"

    monkeypatch.setattr(author_gate, _TARGETS[gate], spy)
    limits = ContractLimits(description_chars=7)
    repo, other = _Repo(), object()
    calls = {
        "check": lambda: author_gate.gate_author_check(repo, other, other, "wt", limits=limits),
        "crosscheck": lambda: author_gate.gate_author_crosscheck(
            repo, other, other, "wt", limits=limits
        ),
        "propose": lambda: author_gate.gate_freeze_propose(repo, other, "wt", limits=limits),
        "spec_done": lambda: author_gate.gate_spec_done(repo, other, "wt", "demo", limits=limits),
    }
    assert calls[gate]() == "ok"
    assert seen["limits"] is limits


class _RealRepo:
    """The real repository behind the gate, with a snapshot that names the head commit."""

    def __init__(self, inner, *, show_error=None):
        self._inner = inner
        self._show_error = show_error

    def snapshot(self, worktree):
        return self._inner.head_commit()

    def show(self, *args):
        if self._show_error is not None:
            raise self._show_error
        return self._inner.show(*args)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _real_check(inner, **kwargs):
    from tests.unit.app.test_authoring import FakeAuthorSandbox, _line

    return author_gate.gate_author_check(
        _RealRepo(inner, show_error=kwargs.pop("show_error", None)),
        FakeAuthorSandbox(_line()),
        object(),
        "wt",
        **kwargs,
    )


def test_real_author_check_oversized_description_is_author_refused(toy_repo):
    from cheeseless.adapters.outbound.git.repository import GitRepository

    inner = GitRepository.discover(toy_repo)
    out = _real_check(inner, limits=ContractLimits(description_chars=3))
    assert isinstance(out, GateError) and out.code is ErrorCode.AUTHOR_REFUSED
    assert out.details.contract_rule == "description_chars"
    assert out.details.limit == 3 and out.details.actual > 3
    assert out.details.criterion_id


def test_real_author_check_unrelated_value_error_is_infra_error(toy_repo):
    from cheeseless.adapters.outbound.git.repository import GitRepository

    inner = GitRepository.discover(toy_repo)
    out = _real_check(inner, show_error=ValueError("secret detail"))
    assert out.code is ErrorCode.INFRA_ERROR
    assert "secret" not in repr(out) and out.details.contract_rule == ""


def test_real_author_check_unrelated_os_error_is_infra_error(toy_repo):
    from cheeseless.adapters.outbound.git.repository import GitRepository

    inner = GitRepository.discover(toy_repo)
    out = _real_check(inner, show_error=OSError("secret detail"))
    assert out.code is ErrorCode.INFRA_ERROR and "secret" not in repr(out)


def test_contained_check_reports_only_the_content_free_diagnostic(toy_repo):
    from cheeseless.adapters.outbound.git.repository import GitRepository
    from tests.unit.app.test_authoring import FakeAuthorSandbox, _line

    inner = GitRepository.discover(toy_repo)
    result = author_gate.author_check(
        inner,
        FakeAuthorSandbox(_line()),
        inner.head_commit(),
        contain_failures=True,
        limits=ContractLimits(description_chars=3),
    )
    assert not result.ok and len(result.problems) == 1
    assert "description_chars" in result.problems[0] and "limit 3" in result.problems[0]
