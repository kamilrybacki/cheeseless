"""Decoded scan of JSON request bodies with message-level locations (ADR 0007).

Raw-byte scanning of a request misses fingerprints whose JSON-escaped form differs
from the decoded text. This scans each decoded string leaf of the ``messages`` array
and tags any hit with its message index, role and block type.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from cheeseless.domain.dlp import DlpScanner, ScanHit
from cheeseless.domain.hit_location import OTHER, request_location
from cheeseless.domain.sse_gate import iter_leaves


def _scan_text(scanner: DlpScanner, text: str, location: str) -> ScanHit | None:
    hit = scanner.scan(text.encode("utf-8", "surrogatepass"))
    return None if hit is None else replace(hit, location=location)


def _scan_blocks(
    scanner: DlpScanner, message: int, role: object, content: list[Any]
) -> ScanHit | None:
    for item in content:
        if not isinstance(item, dict):
            continue
        block = item.get("type")
        body = {key: value for key, value in item.items() if key != "type"}
        for _location, text in iter_leaves(body, "block"):
            hit = _scan_text(scanner, text, request_location(message, role, block))
            if hit is not None:
                return hit
    return None


def _scan_message(scanner: DlpScanner, index: int, message: object) -> ScanHit | None:
    if not isinstance(message, dict):
        return None
    role = message.get("role")
    content = message.get("content")
    if isinstance(content, str):
        return _scan_text(scanner, content, request_location(index, role, "text"))
    if isinstance(content, list):
        return _scan_blocks(scanner, index, role, content)
    return None


def scan_request_json(body: bytes, scanner: DlpScanner) -> ScanHit | None:
    """First hit in the decoded ``messages`` leaves, or None.

    Non-JSON bodies and clean bodies yield None. Other top-level keys are scanned
    with the ``other`` location. The raw-byte scan remains the caller's job.
    """
    try:
        document = json.loads(body)
    except ValueError:
        return None
    if not isinstance(document, dict):
        return None
    messages = document.get("messages")
    if isinstance(messages, list):
        for index, message in enumerate(messages):
            hit = _scan_message(scanner, index, message)
            if hit is not None:
                return hit
    for key, value in document.items():
        if key == "messages":
            continue
        for _location, text in iter_leaves(value, key):
            hit = _scan_text(scanner, text, OTHER)
            if hit is not None:
                return hit
    return None
