---
status: superseded by ADR-0034 (proposed)
date: 2026-12-03
reviewers: [gpt-6.1-terra, claude-opus-5-5]
---
# 0022. Start view-only agents with a host-built prompt and let the operator cancel a reference attempt

## Context
Claude Code 2.1 in a view-only pane waits for a trust dialog on an untrusted cwd and for a first
message. Nobody can answer, so the dev reference and the coder deadlock, and the stuck
`running` reference attempt blocks a retry for the same spec digest.

## Options
- **Pty keystrokes**: type into the pane; fragile, and it breaks the view-only guarantee.
- **Hard-coded Claude behaviour**: works once, but ties the host to one vendor.
- **Per-launcher keys**: the operator names the mechanism; the host does the work.

## Decision
Per-launcher keys in `launchers.toml`, unknown values refused at load time.
- **`trust = "claude-json"`.** The staged home copy of `.claude.json` gets
  `hasTrustDialogAccepted` for the sandbox cwd plus onboarding keys. The operator seed is
  only read, never written.
- **`initial_prompt = "argv"`.** The host builds the prompt (reference: spec, criteria, then
  call `reference_done` in a TUI or exit when headless; coder: implementer handoff) and appends it as the last argument. Over 2000
  characters it is staged in `$HOME` and the argument points at it. No hidden tests or transcript.
- **`dev-reference-cancel --lineage L [--attempt ID]`.** Compare-and-set `running` to
  `cancelled` (ADR 0014); `stopping`, terminal or missing records are refused, so a cancel
  cannot beat a host's snapshot. No pid is stored: a live host polls its record every 0.5 s,
  stops its sandbox (TERM then KILL) and closes its own pane. The CLI never closes a pane, as
  an id may be reused after a tmux restart. A dead host leaves no sandbox (`--die-with-parent`);
  its stale record is reaped at the next host start.
- **`reference_ready`** prefers a `done` attempt, so a cancelled one cannot shadow a later one.

## Consequences
- ✅ Launchers without the keys behave exactly as before; other vendors add their own profile.
- ✅ Cancel is safe next to a running `dev` host: it touches only the reference record.
- ⚠️ A live host stops its sandbox up to half a second after the cancel, not instantly.
- ⚠️ Only `claude-json` and `argv` exist today; a new vendor needs a new value.
