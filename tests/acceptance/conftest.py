"""The acceptance tests use the same project as the isolation tests, with guard and auditor."""

from tests.isolation.conftest import arena

__all__ = ["arena"]


def pytest_configure(config) -> None:  # type: ignore[no-untyped-def]
    config.addinivalue_line("markers", "promise(text): the sentence in the README that it proves")
    config.addinivalue_line("markers", "trick(name): the trick in docs/gaming.md that fails here")
