# Phase view for T3 panels

`cheeseless dev-events` prints the state of one lineage as newline-delimited JSON. A viewer
(a T3 panel or a terminal) reads it and draws the current stage. The command is host-only and
read-only: it is not on MCP or UDS, and it writes nothing. Part B (per-role panes, ADR 0019)
is described in [Role panes](#role-panes); the design is in `planning/phase-view-design.md`.

## The contract

- One JSON object per line, schema `docs/schemas/dev-event-v1.json` (closed: unknown fields
  fail validation, and every enum is closed).
- Kinds: `snapshot` (first line), `change` (the view changed), `heartbeat` (no change for 15
  seconds), `end` (the stage is `done` or `aborted`; the stream closes), `error` (the store is
  corrupt; a fixed line with no detail, and the stream closes).
- Fields: `v`, `kind`, `observed_at`, `lineage`, and when there is a view: `stage`, `actor`,
  `awaiting`, `reference`, `holdout_failures`, `open_disputes`, `state_version`, `hint`.
- Nothing free-form is ever printed. There are no digests, session or attempt ids, paths,
  test names, dispute notes, transcripts or error text. Every value is an enum member or an
  integer.

## Recipe

```bash
# one snapshot
cheeseless dev-events --lineage <lineage> --once

# a live stream; exits by itself at end or error
cheeseless dev-events --lineage <lineage> --follow --interval 1.0
```

The viewer should:

1. Read stdout line by line and parse each line against the schema. Drop lines that fail.
2. Keep only the latest line with a view; render `stage`, `actor`, `awaiting`, `reference`
   and `open_disputes`.
3. Stop when it sees `end` or `error`, or when the process exits.

Exit codes: `0` normal (also a closed pipe), `1` after an `error` line (including state that
vanishes mid-`--follow`, a store or I/O error, or a value outside the schema bounds), `2` for bad
usage (a write flag such as `--as`, a bad lineage, `--once` with `--follow`, `--interval` outside
`0 < interval <= 60`, or running outside a git repository), `3` when `--once` names a lineage with
no state (nothing is printed), `130` when interrupted.

`--follow` on a lineage with no state yet waits silently until state appears, so a viewer can start
before the session does. If state was seen and then disappears, it prints the fixed `error` line
and exits `1`.

## Render spec example

A panel can be described with fields only, never with text from the store:

```json
{
  "title": "phase",
  "rows": [
    {"label": "stage", "value": "<stage from the latest line>"},
    {"label": "waiting on", "value": "<awaiting, shown as text from a fixed table>"},
    {"label": "open disputes", "value": "<open_disputes as an integer>"}
  ]
}
```

Map each enum value to a fixed label in the viewer. Do not interpolate anything else.

## Listing lineages

A panel that does not know the lineage yet can list them:

```sh
cheeseless dev-lineages [--state-dir DIR]
```

It is host-only and read-only. It writes nothing, and it is not exposed on MCP or UDS. It
prints exactly one line, which validates against
[`schemas/dev-lineages-v1.json`](schemas/dev-lineages-v1.json):

```json
{"schema":1,"lineages":[{"lineage":"demo","stage":"code","updated_at":"2026-11-20T09:15:02Z"}]}
```

The list is newest first, at most 100 entries. `stage` is the same enum `dev-events` reports,
and `updated_at` is when the lineage last changed on disk, in whole seconds, UTC. There are no
paths, digests or free text.

| Exit | Meaning |
| --- | --- |
| 0 | the listing was printed; an empty list is normal |
| 1 | the store could not be read; prints exactly `{"schema":1,"error":"store"}` |
| 2 | bad usage, or not inside a git repository |

## Gate report

```bash
cheeseless gate-report --lineage <lineage> [--state-dir DIR]
```

One line, [`schemas/gate-report-v1.json`](schemas/gate-report-v1.json), read-only:

```json
{"schema":"gate-report-v1","lineage":"demo","task":"<proposal id>","verdict":"FAIL","at":"2026-12-05T10:00:00Z","criteria":[{"id":"c-1","result":"pass"},{"id":"c-2","result":"fail"}]}
```

`verdict` is `PASS`, `FAIL` or `NONE` (no result yet; `task` and `at` are null). BLOCKED and any
other non-PASS result report as `FAIL`. Criterion ids and pass/fail come only from a stored
result whose HMAC verifies. A missing key, a tampered, unsigned or corrupt result, or one for
another task prints nothing on stdout: a fixed `{"error":"result_unverifiable",...}` line goes
to stderr and the exit code is 4, so an unverified result is never shown as a pass. No failure
text, detail or stderr of the gate is ever included. `at` is informational (outside the HMAC).
Exit codes: 0 report (NONE included), 1 unreadable store, 2 usage or no repository, 4
unverifiable result, 130 interrupted.

## Role events

```bash
cheeseless role-events --lineage <lineage> --role test-writer|coder \
    [--follow] [--interval SECONDS] [--limit N] [--state-dir DIR]
```

One [`schemas/role-event-v1.json`](schemas/role-event-v1.json) line per event of a role
agent's transcript, oldest first, so a T3 thread can render the role as chat instead of a
terminal (ADR 0031). Kinds: `message` (speaker `assistant` or `user`), `tool_call`,
`tool_result` and `status`.

```json
{"schema":"role-event-v1","seq":1,"ts":"2026-12-05T10:00:00Z","role":"coder","kind":"message","speaker":"assistant","text":"Reading the contract."}
{"schema":"role-event-v1","seq":2,"ts":"2026-12-05T10:00:01Z","role":"coder","kind":"tool_call","tool_call_id":"tc1","tool":"Bash","input":"{\"command\":\"ls\"}"}
{"schema":"role-event-v1","seq":3,"ts":"2026-12-05T10:00:02Z","role":"coder","kind":"tool_result","tool_call_id":"tc1","output":"README.md","is_error":false}
{"schema":"role-event-v1","seq":4,"ts":"2026-12-05T10:00:03Z","role":"coder","kind":"status","status":"idle","detail":""}
```

- **Bounded and redacted.** `input` is cut at 4000 characters, `output` at 8000, a cut sets
  `"truncated":true`, and a line is at most 12 KiB. Secrets are redacted before the cut.
- **Never raw.** A record the parser does not know becomes `status` `unknown_record` with its
  kind and size only; hidden reasoning is omitted.
- **Read-only, no socket.** The host tails the role agent's session file while the pane is
  hosted and keeps a bounded per-role log (2000 events or 4 MiB, oldest dropped, mode 0600)
  under the state directory. The command reads that log: it prints the newest `--limit`
  (default 500) events and, with `--follow`, polls every `--interval` seconds (default 1, at
  most 60) for new ones. It stops by itself after a final `exited` or `no_transcript` status.
  Nothing is written, and a viewer opened late replays the log.
- **Per launcher.** The parser is chosen by the launcher's `transcript` key:
  `"claude-jsonl"` (Claude Code session files) or `"codex-rollout"` (Codex rollout files). A
  launcher without the key has no role events.

Exit codes: 0 normal, 1 the log could not be read (one fixed stderr line, no path), 2 usage,
3 no log yet (without `--follow`), 130 interrupted.

## Rules for viewers

- **Do not trust `hint`.** It is a message key such as `run_dev_resume`, and the viewer shows
  it as a label. The viewer never runs it, never builds a command from it, and never feeds it
  to an agent.
- **`awaiting` is a prompt for a person, not a command.** Show it as "run this in your own
  terminal" with the operator's own command; the viewer does not run anything.
- **Never give a viewer thread a role pane's scrollback or the stream of another agent.** The
  viewer reads only the dev-events lines.
- **Read-only.** A viewer must not write to the state directory or call a write command.

## Role panes

Each role can show its live terminal in a T3 terminal pane. The host owns the pty and a
relay socket (ADR 0014); the pane is only a client of that socket. Nothing GUI-side enters a
sandbox.

| Role | Pane mode | Input |
| --- | --- | --- |
| test writer (`test-writer`) | interactive | the operator types into the agent |
| reference coder (`reference`) | view only | none |
| coder (`coder`) | view only | none |

A view-only relay reads no client frame into the pty, neither input nor resize, on any
connection including reconnects. The host alone sets the pty size. Any client frame closes
that connection only; the session keeps running, and closing a pane stops nothing.

### Running a real agent: launch options

The sandbox starts the agent with `PATH=/usr/local/bin:/usr/bin:/bin`, no `/home` and a
deny-all egress policy. A real agent such as `claude` therefore needs the same four options
as `cheeseless session`, accepted by `dev` and `dev-reference` and validated by the same code:

```sh
cheeseless dev --lineage demo --panes \
  [--egress-policy FILE]      # .toml or .json; without it the sandbox has no network
  [--ro PATH ...]             # extra read-only mount, repeatable (the agent's binaries)
  [--home-seed REL=SRC ...]   # copy a regular file SRC to $HOME/REL, repeatable
  [--env KEY=VALUE ...]       # extra environment variable, repeatable
  -- claude
```

- A bad seed spec, a reserved variable name (`PATH`, `HOME`, the egress variables, ...) or a
  missing, unreadable or wrongly named policy file exits 2 before anything starts. A refused
  `--ro` path or seed source exits 2 too.
- The options never change who holds a capability: `dev_lineage` is still set only for the
  author, and the author's token still comes only from `CLAUDE_CODE_OAUTH_TOKEN`.
- Option values appear in no output. `dev-events` is a closed schema and the `dev` report and
  `panes` event carry none of them; a test checks that.
- If the agent exits non-zero, `dev` prints `dev: the agent exited with status N` on stderr
  and exits 1. It prints the status only, never any pty output.

#### Per-launcher launch profiles (any vendor)

cheeseless is harness- and vendor-agnostic: Claude Code, Codex and any other CLI agent run
through the same mechanism. What a launcher needs is declared in its table in
`~/.config/cheeseless/launchers.toml`, next to `command` and `model`. Every key is optional:

| key | type | meaning |
| --- | --- | --- |
| `egress_policy` | absolute path | policy file, as `--egress-policy` |
| `ro` | list of absolute paths | read-only mounts, as `--ro` |
| `home_seed` | table `REL = "SRC"` | files copied into `$HOME`, as `--home-seed` |
| `env` | table `KEY = "VALUE"` | plain variables, as `--env` |
| `credential_env` | list of variable names | host variables passed to the agent as secrets |
| `initial_prompt` | `"argv"` | the host builds a first prompt for a view-only agent and passes it on the command line (ADR 0022) |
| `trust` | `"claude-json"` | the host marks the sandbox cwd trusted in the staged `.claude.json` copy (ADR 0022) |
| `permissions` | `"claude-bypass"` | a view-only agent started with a host prompt runs without permission dialogs (ADR 0023) |
| `transcript` | `"claude-jsonl"` or `"codex-rollout"` | how the host reads this agent's session file for `role-events` (ADR 0031) |

```toml
[launchers.claude-code]
command = ["claude", "--model", "claude-sonnet-5-5"]
model = "claude-sonnet-5-5"
egress_policy = "/home/me/.config/cheeseless/claude-egress.toml"  # allows api.anthropic.com
ro = ["/opt/claude"]
credential_env = ["CLAUDE_CODE_OAUTH_TOKEN"]

[launchers.codex]
command = ["codex", "exec"]
model = "gpt-5"
egress_policy = "/home/me/.config/cheeseless/codex-egress.toml"   # allows api.openai.com
ro = ["/opt/codex"]
credential_env = ["OPENAI_API_KEY"]
[launchers.codex.env]
CODEX_QUIET = "1"
```

with, for example, `claude-egress.toml`:

```toml
allowed_hosts = ["api.anthropic.com"]
model_hosts = ["api.anthropic.com"]
```

(`codex-egress.toml` lists `api.openai.com` the same way.)

- **Validation.** The profile goes through the same validators as the flags. An invalid
  profile exits 2 and names the launcher and the key, never a value.
- **Isolation.** A session uses only its own launcher's profile; a profile never leaks into
  another launcher's session.
- **Flags and profile.** `--ro` appends to the profile's list (duplicates dropped).
  `--home-seed` and `--env` replace a profile entry with the same key and add the rest.
  `--egress-policy` replaces the profile's policy. A bare `-- cmd` launch has no profile and
  uses only the flags.
- **Credentials.** `credential_env` names host environment variables. Each must be set and
  non-empty, or the command exits 2 naming the variable (never its value). The values reach
  the agent through an inherited in-memory file (memfd, written in full before launch; over
  32 KiB is a usage error, exit 2, naming no value) read by a small `sh` prelude inside the
  sandbox with tracing off and the source step's stderr discarded, so they are in no argv,
  `dev-event`, log or evidence file. Shell-control names (`SHELLOPTS`, `BASHOPTS`, `BASH_ENV`,
  `ENV`, `PS1`, `PS2`, `PS4`, `PROMPT_COMMAND`, `BASH_XTRACEFD`, `IFS`, ...) are reserved, so
  neither a profile nor `--env` can switch the prelude's tracing on. Credentials are checked
  only on paths that launch an agent, so the tests phase needs none. Declared names are not "reserved"
  (a vendor token is expected), but `PATH`, `HOME`, the egress variables and other reserved
  names are still refused, and a name cannot also appear under `env`.
- **Invalid profiles are per launcher.** A bad profile table is reported (exit 2, naming the
  launcher and key) only when that launcher is launched; the other launchers keep working.
  File-level errors (TOML syntax, `command`, `model`, permissions) still fail the whole file.
- **Signals and DLP.** `dev` installs the same SIGTERM/SIGHUP handling as `session` (the
  sandbox is cleaned up, exit 128+N) and treats a blocked egress as a failure (exit 1) even
  when the agent exits 0.
- **Legacy default.** A bare `dev ... -- cmd` (no `--launcher`) still requires
  `CLAUDE_CODE_OAUTH_TOKEN` to be set, as before. A named launcher requires only what it
  declares, so a Codex launcher needs no Claude token. The legacy token is checked, never
  forwarded, unless a launcher lists it in `credential_env`.
- **Reviewer role (ADR 0015).** The reviewer has no network, mounts, seeds or extra
  environment, so a profile cannot apply to `strength-review` or `crosscheck`; `host_session`
  refuses `credential_env` for that role. The tests phase launches no agent.

### Starting a pane

`cheeseless dev --panes` runs the phase's agent on a host pty and prints one `panes` event on
**stderr** (not in `dev-events`, whose closed schema has no paths):

```json
{"event":"panes","lineage":"demo","panes":[{"mode":"interactive","role":"test-writer","socket":"<state>/cheeseless/panes/demo/test-writer.sock"}],"schema":1}
```

The author phase announces the `test-writer` pane, the implement phase announces `coder`. A
TUI reference attempt serves the `reference` pane at its role path too, but does not print a
`panes` event; its own tmux pane already runs the viewer. The socket path is
`<state>/cheeseless/panes/<lineage>/<role>.sock`: it holds no digest, no session id and no
hidden-test information, and it never leaves the state directory. The pane client resolves it
itself:

```sh
cheeseless pane-relay --role coder --lineage demo           # view only, from the role
cheeseless pane-relay --role test-writer --lineage demo     # interactive
cheeseless pane-relay --socket /path/to/x.sock [--view]     # the older form still works
```

`--view` is allowed only with `--socket`; a role fixes its own mode. Use `--state-dir` if the
host was started with one.

A pane opened before the host has started can wait for its socket:

```sh
cheeseless pane-relay --role coder --lineage demo --wait 120
```

`--wait SECONDS` (more than 0, at most 600) polls until the socket path exists, then connects.
It waits only for the path to exist. A socket that exists but refuses the connection, in the
short window between the host binding it and listening, or because it is stale, is not retried
and exits 1.

| `pane-relay` exit | Meaning |
| --- | --- |
| 0 | the relay closed the connection (the host session ended) |
| 1 | cannot connect, or a relay or terminal error |
| 2 | bad usage |
| 3 | `--wait` ran out before the socket appeared: the host has not started yet |
| 130 | interrupted while waiting |

### Example T3 project scripts

One script per role. Each is a terminal command the T3 project runs; replace `demo` with the
lineage.

```sh
# test-writer: interactive
cheeseless pane-relay --role test-writer --lineage demo
# reference: view only
cheeseless pane-relay --role reference --lineage demo
# coder: view only
cheeseless pane-relay --role coder --lineage demo
```

On a T3 build with command terminals, declare each script as a terminal command, so it runs
from `argv` with no shell and no history on disk. `command` is then only the display label:

```json
{
  "id": "cheeseless-test-writer",
  "name": "Test writer",
  "command": "cheeseless pane-relay --role test-writer --lineage demo",
  "icon": "test",
  "runOnWorktreeCreate": false,
  "runAs": "terminal-command",
  "argv": ["cheeseless", "pane-relay", "--role", "test-writer", "--lineage", "demo"]
}
```

The `reference` and `coder` scripts have the same shape, with only their `--role` changed.
`argv` is required with `runAs`, and its first entry names the program.

### Test-writer pane: supported only as a command terminal

The test-writer pane shows the hidden tests as they are written. **Run it only as a
`runAs: "terminal-command"` script on a T3 build with command terminals.** Such a build
enforces these rules on the server:

- A command terminal never writes history to disk.
- A command terminal keeps the command it was launched with. It cannot be turned into a shell
  by a plain attach.
- "Add to chat" stays hidden for a terminal without history.

On stock T3, that pane's scrollback is saved to disk and can be added to a chat, which leaks
the hidden tests to an agent. There, use only the `reference` and `coder` panes and keep the
test-writer in your own terminal.

One gap remains. The server forgets which terminals were command terminals when it restarts.
After a restart, a plain attach can open a shell in that terminal's slot. The shell holds only
its own new output, never the earlier test-writer output, but close the test-writer pane
before restarting T3 anyway.

### Native cheeseless tab (fork build only)

A T3 fork build has a native **cheeseless** tab in the right panel. It replaces the three
project scripts above with one surface: a phase header fed by `dev-events` and three role
panes. The coder and reference panes are view-only; the test-writer pane is interactive and
isolated. Pane traffic is not persisted, not traced, not exposed through MCP and cannot be
added to chat. Panes are keyed by project, lineage, role and generation, and the server runs
`dev-lineages`, `dev-events --follow` and `pane-relay --wait` itself, with argv built from
enums only.

Status: the tab is implemented and covered by canary tests (a real server, a real browser and
a mutation runner). Its evidence and limits are in the fork's
`apps/server/src/cheeseless/security-canary.md`. Two limits are not closed: there is no real
preview capture against the mounted tab with a non-T3 positive control, and the thread-scoped
MCP tools are checked only for their refusal. A run of a real `cheeseless dev --panes` lineage
through the tab has not been done, so the scripts above stay the documented path until it has.

### View-only first prompt and cwd trust (ADR 0022)

A view-only agent (the `dev-reference` TUI and the coder pane) has nobody to answer a trust
dialog or type a first message. Two optional launcher keys fix that per vendor; a launcher
without them behaves as before, and any other value fails validation.

- `trust = "claude-json"` sets `projects[<sandbox cwd>].hasTrustDialogAccepted` and the
  onboarding keys in the staged `.claude.json`. The operator seed file is never edited.
- `initial_prompt = "argv"` appends a host-built prompt as the last argument. The reference
  prompt holds the spec, the criteria and an instruction to call `reference_done`; the coder
  prompt is the implementer handoff. A prompt over 2000 characters is staged as a file in the
  sandbox `$HOME` and the argument points at it. Hidden tests and transcripts never appear.
- `permissions = "claude-bypass"` (ADR 0023) applies only when the host delivers a first
  prompt. It adds `--permission-mode bypassPermissions` before the prompt and sets
  `skipDangerousModePermissionPrompt` in the staged `.claude/settings.json`, so the agent
  never stops at a permission dialog. Author and reviewer sessions are unchanged.

`cheeseless dev-reference-cancel --lineage L [--attempt ID]` moves a `running`
reference attempt to `cancelled` (exit 0). A `stopping`, terminal or missing attempt exits 1;
usage errors exit 2. A live `dev-reference` host sees the change within about half a second,
stops its sandbox and closes its own pane. The command never closes a pane; a dead host's
record needs nothing more, and a stale `stopping` record is reaped by the next start. A new `dev-reference` for the same spec digest is then
allowed.
