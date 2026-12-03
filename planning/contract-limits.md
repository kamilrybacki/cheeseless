# Operator contract limits (ADR 0021): implementation plan

Working material for ADR 0021. Review findings (gpt-6.1-sol, 2026-12-03) are mapped to steps.

## Steps (TDD: failing test first in each)
1. **Domain value.** `domain/limits.py`: frozen `ContractLimits(description_chars=500,
   example_chars=2000, spec_chars=65536, examples_per_criterion=20)`, positive ints only,
   `is_default()`, canonical mapping. `task.py`/`contract.py` take limits as a parse
   parameter instead of module constants (dataclass `__post_init__` keeps only type/shape
   checks; length checks move into `parse_contract(..., limits=DEFAULT)`). Keep the old
   constant names as aliases of the defaults where external code imports them.
2. **Validation error.** `ContractValidationError(ValueError)` with fields `rule`,
   `criterion_id | None` (only if it passed id validation), `limit | None`, `actual | None`.
   Its `str()` never echoes rejected content (finding 3). Existing value-echoing messages in
   `contract.py`/`ids.py` used in this path must not leak through it.
3. **Config adapter.** `adapters/outbound/config/limits.py`, same shape as `toolchains.py`:
   `default_config_path` under `$XDG_CONFIG_HOME/cheeseless/limits.toml`, `read_trusted`,
   missing file -> defaults, unknown key / non-positive / non-int (bool too) -> config error.
   Wired in `bootstrap.py`; the app layer receives `ContractLimits`, never a path.
4. **Identity (findings 1, 2, 7).** Canonical contract bytes (`contract.py:162-167`) include a
   `limits` entry only when `not limits.is_default()`. Spec, proposal and freeze digests then
   bind non-default limits; default limits produce byte-identical canonical output (test with a
   golden digest from current main). Store codec (`store/codec.py:73`) reads `limits` from the
   stored contract data, absent -> defaults, malformed -> error (not silently default).
5. **Readers.** Working-tree readers (`read_contract` in freeze/authoring/dev_session/author_gate/
   promote/bootstrap_reference/cli main) take the operator limits. Stored/frozen readers
   (codec, `FrozenTask`, ci_judge, disclosure) use the bound limits only. A changed operator file
   before freeze -> new spec digest; covered by a test (ADR 0014 cancels the reference).
6. **Error reason (finding 4).** `errors.py::_check_reason` keeps "non-empty, stripped" for the
   criterion description and drops the length bound, on both producer and UDS decode side
   (`uds/mapping.py:145-152`). The description is trusted frozen public text.
7. **Transport (finding 6).** When a `criterion_failed` description would push a UDS response
   over the 1 MiB client cap, cut it at a UTF-8 character boundary to fit and append a fixed
   marker (`… [truncated, see spec]`). Test with a large description.
8. **Diagnostics on the wire (finding 5).** Add structured optional fields to `ErrorDetails` and
   `proto/cheeseless/v1/error.proto` (`contract_rule`, `criterion_id`, `limit`, `actual`):
   enums/ints/ids only, no free text, consistent with the proto's no-free-text rule. Regenerate
   bindings; map in UDS and MCP JSON.
9. **Author gates (findings 3, 9).** `gate_spec_done`, `gate_author_check`,
   `gate_author_crosscheck`, `gate_freeze_propose`: `ContractValidationError` ->
   `author_refused` with the diagnostic; other exceptions unchanged (`infra_error`,
   suppressed). `author_check` (`authoring.py:185-193`) keeps returning its problem list for CI
   (ADR 0018 definite failure) but builds the problem from the diagnostic.
10. **Security test** in `tests/security/`: canary inside an over-long description and an
    invalid criterion id never appears in any author_refused output.
11. **Docs.** `docs/errors.md` (author_refused details), a `limits.toml` example in the config
    docs next to `toolchains.md`, ADR index.
