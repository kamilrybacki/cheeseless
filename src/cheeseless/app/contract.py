"""Facts about the public contract of a frozen acceptance tree (ADR 0025)."""

from __future__ import annotations

from pathlib import Path


def has_public_tests(acc_root: Path) -> bool:
    """Whether the exported acceptance tree carries any public contract test source.

    A contract of only ``criteria.yaml`` and ``spec.md`` has nothing to smoke-test, so
    the smoke step is vacuous and the gate goes straight to the hidden run. A contract
    that does hold ``.py`` files but collects nothing still fails smoke.
    """
    contract = acc_root / "contract"
    if not contract.is_dir():
        return False
    return any(path.is_file() for path in contract.rglob("*.py"))
