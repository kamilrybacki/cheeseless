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
Host-side MITM proxy (mitmproxy addon): only content inspection closes these paths (Q49, R1-R3).
- Empty netns, no DNS, no UDP; the agent reaches the proxy through a bind-mounted host socket.
  Per-session CA, key never in the sandbox (R1, R3).
- Rules: domain allowlist; model-API requests with server-side tools rejected; registries GET only.
- Every response and SSE stream is scanned for sentinels and 24-byte k-grams (Q48, I7).
- SSE is reassembled before scanning: each complete event is decoded and held until its block
  is scanned. The gate fails closed on protocol anomalies and never releases unscanned bytes.
- Echo exemption: a response k-gram learned from the agent's own clean output is admitted on the
  request side and logged as `direction=echo`. The set is learned from each block's rolling
  decoded tail; only exact 64-bit hashes count. Literal hits never echo and always kill.
- Convergence tolerance: a request `tool_result` block (the agent's own files read back) with
  fewer than 64 distinct non-echo hidden k-grams is admitted and logged as a `direction=request`
  warning; at 64 or more, or on any literal, it blocks. Every other request block stays strict.
  Code written to a spec shares short windows with the hidden tests; reading a hidden file
  back crosses the threshold. Only `user` messages get the tolerance, and only when the body
  has no duplicate object keys; object keys are always scanned strictly. The raw-byte pass
  does not re-block on tolerated hashes.
- A hit stops forwarding and tears the sandbox down (`BLOCKED`, holdout rotates). The alert
  carries host, rule, id, direction and a structural location (`message=N role=R block=B`,
  `block=B` for a response, or `other`), never content.
- A response `kgram` hit only warns: the model cannot leak bytes it never received.
- Fail-closed triggers, store mechanics, file format and request-side scanning:
  [egress-audit.md](../egress-audit.md#egress-dlp-rules-adr-0007).

## Consequences
- ✅ Known copies of hidden content are blocked on every allowed host and model-side tool.
- ⚠️ Bytes scanned clean before a hit may reach the client; hold-back adds latency; a 64-bit
  k-gram hash collision can block clean text or drop a hidden k-gram as public (P8-12).
- ⚠️ Below-k excerpts, paraphrases, markers split across files or in other reversible encodings
  pass; HTTP upgrades and QUIC are blocked, not inspected (ADR 0001, P8-12, P8-13).
