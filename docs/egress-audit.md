# Egress allow audit

Every request that the egress proxy admits is recorded once per stage in the trusted
store's operator-only event log. Denials remain covered by the existing `BLOCKED` result,
rotation and alert path.

## Schema (`cheeseless.egress.allow.v1`)

One JSON object per event, stored as `kind = "egress_allow"` and the task id as the
event subject:

| Field | Meaning | Bound |
|-------|---------|-------|
| `schema` | Constant `cheeseless.egress.allow.v1` | fixed |
| `request_id` | Stable per-flow id, shared by both stages | 16–64 lowercase hex |
| `stage` | `request_admitted` or `response_clean` | fixed set |
| `host` | Normalised allowlisted host | ≤253, host grammar |
| `method` | Canonical HTTP method (`GET`, `HEAD`, `POST`, `PUT`, `DELETE`, `CONNECT`, `OPTIONS`, `TRACE`, `PATCH`) or `OTHER` | fixed set |
| `decision` | Always `allow` | fixed |
| `rule` | `allowlisted-host`, `model-request` or `registry-get` | fixed set |

There is no field for a URL path, query, fragment, userinfo, header, body, token,
fingerprint or exception text. The event is built from validated values; arbitrary
strings cannot enter it. Request wire text is never copied: a method outside the
canonical set is recorded as `OTHER`, and the rule is one of the policy's closed
allow-rule constants. The domain type re-validates both sets, so a future call site
cannot widen them by passing a different string.

`request_admitted` is written only after the host/method/URL/header/body policy checks
and the request DLP inspection (including archive inspection) have all allowed the
request. `response_clean` is written only when the response stream completed without a
policy denial, DLP hit or scanner failure. A request that is admitted but whose response
is later blocked has exactly one `request_admitted` event.

## Failure policy

The sink is the trusted store, through a `StoreAuditSink` with a lock shared by the proxy
thread. A write failure fails closed:

- Request stage: the proxy returns a catalogue `infra_error`, sends no request upstream,
  and signals the session teardown path with rule `audit` / id `audit-unavailable`.
- Response stage: the response bytes may already have left the proxy (the same accepted
  streaming residual as a mid-stream DLP hit), but the session is torn down immediately
  and no `response_clean` event is claimed.

No exception text, host from an unvalidated source or request content reaches the event,
the client response or the operator alert. `tests/security/test_egress_audit_canary.py`
drives real TLS traffic through the real proxy and checks the positive control, the
blocked path, the denied path and both audit-failure paths for canaries.

## DLP hit direction, response k-gram warnings and preserved work

Every DLP hit carries a direction, `request` (agent to provider) or `response` (provider to
agent), in the hit callback, `EgressBlock`, the persisted `BLOCKED` cause, the event line
(`dlp_blocked direction=... host=... rule=... id=... location=...`) and the alert. Only host,
rule, fingerprint id, direction and a structural location are recorded, never payload bytes.
The location is the request message index, role and block type (`message=N role=R block=B`),
or `block=B` for a response, or `other`. Values are validated against that shape; anything else
is refused and never logged.

Echo (ADR 0007): a response k-gram already present in the agent's own clean, fully decoded SSE
output is admitted when the agent resubmits its own words, and is audited as a warning with
`direction=echo` (not a kill, not silenced). Only the exact 64-bit hash counts, literal hits are
never echoes and always kill, and raw non-SSE responses do not teach. The set is learned from
each block's rolling decoded tail, which spans delta events within that block and also covers
the block-start body and raw `partial_json` fragments.

Convergence tolerance (ADR 0007, ADR 0026): in a request, each relay block counts the distinct
hidden k-grams in all its string leaves, echoes excluded. A relay block is a `tool_result` in a
`user` message, or a `text` block (or plain string content) of a `system` message. Below `TOOL_RESULT_KGRAM_THRESHOLD`
(64) the block is admitted and audited as one warning, `direction=request`, with the block's
location, the hit count (`kgrams=N`) and the lowest matching hash as the id, never content.
Only these two relays get this tolerance, and only when the JSON body has no duplicate keys,
so every byte the raw pass would exempt was seen by the decoded scan (object keys are
scanned strictly). At the threshold, or on any
literal sentinel, the request is blocked as before. The tolerated hashes are exempt from the
raw-byte pass of the same request only. The threshold is per block, so a leak split across
many small tool results is not caught by it; the k-gram warnings remain in the audit trail.
The echo set is stored as hex hashes only in `<store>/echo/<dev lineage>/echo-hashes.txt` (0600),
with no bytes. Concurrent proxies sharing the file serialise writes with `flock` on a `.lock`
sibling and union their sets on write, so a learned hash is never dropped. The directory, data file
and lock file are opened without following symlinks and must be owned by this user and not
group- or other-writable: an unsafe store loads as empty (no exemptions), and a save into it fails
with `EchoStoreUnsafe` instead of writing through a link.

A `kgram` hit in a response is a warning, not a kill (amends Q49). A model cannot leak hidden
bytes it never received, and the request scan already guards the path towards the model.
Killing on it caused a deterministic loop: the same fingerprint on every restart, a holdout
rotation each time and the implementer's work lost. The proxy records
`dlp_warning direction=response host=... rule=kgram id=... location=block=B` once per flow and fingerprint and
forwards the bytes unchanged; the tail hold-back never stalls the stream. Still fatal: any
request-side hit, a response `literal` (sentinel or canary) hit, archive hits (inspection
stops at the first hit, so a literal could hide behind a k-gram), protocol and proxy errors.

On a fatal teardown of an implementer session the host first copies the agent-visible
working tree (no `.venv`, caches or `.git`; symlinks are not followed) to
`<state>/dev/preserved/<lineage>/<UTC timestamp>/` with mode 0700, logs `dlp_preserved
path=... files=N` and prints the path. `dev --resume` does not restore it automatically:
the copy may contain the text that tripped the scanner, and restoring it could recreate the
request-side kill loop, so the operator reviews it first.

## Egress DLP rules (ADR 0007)

Request side: the proxy scans raw bytes and the decoded JSON leaves (`messages` strings and
blocks, then the other top-level keys), so JSON-escaped prompt content is caught too. Archives
(by magic bytes) are buffered and forwarded only after a clean recursive inspection; over-cap,
encrypted or uninspectable content is blocked (D9, D16).

Streaming forces `Accept-Encoding: identity` and blocks encoded streams. A chunk is forwarded
once scanned, holding back max(longest pattern, k - 1) bytes (D16, I7).

SSE gate: each complete event is decoded (`text_delta`, `thinking_delta`, `input_json_delta`).
A rolling decoded tail spans events within a block, so a fingerprint split across JSON-escaped
deltas is seen. Tool input is held until its block stops and is then scanned as decoded leaves.
Fail-closed triggers, each a fatal protocol kill that releases nothing further:

| Fingerprint id | Trigger |
|----------------|---------|
| `sse-block-restart` | a second `content_block_start` at an index that is still open |
| `sse-tool-input-cap` | one tool input over `SSE_TOOL_INPUT_LIMIT` (1 MiB) |
| `sse-block-cap` | more than `SSE_BLOCK_LIMIT` (64) open block indices |
| `sse-event-cap` | one event over `SSE_EVENT_LIMIT` (4 MiB), checked on the complete event before it is processed, or pending bytes over the same limit |
| `sse-hold-cap` | held bytes over `SSE_HOLD_LIMIT` (8 MiB), checked as each event is held, before any stop event can release them |

Tool input that does not decode is not a kill. An empty input is a call without arguments (`{}`).
Input cut off by `max_tokens` or by the end of the stream has each string literal decoded leniently
(a trailing unterminated literal and a cut escape included) and scanned, so a literal still kills
and a k-gram still warns. A content-free protocol warning then records the cut:
`sse-tool-json-partial` at `content_block_stop`, `sse-tool-json-partial-eof` at EOF.

Echo store: `<store>/echo/<dev lineage>/echo-hashes.txt`, mode 0600, one 16-digit lowercase
hex hash per line, no bytes and no fingerprint text. Loaded at proxy start.

- Every path is opened with `O_NOFOLLOW`. The directory, the data file and the `.lock` sibling
  must each be owned by this user (`st_uid == getuid()`) and must not be group- or
  other-writable, checked with `lstat` and `fstat`.
- A load that fails those checks returns an empty set, so no exemption is granted (fail closed).
- A save that fails them raises `EchoStoreUnsafe` and never writes through a link.
- A save takes an exclusive `flock` on `<file>.lock`, merges the on-disk set with the writer's
  set (union, so one proxy never drops another's learned hash), writes a unique `mkstemp` temp
  file, sets mode 0600 with `fchmod`, `fsync`s it, and then `os.replace`s it into place.
- The store root is a protected root and is never mounted into a sandbox.
- Outside a dev session the set is memory only.
