"""Decoded scan of JSON request bodies with message-level locations (ADR 0007).

Raw-byte scanning of a request misses fingerprints whose JSON-escaped form differs
from the decoded text. This scans each decoded string leaf of the ``messages`` array
and tags any hit with its message index, role and block type.

Two kinds of block relay the implementer's own files back to the provider: a
``tool_result`` in a ``user`` message, and a ``text`` block (or plain string content)
of a mid-conversation ``system`` message, which agent harnesses inject with file and
tool output the agent produced (ADR 0026). Code written to a spec converges on short
windows of the hidden tests, so a few isolated k-gram hits there are expected and
only warn. Such a block is still blocked when it carries a literal sentinel or at
least ``TOOL_RESULT_KGRAM_THRESHOLD`` distinct hidden k-grams, which is what reading a
hidden file back looks like. Every other request block stays strict: one k-gram
blocks. That includes ``user`` text, where operator and human prompts live, and the
top-level ``system`` field. The one exception in ``user`` text is the inside of a
well-formed ``<system-reminder>`` pair, which harnesses use to relay the same tool
output; it gets the relay budget, counted per reminder-bearing block, while the text
around it, tags included, stays strict (ADR 0027). A block with more than
``MAX_REMINDERS_PER_BLOCK`` pairs gets no reminder budget at all (ADR 0029).

Tolerance needs two things. The (role, block) pair must be one of the two relays
above. The body must also be fully covered by this decoded scan: no duplicate object
keys (``json.loads`` keeps only the last copy), and every object key is scanned
strictly. Otherwise the caller's raw-byte pass, which skips tolerated hashes, could
miss a copy of them that this scan never saw. A body that fails either condition
scans every block strictly.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from cheeseless.domain.block_spans import STRING_CONTENT, Span, block_spans, text_token
from cheeseless.domain.dlp import DlpScanner, ScanHit
from cheeseless.domain.hit_location import KEY, relay_location, request_location, top_location
from cheeseless.domain.json_string import char_offsets
from cheeseless.domain.sse_gate import iter_leaves
from cheeseless.domain.system_reminder import (
    CLOSE,
    OPEN,
    outside_spans,
    reminder_spans,
)

TOOL_RESULT = "tool_result"
TEXT = "text"
# (role, block type) pairs that relay the agent's own output; see the module docstring.
RELAYS = frozenset({("user", TOOL_RESULT), ("system", TEXT)})
# Distinct non-echo hidden k-grams one relay block may carry before it blocks.
# 64 windows of 24 bytes is roughly 90 contiguous bytes of a hidden file: more than
# the convergent identifiers and call shapes a spec-driven implementation shares
# with its tests, less than any test function worth leaking.
TOOL_RESULT_KGRAM_THRESHOLD = 64
# Most well-formed reminder pairs one user text may hold and keep the relay budget.
# Harnesses inject one to a few per block; a text cut into dozens of pairs is not a
# relay, so it is scanned strictly as a whole (ADR 0029).
MAX_REMINDERS_PER_BLOCK = 32
# Distinct tolerated k-grams one request may add to those tolerated by earlier
# requests of the same task before the request blocks (ADR 0029). The relay budget is
# per block, so without it one request could split a hidden file across many relay
# blocks, each under the threshold. History is re-sent on every turn, so the cap is on
# new hashes only: the union over a whole request grows with session length.
NEW_TOLERATED_KGRAM_THRESHOLD = 3 * TOOL_RESULT_KGRAM_THRESHOLD


@dataclass(frozen=True)
class RequestScan:
    """The blocking hit, if any, and content-free warnings for tolerated hits.

    ``tolerated`` holds the k-gram hashes the warnings stand for, and ``ranges`` the
    absolute ``[start, end)`` raw body ranges of the relay bytes they were counted in.
    A later raw-byte scan of the same body exempts a tolerated hash only in a window
    lying wholly inside one range (ADR 0030); anywhere else it still blocks.
    """

    hit: ScanHit | None = None
    warnings: tuple[ScanHit, ...] = field(default=())
    tolerated: frozenset[int] = field(default=frozenset())
    ranges: tuple[Span, ...] = field(default=())


def _wire_forms(texts: list[str], own: Sequence[bytes]) -> Iterator[bytes]:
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
    for part in own:
        if part:
            yield part


def _is_relay(role: object, block: object) -> bool:
    return isinstance(role, str) and isinstance(block, str) and (role, block) in RELAYS


def _scan_relay(
    scanner: DlpScanner, texts: list[str], location: str, own: Sequence[bytes]
) -> tuple[ScanHit | None, frozenset[int]]:
    """(blocking hit, tolerated k-grams) for one relay block."""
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


def _scan_leaves(scanner: DlpScanner, value: object, location: str) -> ScanHit | None:
    """Strict scan of every string leaf of a decoded value.

    Every part of a message outside its content blocks goes through here, so a hash a
    relay block tolerated cannot pass the raw-byte pass unseen in another field.
    """
    for _location, text in iter_leaves(value, "message"):
        hit = _scan_text(scanner, text, location)
        if hit is not None:
            return hit
    return None


def _relay_result(
    scanner: DlpScanner,
    texts: list[str],
    location: str,
    own: Sequence[bytes],
    ranges: Sequence[Span],
) -> RequestScan:
    """One relay block as a scan result: a hit, or one counted warning, or nothing.

    ``ranges`` are where the ``own`` bytes sit in the body, absolute and non-empty.
    """
    hit, found = _scan_relay(scanner, texts, location, own)
    if hit is not None:
        return RequestScan(hit)
    if not found:
        return RequestScan()
    warning = ScanHit("kgram", f"{min(found):016x}", location=f"{location} kgrams={len(found)}")
    return RequestScan(None, (warning,), found, tuple(ranges))


def _span_result(
    scanner: DlpScanner, texts: list[str], location: str, raw: bytes, span: Span | None
) -> RequestScan:
    """A whole relay block whose raw bytes are ``raw[span]``; no span, no raw bytes."""
    if span is None or span[1] <= span[0]:
        return _relay_result(scanner, texts, location, (), ())
    return _relay_result(scanner, texts, location, (raw[span[0] : span[1]],), (span,))


def _raw_ranges(text: str, pieces: list[Span], raw: bytes, span: Span | None) -> list[Span]:
    """Where each decoded ``text[start:end]`` piece sits in ``raw``; none if unmappable.

    ``raw[span]`` is the block (or string ``content`` member) holding ``text``. The
    pieces are mapped through that string token's own bytes, never found by search
    (ADR 0030).
    """
    token = text_token(raw, span) if span is not None else None
    if token is None:
        return []
    offsets = char_offsets(raw[token[0] : token[1]], text)
    if offsets is None:
        return []
    return [(token[0] + offsets[start], token[0] + offsets[end]) for start, end in pieces]


def _scan_reminders(
    scanner: DlpScanner, text: str, location: str, raw: bytes, span: Span | None
) -> RequestScan:
    """A user text: strict, except the inside of well-formed system-reminder pairs (ADR 0027).

    ``raw[span]`` is the raw body slice of the block holding ``text``; each reminder's
    raw bytes are located in it alone, so raw tolerance cannot reach outside the
    reminders.
    """
    inner = reminder_spans(text)
    if len(inner) > MAX_REMINDERS_PER_BLOCK:
        return RequestScan(_scan_text(scanner, text, location))
    for piece in outside_spans(text, inner):
        hit = _scan_text(scanner, piece, location)
        if hit is not None:
            return RequestScan(hit)
    # Counted with their tags, so a window straddling a tag edge (which neither the
    # outside pieces nor the bare inner text contain whole) is still counted; the raw
    # ranges cover the tags too, so the same window is exempt there.
    pieces = [(start - len(OPEN), end + len(CLOSE)) for start, end in inner]
    tagged = [text[start:end] for start, end in pieces]
    ranges = _raw_ranges(text, pieces, raw, span)
    own = [raw[start:end] for start, end in ranges]
    return _relay_result(scanner, tagged, location, own, ranges)


def _scan_user_block(
    scanner: DlpScanner, body: dict[str, Any], location: str, raw: bytes, span: Span | None
) -> RequestScan:
    """A user text block: its ``text`` through reminders, every other leaf strictly."""
    text = body.get("text")
    if not isinstance(text, str):
        return RequestScan(_scan_leaves(scanner, body, location))
    rest = {key: value for key, value in body.items() if key != "text"}
    hit = _scan_leaves(scanner, rest, location)
    if hit is not None:
        return RequestScan(hit)
    return _scan_reminders(scanner, text, location, raw, span)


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
    ranges: list[Span] = []
    for position, item in enumerate(content):
        if not isinstance(item, dict):
            continue
        block = item.get("type")
        body = {key: value for key, value in item.items() if key != "type"}
        location = request_location(message, role, block)
        leaves = [text for _location, text in iter_leaves(body, "block")]
        if tolerant and (_is_relay(role, block) or (role == "user" and block == TEXT)):
            span = spans.get((message, position))
            if _is_relay(role, block):
                result = _span_result(scanner, leaves, location, raw, span)
            else:
                result = _scan_user_block(scanner, body, location, raw, span)
            warnings.extend(result.warnings)
            tolerated |= result.tolerated
            ranges.extend(result.ranges)
            if result.hit is not None:
                return RequestScan(result.hit, tuple(warnings), frozenset(tolerated))
            continue
        for text in leaves:
            hit = _scan_text(scanner, text, location)
            if hit is not None:
                return RequestScan(hit, tuple(warnings), frozenset(tolerated))
    return RequestScan(None, tuple(warnings), frozenset(tolerated), tuple(ranges))


def _scan_message(
    scanner: DlpScanner,
    index: int,
    message: object,
    tolerant: bool,
    body: bytes,
    spans: dict[tuple[int, int], Span],
) -> RequestScan:
    if not isinstance(message, dict):
        return RequestScan(_scan_leaves(scanner, message, request_location(index, None, None)))
    role = message.get("role")
    content = message.get("content")
    others = {key: value for key, value in message.items() if key != "content"}
    hit = _scan_leaves(scanner, others, request_location(index, role, None))
    if hit is not None:
        return RequestScan(hit)
    if isinstance(content, str):
        location = request_location(index, role, TEXT)
        if tolerant and _is_relay(role, TEXT):
            span = spans.get((index, STRING_CONTENT))
            return _span_result(scanner, [content], location, body, span)
        if tolerant and role == "user":
            span = spans.get((index, STRING_CONTENT))
            return _scan_reminders(scanner, content, location, body, span)
        return RequestScan(_scan_text(scanner, content, location))
    if isinstance(content, list):
        return _scan_blocks(scanner, index, role, content, tolerant, body, spans)
    return RequestScan(_scan_leaves(scanner, content, request_location(index, role, None)))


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
    ranges: list[Span] = []
    messages = document.get("messages")
    if isinstance(messages, list):
        spans = block_spans(body) if tolerant else {}
        for index, message in enumerate(messages):
            result = _scan_message(scanner, index, message, tolerant, body, spans)
            warnings.extend(result.warnings)
            tolerated |= result.tolerated
            ranges.extend(result.ranges)
            if result.hit is not None:
                return RequestScan(result.hit, tuple(warnings), frozenset(tolerated))
    for key, value in document.items():
        if key == "messages":
            continue
        for _location, text in iter_leaves(value, key):
            hit = _scan_text(scanner, text, top_location(key))
            if hit is not None:
                return RequestScan(hit, tuple(warnings), frozenset(tolerated))
    return RequestScan(None, tuple(warnings), frozenset(tolerated), tuple(ranges))


def novel_tolerated_hit(tolerated: frozenset[int], known: frozenset[int]) -> ScanHit | None:
    """The blocking hit for a request whose newly tolerated k-grams reach the cap, or None.

    ``known`` holds the hashes tolerated by earlier admitted requests of the same task.
    """
    fresh = tolerated - known
    if len(fresh) < NEW_TOLERATED_KGRAM_THRESHOLD:
        return None
    return ScanHit("kgram", f"{min(fresh):016x}", location=relay_location(len(fresh)))


def scan_request_json(body: bytes, scanner: DlpScanner) -> ScanHit | None:
    """The blocking hit of :func:`scan_request`, or None; warnings are dropped."""
    return scan_request(body, scanner).hit
