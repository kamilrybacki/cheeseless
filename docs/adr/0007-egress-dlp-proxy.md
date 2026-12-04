---
status: accepted
date: 2026-11-13
reviewers: [gpt-6.1-terra, gpt-6.1-sol]
---
# 0007. Route all gated egress through a host-side DLP proxy

## Context
Tests are plaintext on GitHub (ledger Q42): any network path to the repo, its mirrors or
a model's server-side web tools hands the agent hidden cases; an allowlist cannot stop it (Q48).

## Options
- **Allowlist only** (sandbox network filter): cheap, blind to content and server tools.
- **Host-side MITM proxy with DLP**: inspects every request and response.
- **No network**: impossible, the agent needs its model API and package registries.

## Decision
Host-side MITM proxy (mitmproxy addon): only content inspection closes these paths (Q49, R1–R3).
- Empty netns, no DNS, no UDP; one host UDS is bind-mounted and an in-sandbox forwarder exposes
  it on `127.0.0.1` as `HTTPS_PROXY` (R3). Per-session CA, key never in the sandbox; Codex trusts
  it via `CODEX_CA_CERTIFICATE`, Claude Code via `NODE_EXTRA_CA_CERTS` (R1).
- Rules: domain allowlist (model APIs, named registries); model-API requests carrying server-side
  tools rejected (`EGRESS_SERVER_TOOL_DENIED`); registries GET only, the project's own package
  names and repo identity blocked.
- Every response and SSE stream is scanned for sentinels and their encoded forms; every k-gram
  (k = 24) is matched against digests of all hidden k-grams minus public ones, with no winnowing on
  the protected side (Q48, I7). SSE is reassembled before scanning: each complete event is decoded
  (`text_delta`, `thinking_delta`, `input_json_delta`), held until its block is scanned, and a rolling
  decoded tail spans events, so a fingerprint split across JSON-escaped deltas is seen (the raw-byte
  scan could not see it). A literal hit withholds the completing event and kills once. The SSE gate
  fails closed: a second `content_block_start` at an open index, tool input whose JSON does not
  decode at `content_block_stop` or EOF, an event over `SSE_EVENT_LIMIT` (checked on the complete
  event before it is processed), held bytes over `SSE_HOLD_LIMIT` (checked as each event is held,
  before any release), and the tool-input and block caps are all fatal. Nothing is released unscanned.
- Echo: a response k-gram that was already seen in the agent's own earlier output (a clean, fully
  decoded SSE response) is admitted on the request side, not blocked, and is reported as a warning
  with `direction=echo` (logged and audited). The full fingerprint set stays in force; an echo is
  never silenced. Scope is tight: only the exact 64-bit k-gram hash counts; literal (sentinel or
  canary) hits are never echoes and always kill; a raw non-SSE response never teaches the set; no
  window spanning two leaves or two events is scanned. The set is persisted as hex hashes only (16
  hex digits per line, no bytes, no fingerprint text) in `<store>/echo/<dev lineage>/echo-hashes.txt`,
  mode 0600, and loaded at proxy start. Every store path is opened with `O_NOFOLLOW` and checked with
  `lstat`/`fstat`: the directory, the data file and the `.lock` file must be owned by this user and
  must not be group- or other-writable. A load that fails these checks yields no exemptions (fail
  closed); a save raises `EchoStoreUnsafe` and never writes through a symlink. Writes take an exclusive `flock` on a sibling `.lock` file,
  merge the on-disk set with the writer's set (union, so a learned hash from one proxy is never
  lost to another), and replace the file atomically from a unique `mkstemp` temp file (fsync
  before `os.replace`). Memory only outside a dev session. The store root is a protected root,
  never mounted into a sandbox.
- The request side also scans decoded JSON leaves (`messages` strings and blocks, then the other
  top-level keys), so JSON-escaped content in a prompt is caught as well as raw bytes. Archives (by magic bytes) are buffered and forwarded only after a
  clean recursive inspection; over-cap, encrypted or uninspectable content is blocked (D9, D16).
- Streaming forces `Accept-Encoding: identity` and blocks encoded streams; a chunk is forwarded
  once scanned, holding back max(longest pattern, k − 1) (D16, I7).
- A hit stops forwarding and the supervisor tears the sandbox down: `BLOCKED`, holdout rotates,
  alert has host, rule, id, direction and a structural location (`message=N role=R block=B`, or
  `block=B` for a response, or `other`), never content (Q49, R2). A response `kgram` hit only warns
  (the model cannot leak bytes it never got); work is preserved on teardown (egress-audit.md).

## Consequences
- ✅ Known copies of hidden content are blocked on every allowed host and model-side tool.
- ⚠️ Bytes scanned clean before a hit may reach the client; hold-back adds latency; a 64-bit
  k-gram hash collision can block clean text or drop a hidden k-gram as public (P8-12).
- ⚠️ Below-k excerpts, paraphrases, markers split across files or in other reversible encodings
  pass; HTTP upgrades and QUIC are blocked, not inspected (ADR 0001, P8-12, P8-13).
