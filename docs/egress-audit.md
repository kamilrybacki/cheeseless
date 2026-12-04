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
`direction=echo` (not a kill, not silenced). Only the exact hash counts, literal hits are never
echoes and always kill, raw non-SSE responses do not teach, and no cross-leaf window is scanned.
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
