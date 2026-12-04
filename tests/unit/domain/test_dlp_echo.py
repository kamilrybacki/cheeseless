"""Echo exemption is exact-hash only; literal sentinels are never exempted (ADR 0007).

All fingerprints here are SYNTHETIC.
"""

from __future__ import annotations

import json

from cheeseless.domain.dlp import KGRAM_SIZE, DlpScanner, ScanHit, build_fingerprints
from cheeseless.domain.request_scan import scan_request_json

SECRET = b'emit("zulu-yankee-tang")'
OTHER = b"other-hidden-window-0099"
SENTINEL = b"CHEESELESS-SENTINEL-abc123XYZ"
assert len(SECRET) == KGRAM_SIZE
assert len(OTHER) == KGRAM_SIZE


def _scanner(*hidden: bytes) -> DlpScanner:
    artifacts = [(f"acceptance/hidden/{index}.py", data) for index, data in enumerate(hidden)]
    return DlpScanner(build_fingerprints("a" * 64, artifacts, [b"public"]))


def test_kgram_hits_returns_the_exact_fingerprint_windows_present():
    scanner = _scanner(SECRET)
    hits = scanner.kgram_hits(b"prefix " + SECRET + b" tail")
    assert hits == scanner.kgram_hits(SECRET)
    assert len(hits) == 1


def test_kgram_hits_is_empty_when_no_fingerprint_window_occurs():
    assert _scanner(SECRET).kgram_hits(b"nothing hidden in this text at all") == frozenset()


def test_exempting_removes_only_the_exact_hashes():
    scanner = _scanner(SECRET, OTHER)
    exempt = scanner.exempting(scanner.kgram_hits(SECRET))
    assert exempt.scan(SECRET) is None
    other_id = next(iter(scanner.kgram_hits(OTHER)))
    assert exempt.scan(OTHER) == ScanHit("kgram", f"{other_id:016x}")


def test_exempting_never_exempts_literal_sentinels():
    scanner = _scanner(SENTINEL)
    everything = scanner.kgram_hits(SENTINEL)
    assert everything, "the sentinel must have k-grams for this test to mean anything"
    hit = scanner.exempting(everything).scan(SENTINEL)
    assert hit is not None
    assert hit.rule == "literal"


def test_exempting_with_nothing_returns_an_equivalent_scanner():
    scanner = _scanner(SECRET)
    assert scanner.exempting(frozenset()).scan(SECRET) == scanner.scan(SECRET)


def test_request_json_scan_matches_decoded_text_not_raw_escapes():
    body = json.dumps(
        {"messages": [{"role": "user", "content": [{"type": "text", "text": SECRET.decode()}]}]}
    ).encode()
    assert SECRET not in body  # the raw wire form is JSON-escaped
    hit = scan_request_json(body, _scanner(SECRET))
    assert hit is not None
    assert hit.rule == "kgram"
    assert hit.location == "message=0 role=user block=text"


def test_request_location_maps_unknown_roles_to_other_and_never_carries_bytes():
    body = json.dumps(
        {"messages": [{"role": 'evil"x', "content": [{"type": "text", "text": SECRET.decode()}]}]}
    ).encode()
    hit = scan_request_json(body, _scanner(SECRET))
    assert hit is not None
    assert hit.location == "message=0 role=other block=text"
    assert b"zulu" not in hit.location.encode()


def test_request_json_scan_is_silent_on_clean_and_non_json_bodies():
    scanner = _scanner(SECRET)
    assert scan_request_json(b'{"messages": []}', scanner) is None
    assert scan_request_json(b"not json at all", scanner) is None
