---
status: superseded by ADR-0034 (proposed)
date: 2026-12-03
reviewers: [gpt-6.1-terra, claude-opus-5-5]
---
# 0023. Let a view-only agent run without permission dialogs, chosen per launcher

## Context
After ADR 0022 the view-only reference still deadlocked. Claude Code 2.1 asked for permission
on its first tool call, and nobody can answer in a view-only pane. `--permission-mode
bypassPermissions` alone shows a blocking warning unless the user settings carry
`skipDangerousModePermissionPrompt: true`. A smoke test on 2.1.334 confirmed both halves.

## Options
- **Config only**: the operator adds the flag and a settings seed by hand. It hits interactive
  sessions too, ties setup to one vendor's internals, and is easy to get half right.
- **Tool allow-lists**: brittle across vendors and versions; the agent stops on the first miss.
- **A per-launcher permission profile**, applied only to sessions started with a first prompt.

## Decision
New launcher key `permissions`; unknown values, or a value without `initial_prompt`, are refused
at load time. One value for now: `"claude-bypass"`.
- It applies only with a host-built first prompt (view-only reference, coder pane, headless
  reference). Author and reviewer sessions keep their own permission prompts.
- The host puts `--permission-mode bypassPermissions` before the prompt and stages
  `.claude/settings.json` with the key, merged into an operator seed of that name. A seed that
  is a parent or child of a staged file is refused at planning time, naming only the paths.
- The sandbox stays the boundary: egress allow-list only, all capabilities dropped, cleared
  environment, non-root user, projection-only mounts.

## Consequences
- ✅ The view-only reference and the coder run to completion with nobody at the pane.
- ✅ Vendor details stay in a named profile; another vendor adds its own value.
- ⚠️ Inside the sandbox the agent acts without confirmation, which is safe only because of the
  isolation above. Never set the key for a launcher used outside cheeseless.
- ⚠️ If Claude renames the settings key, the session stops visibly at the warning again.
