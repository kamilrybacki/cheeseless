"""mitmproxy addon enforcing the egress rules and streaming DLP (ADR 0007).

The addon holds only the digest-only fingerprint set. It never logs or stores a
body, header or hidden match. Every response it generates itself is a catalogue
``cheeseless.v1.Error`` plus ``X-Cheeseless-Code``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from mitmproxy import http

from cheeseless.domain.audit import (
    KNOWN_METHODS,
    OTHER_METHOD,
    REQUEST_ADMITTED,
    RESPONSE_CLEAN,
    AuditEvent,
)
from cheeseless.domain.dlp import (
    DIRECTION_ECHO,
    DIRECTION_REQUEST,
    DIRECTION_RESPONSE,
    BodyScanner,
    DlpScanner,
    ScanHit,
    inspect_archive,
    looks_archive,
)
from cheeseless.domain.egress_policy import Decision, EgressPolicy, normalize_host
from cheeseless.domain.errors import CATALOGUE, ErrorCode, ErrorDetails, docs_anchor
from cheeseless.domain.hit_location import OTHER, RAW
from cheeseless.domain.request_scan import RequestScan, novel_tolerated_hit, scan_request
from cheeseless.domain.sse_gate import SseGate

EVENT_STREAM_TYPE = "text/event-stream"

# (host, rule, fingerprint id, direction, location): fatal. Never carries payload bytes;
# the location is an allowlisted label such as ``message=0 role=user block=text``.
HitCallback = Callable[[str, str, str, str, str], None]
# Same shape: a non-fatal warning (a k-gram in a response, provider to agent).
WarningCallback = Callable[[str, str, str, str, str], None]
AuditCallback = Callable[[AuditEvent], None]
# The cumulative set of learned echo hashes (hex-persisted by the caller).
EchoCallback = Callable[[frozenset[int]], None]


def _is_event_stream(headers: Any) -> bool:
    raw = headers.get("content-type", "")
    return str(raw).split(";", 1)[0].strip().lower() == EVENT_STREAM_TYPE


def _wire_code(code: ErrorCode) -> str:
    return f"ERROR_CODE_{code.name}"


def error_body(code: ErrorCode, host: str) -> bytes:
    entry = CATALOGUE[code]
    details: dict[str, str] = {}
    try:
        ErrorDetails(host=host)
    except ValueError:
        host = ""
    if host:
        details["host"] = host
    payload = {
        "code": _wire_code(code),
        "reason": entry.reason,
        "hint": entry.hint,
        "retryable": entry.retryable,
        "details": details,
        "docs": docs_anchor(code),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def error_response(code: ErrorCode, host: str) -> http.Response:
    headers = {
        "content-type": "application/json",
        "x-cheeseless-code": code.name,
        "cache-control": "no-store",
    }
    return http.Response.make(403, error_body(code, host), headers)


class EgressAddon:
    def __init__(
        self,
        policy: EgressPolicy,
        scanner: DlpScanner,
        on_hit: HitCallback | None = None,
        on_audit: AuditCallback | None = None,
        on_warning: WarningCallback | None = None,
        echo: frozenset[int] = frozenset(),
        on_echo: EchoCallback | None = None,
        relayed: frozenset[int] = frozenset(),
        on_relayed: EchoCallback | None = None,
    ) -> None:
        self._policy = policy
        self._scanner = scanner
        self._on_hit = on_hit or (lambda host, rule, fingerprint, direction, location: None)
        self._on_warning = on_warning or (lambda host, rule, fingerprint, direction, location: None)
        self._on_audit = on_audit or (lambda event: None)
        self._on_echo = on_echo or (lambda hashes: None)
        self._echo: frozenset[int] = frozenset(echo)
        # Hashes tolerated in earlier admitted requests (ADR 0029). Never an exemption:
        # it only decides which tolerated hashes count as new against the request cap.
        self._on_relayed = on_relayed or (lambda hashes: None)
        self._relayed: frozenset[int] = frozenset(relayed)
        self._states: dict[str, BodyScanner] = {}
        self._gates: dict[str, SseGate] = {}

    # -- request side ---------------------------------------------------------

    def http_connect(self, flow: http.HTTPFlow) -> None:
        host = flow.request.pretty_host
        try:
            decision = self._policy.check_connect(host)
        except Exception:  # noqa: BLE001 - fail closed
            flow.response = error_response(ErrorCode.DLP_BLOCKED, host)
            self._mark(flow)
            return
        if decision is not None:
            flow.response = error_response(decision.code, host)
            self._mark(flow)

    def request(self, flow: http.HTTPFlow) -> None:
        host = flow.request.pretty_host
        try:
            self._request(flow)
        except Exception:  # noqa: BLE001 - a proxy bug must fail closed
            self._block(flow, host, ScanHit("protocol", "proxy-error"), DIRECTION_REQUEST)

    def _request(self, flow: http.HTTPFlow) -> None:
        if self._already_blocked(flow):
            return
        request = flow.request
        host = request.pretty_host
        headers = dict(request.headers)
        try:
            body = request.get_content(strict=False) or b""
        except ValueError:
            self._deny(flow, host, ErrorCode.DLP_BLOCKED)
            return
        decision = self._policy.check_request(
            request.method, host, request.pretty_url, headers, body
        )
        if decision is not None:
            self._apply_decision(flow, host, decision)
            return
        hit, _ = self._scan_parts((request.pretty_url, *headers.keys(), *headers.values()))
        if hit is not None:
            self._block(flow, host, hit, DIRECTION_REQUEST)
            return
        scanner = self._scanner.with_echo(self._echo)
        raw = scanner
        tolerated: frozenset[int] = frozenset()
        decoded = RequestScan()
        if body:
            decoded = scan_request(body, scanner)
            if decoded.hit is not None:
                self._block(flow, host, decoded.hit, DIRECTION_REQUEST)
                return
            tolerated = decoded.tolerated
            aggregate = novel_tolerated_hit(tolerated, self._relayed)
            if aggregate is not None:
                self._block(flow, host, aggregate, DIRECTION_REQUEST)
                return
            if tolerated and not looks_archive(body):
                # The raw-byte pass exempts what the decoded pass tolerated only inside
                # the relay bytes it was counted in (ADR 0030). A body that looks like an
                # archive is walked as one, so its ranges would not apply: no tolerance.
                raw = self._scanner.with_relay(self._echo, tolerated, decoded.ranges)
            inspection = inspect_archive(body, raw)
            if not inspection.clean:
                hit = (
                    replace(inspection.hit, location=RAW)
                    if inspection.hit is not None
                    else ScanHit("archive", "archive-unsafe")
                )
                self._block(flow, host, hit, DIRECTION_REQUEST)
                return
        for warning in decoded.warnings:
            self._on_warning(
                host, warning.rule, warning.fingerprint_id, DIRECTION_REQUEST, warning.location
            )
        for value in sorted(scanner.echoed | (raw.echoed - tolerated)):
            self._on_warning(host, "kgram", f"{value:016x}", DIRECTION_ECHO, "other")
        request.headers.pop("accept-encoding", None)
        request.headers["accept-encoding"] = "identity"
        self._admit(flow, host, request.method)
        if flow.response is None and flow.metadata.get("cheeseless_admitted"):
            self._remember_relayed(tolerated)

    # -- response side --------------------------------------------------------

    def responseheaders(self, flow: http.HTTPFlow) -> None:
        host = flow.request.pretty_host
        try:
            self._responseheaders(flow)
        except Exception:  # noqa: BLE001 - a proxy bug must fail closed
            self._block(flow, host, ScanHit("protocol", "proxy-error"), DIRECTION_RESPONSE)

    def _responseheaders(self, flow: http.HTTPFlow) -> None:
        if self._already_blocked(flow) or flow.response is None:
            return
        response = flow.response
        host = flow.request.pretty_host
        decision = self._policy.check_response(host, dict(response.headers))
        if decision is not None:
            if decision.code is ErrorCode.EGRESS_DOMAIN_DENIED:
                self._set_error(flow, decision.code, host)
                return
            response.stream = False
            flow.metadata["cheeseless_pending"] = (ErrorCode.DLP_BLOCKED, decision.rule)
            return
        hit, warned = self._scan_parts(
            (flow.request.pretty_url, *response.headers.keys(), *response.headers.values()),
            warn_kgram=True,
        )
        for item in warned:
            self._warn(flow, host, item)
        if hit is not None:
            self._block(flow, host, hit, DIRECTION_RESPONSE)
            return
        state = BodyScanner(self._scanner, warn_kgram=True)
        self._states[flow.id] = state
        if _is_event_stream(response.headers):
            self._gates[flow.id] = SseGate(self._scanner)

        def stream(chunk: bytes) -> list[bytes]:
            # An empty bytes chunk is the HTTP/1.1 chunked terminator, so a held-back
            # (or blocked) chunk must yield no chunks at all, never ``b""``.
            out = self._stream(flow, state, chunk)
            return [out] if out else []

        response.stream = stream

    def response(self, flow: http.HTTPFlow) -> None:
        self._states.pop(flow.id, None)
        self._gates.pop(flow.id, None)
        pending = flow.metadata.pop("cheeseless_pending", None)
        if pending is None:
            if not self._already_blocked(flow):
                self._audit_clean_response(flow)
            return
        code, rule = pending
        host = flow.request.pretty_host
        try:
            self._set_error(flow, code, host)
            self._on_hit(host, "encoded", rule, DIRECTION_RESPONSE, OTHER)
        except Exception:  # noqa: BLE001 - never forward a pending block
            flow.kill()  # type: ignore[no-untyped-call]

    # -- allow audit (P11-11) -------------------------------------------------

    def _request_id(self, flow: http.HTTPFlow) -> str:
        known = flow.metadata.get("cheeseless_request_id")
        if isinstance(known, str):
            return known
        value = hashlib.sha256(flow.id.encode("utf-8", "replace")).hexdigest()[:32]
        flow.metadata["cheeseless_request_id"] = value
        return value

    @staticmethod
    def _safe_method(raw: object) -> str:
        """Map the wire method to the closed canonical set; never copy its text."""
        if not isinstance(raw, str) or len(raw) > 7:
            return OTHER_METHOD
        upper = raw.upper()
        return upper if upper in KNOWN_METHODS else OTHER_METHOD

    def _admit(self, flow: http.HTTPFlow, host: str, method: object) -> None:
        """Record the admitted request, after policy and request DLP inspection."""
        if flow.metadata.get("cheeseless_admitted"):
            return
        try:
            normalized = normalize_host(host)
            if normalized not in self._policy.allowed_hosts:
                raise ValueError("audit host is not on the allowlist")
            event = AuditEvent(
                request_id=self._request_id(flow),
                stage=REQUEST_ADMITTED,
                host=normalized,
                method=self._safe_method(method),
                rule=self._policy.allow_rule(normalized),
            )
            self._on_audit(event)
        except Exception:  # noqa: BLE001 - an unaudited request is not allowed
            self._audit_failure(flow, host, request_stage=True)
            return
        flow.metadata["cheeseless_admitted"] = (
            event.request_id,
            event.host,
            event.method,
            event.rule,
        )

    def _audit_clean_response(self, flow: http.HTTPFlow) -> None:
        """Record a fully clean response once the stream has completed."""
        admitted = flow.metadata.get("cheeseless_admitted")
        if not isinstance(admitted, tuple) or flow.metadata.get("cheeseless_audited_response"):
            return
        flow.metadata["cheeseless_audited_response"] = True
        request_id, host, method, rule = admitted
        try:
            self._on_audit(
                AuditEvent(
                    request_id=request_id,
                    stage=RESPONSE_CLEAN,
                    host=host,
                    method=method,
                    rule=rule,
                )
            )
        except Exception:  # noqa: BLE001 - fail the session closed on a lost audit
            # The response bytes have necessarily left the proxy by now (P11-11).
            self._audit_failure(flow, host, request_stage=False)

    def _audit_failure(self, flow: http.HTTPFlow, host: str, *, request_stage: bool) -> None:
        self._mark(flow)
        if request_stage:
            self._set_error(flow, ErrorCode.INFRA_ERROR, host)
        try:
            self._on_hit(
                host,
                "audit",
                "audit-unavailable",
                DIRECTION_REQUEST if request_stage else DIRECTION_RESPONSE,
                OTHER,
            )
        except Exception:  # noqa: BLE001
            flow.kill()  # type: ignore[no-untyped-call]

    # -- helpers --------------------------------------------------------------

    def _stream(self, flow: http.HTTPFlow, state: BodyScanner, chunk: bytes) -> bytes:
        gate = self._gates.get(flow.id)
        try:
            out = state.feed(chunk)
            if gate is not None:
                out = gate.feed(out)
                if not chunk:
                    out += gate.close()
        except Exception:  # noqa: BLE001 - fail closed on a scanner bug
            state.fail()
            out = b""
        host = flow.request.pretty_host
        for item in state.warnings:
            self._warn(flow, host, item)
        if gate is not None:
            for item in gate.warnings:
                self._warn(flow, host, item)
        hit = state.hit or (gate.hit if gate is not None else None)
        if hit is not None:
            if not flow.metadata.get("cheeseless_blocked"):
                self._block(flow, host, hit, DIRECTION_RESPONSE, streaming=True)
            return b""
        if gate is not None and not chunk and not flow.metadata.get("cheeseless_blocked"):
            self._learn_echoes(gate.echo_hashes)
        return out

    def _remember_relayed(self, hashes: frozenset[int]) -> None:
        """Record what an admitted request tolerated, so a re-sent history is not new."""
        fresh = hashes - self._relayed
        if not fresh:
            return
        self._relayed = self._relayed | fresh
        try:
            self._on_relayed(self._relayed)
        except Exception:  # noqa: BLE001 - a lost save only makes a later request stricter
            return

    def _learn_echoes(self, hashes: frozenset[int]) -> None:
        """Exempt provider-emitted k-grams that were seen in a clean SSE response.

        Only exact k-gram hashes are learned; literal hits never reach this point
        because the gate reports no echo hashes for a response that was blocked.
        """
        fresh = hashes - self._echo
        if not fresh:
            return
        self._echo = self._echo | fresh
        try:
            self._on_echo(self._echo)
        except Exception:  # noqa: BLE001 - a lost echo save only costs a later re-block
            return

    def _warn(self, flow: http.HTTPFlow, host: str, hit: ScanHit) -> None:
        """Report a response k-gram hit once per flow and fingerprint; never blocks."""
        seen = flow.metadata.setdefault("cheeseless_warned", set())
        if hit.fingerprint_id in seen:
            return
        seen.add(hit.fingerprint_id)
        try:
            self._on_warning(host, hit.rule, hit.fingerprint_id, DIRECTION_RESPONSE, hit.location)
        except Exception:  # noqa: BLE001 - a lost warning must never stall or drop a stream
            return

    def _scan_parts(
        self, parts: tuple[Any, ...], *, warn_kgram: bool = False
    ) -> tuple[ScanHit | None, list[ScanHit]]:
        """The first fatal hit, plus the k-gram warnings seen before it (when allowed)."""
        warned: list[ScanHit] = []
        for part in parts:
            data = part if isinstance(part, bytes) else str(part).encode("utf-8", "replace")
            hit = self._scanner.scan(data)
            if hit is None:
                continue
            if warn_kgram and hit.rule == "kgram":
                warned.append(hit)
                continue
            return hit, warned
        return None, warned

    def _apply_decision(self, flow: http.HTTPFlow, host: str, decision: Decision) -> None:
        if decision.code is ErrorCode.DLP_BLOCKED:
            self._block(flow, host, ScanHit("protocol", decision.rule), DIRECTION_REQUEST)
            return
        self._set_error(flow, decision.code, host)

    def _deny(self, flow: http.HTTPFlow, host: str, code: ErrorCode) -> None:
        self._set_error(flow, code, host)

    def _block(
        self,
        flow: http.HTTPFlow,
        host: str,
        hit: ScanHit,
        direction: str,
        *,
        streaming: bool = False,
    ) -> None:
        self._mark(flow)
        try:
            if streaming:
                flow.kill()  # type: ignore[no-untyped-call]
            else:
                self._set_error(flow, ErrorCode.DLP_BLOCKED, host)
        finally:
            self._on_hit(host, hit.rule, hit.fingerprint_id, direction, hit.location)

    def _set_error(self, flow: http.HTTPFlow, code: ErrorCode, host: str) -> None:
        body = error_body(code, host)
        response = flow.response
        if response is None:
            flow.response = error_response(code, host)
        else:
            response.status_code = 403
            response.reason = "Forbidden"
            response.headers.clear()
            response.content = body
            response.headers["content-type"] = "application/json"
            response.headers["content-length"] = str(len(body))
            response.headers["cache-control"] = "no-store"
            response.headers["x-cheeseless-code"] = code.name
            response.stream = False
        self._mark(flow)

    def _already_blocked(self, flow: http.HTTPFlow) -> bool:
        return bool(flow.metadata.get("cheeseless_blocked"))

    def _mark(self, flow: http.HTTPFlow) -> None:
        flow.metadata["cheeseless_blocked"] = True


__all__ = ["AuditCallback", "EgressAddon", "WarningCallback", "error_body", "error_response"]
