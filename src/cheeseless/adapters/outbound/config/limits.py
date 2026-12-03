"""``limits.toml``: operator-tuned contract size limits (ADR 0021).

Same trust rules as ``toolchains.toml`` (see ``trusted_file``). Every key is optional and
a missing file means the defaults. There is no upper ceiling: the operator owns the
trade-off between richer contracts and more agent context. Format::

    description_chars = 500
    example_chars = 2000
    spec_chars = 65536
    examples_per_criterion = 20
"""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import fields
from pathlib import Path
from typing import Any

from cheeseless.adapters.outbound.config.trusted_file import read_trusted
from cheeseless.domain.limits import DEFAULT, ContractLimits


class LimitsConfigError(ValueError):
    """``limits.toml`` was refused. Messages name the file and key, never its values."""


def default_config_path(env: Mapping[str, str] | None = None) -> Path:
    source = os.environ if env is None else env
    base = source.get("XDG_CONFIG_HOME")
    root = Path(base) if base and Path(base).is_absolute() else Path.home() / ".config"
    return root / "cheeseless" / "limits.toml"


def _parse(raw: bytes, path: Path) -> ContractLimits:
    try:
        doc: dict[str, Any] = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise LimitsConfigError(f"limits config is not valid TOML: {path}") from exc
    known = {f.name for f in fields(ContractLimits)}
    unknown = sorted(set(doc) - known)
    if unknown:
        raise LimitsConfigError(f"limits config: unknown key {unknown[0]!r} in {path}")
    for key, value in doc.items():
        if type(value) is not int or value < 1:
            raise LimitsConfigError(f"limits config: {key} must be a positive integer")
    return ContractLimits(**doc)


def load_limits(
    path: Path | None = None, forbidden: tuple[Path, ...] = ()
) -> ContractLimits:
    """The operator's limits, or the defaults when no file exists.

    Raises ``LimitsConfigError`` on a file that is untrusted, malformed or names an
    unknown key: a wrong limit must never be silently replaced by the default.
    """
    target = path if path is not None else default_config_path()
    if not target.exists() and not target.is_symlink():
        return DEFAULT
    resolved = target.resolve()
    for root in forbidden:
        if resolved.is_relative_to(root.resolve()):
            raise LimitsConfigError(f"limits config must live outside the repository: {root}")
    return _parse(read_trusted(target, "limits config", LimitsConfigError), target)
