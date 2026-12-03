# Contract limits: how much public text a contract may carry

A contract's descriptions, examples and spec are public text that reaches the agent. Their
size is bounded (ADR 0021). The defaults suit most projects; the **operator** can raise or
lower them. A limit is never read from `criteria.yaml`: a contract that carries a `limits`
key is refused.

## Config

`$XDG_CONFIG_HOME/cheeseless/limits.toml` (default `~/.config/cheeseless/limits.toml`).
Same trust rules as `toolchains.toml`: a regular file you own, not group or other writable, in
a directory that is likewise yours, outside the repository. A missing file means the defaults.

```toml
# Every key is optional; the values below are the defaults.
description_chars = 500           # one criterion description
example_chars = 2000              # one example input or expected output
spec_chars = 65536                # the spec text
examples_per_criterion = 20       # examples attached to one criterion
```

There is no upper ceiling. A larger limit means more agent context per contract; that
trade-off is yours.

## What changes with a non-default limit

- The limits are bound into the contract identity, so `spec_digest`, `freeze_digest` and the
  proposal id name the limits the contract was checked under. A default set adds nothing, so
  existing digests do not change.
- The working tree is read with your current limits. A stored or frozen contract is read with
  the limits it was bound with, so changing the file later never reinterprets old work.
- Approving re-reads the spec with your current limits. If you changed them since the proposal,
  the digest differs and approval is refused: propose again.

## Diagnostics

A refused contract reports `author_refused` with `contract_rule`, `criterion_id` (only when it
is a valid id), `limit` and `actual` in the error details. It never quotes contract text. The
rules are listed in [errors.md](errors.md).
