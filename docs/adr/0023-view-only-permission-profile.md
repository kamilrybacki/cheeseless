---
status: accepted
date: 2026-12-03
reviewers: [gpt-6.1-terra, claude-opus-5-5]
---
# 0023. Let a view-only agent run without permission dialogs, chosen per launcher

## Context
ADR 0022 removed the trust dialog and the missing first message. The view-only reference still
deadlocked: Claude Code 2.1 asked for permission on its first tool call (reading the staged
prompt in `$HOME`, outside its cwd), and nobody can answer in a view-only pane. Passing
`--permission-mode bypassPermissions` alone is not enough. Claude then shows a blocking
"Bypass Permissions mode" warning unless the user settings carry
`skipDangerousModePermissionPrompt: true`. A smoke test on 2.1.334 confirmed both halves: with
both, the agent ran unattended; without the settings key, it stopped at the warning.

## Options
- **Config only**: the operator adds the flag and a settings seed by hand. It also hits
  interactive sessions, ties the setup to one vendor's internals, and is easy to get half right.
- **Allow-lists of tools**: brittle across vendors and versions, and the agent still stops on
  the first tool that is missing from the list.
- **A per-launcher permission profile** that the host applies only to sessions it starts with
  a first prompt.

## Decision
New launcher key `permissions`, unknown values refused at load time. One value for now:
`permissions = "claude-bypass"`.
- It takes effect only together with `initial_prompt` and a host-built first prompt, i.e. in
  the view-only reference and the coder pane. Author and reviewer sessions keep the agent's
  own permission prompts, so one launcher entry serves every role.
- The host puts `--permission-mode bypassPermissions` before the prompt (the prompt stays the
  last argument). In the staged `$HOME` it writes `.claude/settings.json` with
  `skipDangerousModePermissionPrompt: true`, merged into an operator seed of the same name
  when one exists. The operator's file is only read, never written.
- The sandbox is still the boundary: no network except the egress allow-list, all
  capabilities dropped, a cleared environment, a non-root user and projection-only mounts.

## Consequences
- ✅ The view-only reference and the coder run to completion with nobody at the pane.
- ✅ Vendor details stay in a named profile; another vendor adds its own value.
- ⚠️ Inside the sandbox, the agent acts without confirmation. This is safe only because of the
  bwrap isolation above; never set the key for a launcher used outside cheeseless.
- ⚠️ If a future Claude version renames the settings key, the session stops at the warning
  again. It stops visibly; it is not silently unsafe.
- ⚠️ The profile applies to every session of that launcher that gets a host-built first
  prompt, including a headless reference run. That is intended: nobody answers dialogs there
  either.
- `permissions` without `initial_prompt` is refused when launchers load, because it would
  otherwise do nothing and leave the agent stuck at the permission dialog.
- An operator home seed at `.claude` or below `.claude/settings.json` cannot coexist with the
  staged settings file. Planning refuses it and names the paths, before anything is written.
  The same check guards the trust profile's `.claude.json`.
