"""Decoded scan of JSON request bodies with message-level locations (ADR 0007).

Raw-byte scanning of a request misses fingerprints whose JSON-escaped form differs
from the decoded text. This scans each decoded string leaf of the ``messages`` array
and tags any hit with its message index, role and block type.

A ``tool_result`` block is the one place where the implementer's own files come back
to the provider. Code written to a spec converges on short windows of the hidden
tests, so a few isolated k-gram hits there are expected and only warn. A block is
still blocked when it carries a literal sentinel or at least
``TOOL_RESULT_KGRAM_THRESHOLD`` distinct hidden k-grams, which is what reading a
hidden file back looks like. Every other request block stays strict: one k-gram
blocks.

Tolerance needs two things. The block must sit in a ``user`` message, the only role
that legitimately carries tool results. The body must also be fully covered by this
decoded scan: no duplicate object keys (``json.loads`` keeps only the last copy), and
every object key is scanned strictly. Otherwise the caller's raw-byte pass, which
skips tolerated hashes, could miss a copy of them that this scan never saw. A body
that fails either condition scans every block strictly.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Any

from cheeseless.domain.block_spans import Span, block_spans
from cheeseless.domain.dlp import DlpScanner, ScanHit
from cheeseless.domain.hit_location import KEY, request_location, top_location
from cheeseless.domain.sse_gate import iter_leaves

TOOL_RESULT = "tool_result"
# Distinct non-echo hidden k-grams one tool_result block may carry before it blocks.
# 64 windows of 24 bytes is roughly 90 contiguous bytes of a hidden file: more than
# the convergent identifiers and call shapes a spec-driven implementation shares
# with its tests, less than any test function worth leaking.
TOOL_RESULT_KGRAM_THRESHOLD = 64


@dataclass(frozen=True)
class RequestScan:
    """The blocking hit, if any, and content-free warnings for tolerated hits.

    ``tolerated`` holds the k-gram hashes the warnings stand for, so a later raw-byte
    scan of the same body does not block on what this scan chose to tolerate.
    """

    hit: ScanHit | None = None
    warnings: tuple[ScanHit, ...] = field(default=())
    tolerated: frozenset[int] = field(default=frozenset())


def _wire_forms(texts: list[str], own: bytes) -> Iterator[bytes]:
    """Each leaf as decoded text, then the block's own raw bytes.

    The raw-byte pass sees a tool result as escaped JSON, where a real newline is the
    two bytes ``\\n``. Those bytes, with the quotes and keys around them, can equal a
    string literal in a hidden test source, so correct program output can match there
    and nowhere in the decoded text. ``own`` is the block object exactly as it sits in
    the body (see :mod:`cheeseless.domain.block_spans`), so every raw window lying
    inside the block is counted under the same threshold and lands in ``tolerated``.
    Bytes of any other block are never part of it: tolerance cannot be aimed at a
    leak elsewhere in the request. Windows straddling the block edge stay strict.
    """
    for text in texts:
        yield text.encode("utf-8", "surrogatepass")
    if own:
        yield own


def _scan_tool_result(
    scanner: DlpScanner, texts: list[str], location: str, own: bytes
) -> tuple[ScanHit | None, frozenset[int]]:
    """(blocking hit, tolerated k-grams) for one tool_result block."""
    found: set[int] = set()
    for data in _wire_forms(texts, own):
        literal = scanner.scan_literals(data)
        if literal is not None:
            return replace(literal, location=location), frozenset()
        found |= scanner.novel_kgrams(data)
        if len(found) >= TOOL_RESULT_KGRAM_THRESHOLD:
            return ScanHit("kgram", f"{min(found):016x}", location=location), frozenset()
    return None, frozenset(found)


def _scan_text(scanner: DlpScanner, text: str, location: str) -> ScanHit | None:
    hit = scanner.scan(text.encode("utf-8", "surrogatepass"))
    return None if hit is None else replace(hit, location=location)


def _scan_blocks(
    scanner: DlpScanner,
    message: int,
    role: object,
    content: list[Any],
    tolerant: bool,
    raw: bytes,
    spans: dict[tuple[int, int], Span],
) -> RequestScan:
    warnings: list[ScanHit] = []
    tolerated: set[int] = set()
    for position, item in enumerate(content):
        if not isinstance(item, dict):
            continue
        block = item.get("type")
        body = {key: value for key, value in item.items() if key != "type"}
        location = request_location(message, role, block)
        leaves = [text for _location, text in iter_leaves(body, "block")]
        if tolerant and role == "user" and block == TOOL_RESULT:
            start, end = spans.get((message, position), (0, 0))
            hit, found = _scan_tool_result(scanner, leaves, location, raw[start:end])
            if hit is not None:
                return RequestScan(hit, tuple(warnings), frozenset(tolerated))
            if found:
                counted = f"{location} kgrams={len(found)}"
                warnings.append(ScanHit("kgram", f"{min(found):016x}", location=counted))
                tolerated |= found
            continue
        for text in leaves:
            hit = _scan_text(scanner, text, location)
            if hit is not None:
                return RequestScan(hit, tuple(warnings), frozenset(tolerated))
    return RequestScan(None, tuple(warnings), frozenset(tolerated))


def _scan_message(
    scanner: DlpScanner,
    index: int,
    message: object,
    tolerant: bool,
    body: bytes,
    spans: dict[tuple[int, int], Span],
) -> RequestScan:
    if not isinstance(message, dict):
        return RequestScan()
    role = message.get("role")
    content = message.get("content")
    if isinstance(content, str):
        return RequestScan(_scan_text(scanner, content, request_location(index, role, "text")))
    if isinstance(content, list):
        return _scan_blocks(scanner, index, role, content, tolerant, body, spans)
    return RequestScan()


def _iter_keys(value: Any) -> Iterator[str]:
    """Every object key of a decoded JSON value, at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _iter_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_keys(item)


def scan_request(body: bytes, scanner: DlpScanner) -> RequestScan:
    """The first blocking hit in the decoded body, with the warnings seen before it.

    Non-JSON bodies and clean bodies yield an empty result. Object keys are scanned
    strictly with the ``key`` location and other top-level fields strictly with
    ``top=<field>`` (``other`` for an unlisted field). The raw-byte scan remains the
    caller's job.
    """
    duplicates = False

    def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal duplicates
        result = dict(pairs)
        duplicates = duplicates or len(result) != len(pairs)
        return result

    try:
        document = json.loads(body, object_pairs_hook=_pairs)
    except ValueError:
        return RequestScan()
    if not isinstance(document, dict):
        return RequestScan()
    tolerant = not duplicates
    for key in _iter_keys(document):
        hit = _scan_text(scanner, key, KEY)
        if hit is not None:
            return RequestScan(hit)
    warnings: list[ScanHit] = []
    tolerated: set[int] = set()
    messages = document.get("messages")
    if isinstance(messages, list):
        spans = block_spans(body) if tolerant else {}
        for index, message in enumerate(messages):
            result = _scan_message(scanner, index, message, tolerant, body, spans)
            warnings.extend(result.warnings)
            tolerated |= result.tolerated
            if result.hit is not None:
                return RequestScan(result.hit, tuple(warnings), frozenset(tolerated))
    for key, value in document.items():
        if key == "messages":
            continue
        for _location, text in iter_leaves(value, key):
            hit = _scan_text(scanner, text, top_location(key))
            if hit is not None:
                return RequestScan(hit, tuple(warnings), frozenset(tolerated))
    return RequestScan(None, tuple(warnings), frozenset(tolerated))


def scan_request_json(body: bytes, scanner: DlpScanner) -> ScanHit | None:
    """The blocking hit of :func:`scan_request`, or None; warnings are dropped."""
    return scan_request(body, scanner).hit
