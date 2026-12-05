"""Raw byte offset of each character of one JSON string token (ADR 0030).

The raw-byte DLP pass exempts relay bytes only, so a relay's decoded characters must
map back to the exact bytes that carried them. Searching the body for a re-escaped
copy would trust whatever copy the client placed first, and a client may escape the
same text in many ways (``\\n``, ``\\u000a``, ``\\/``). This walks the token itself.
"""

from __future__ import annotations

_QUOTE = 0x22
_BACKSLASH = 0x5C
_SIMPLE = {
    ord('"'): '"',
    ord("\\"): "\\",
    ord("/"): "/",
    ord("b"): "\b",
    ord("f"): "\f",
    ord("n"): "\n",
    ord("r"): "\r",
    ord("t"): "\t",
}
_HEX = frozenset(b"0123456789abcdefABCDEF")


def _hex4(token: bytes, at: int) -> int | None:
    digits = token[at : at + 4]
    if len(digits) != 4 or not all(digit in _HEX for digit in digits):
        return None
    return int(digits, 16)


def _escape(token: bytes, at: int) -> tuple[str | None, int]:
    """The character of the escape at ``at`` and the offset just past it."""
    kind = token[at + 1] if at + 1 < len(token) else -1
    if kind != ord("u"):
        return _SIMPLE.get(kind), at + 2
    unit = _hex4(token, at + 2)
    if unit is None:
        return None, at
    at += 6
    if 0xD800 <= unit < 0xDC00 and token[at : at + 2] == b"\\u":
        low = _hex4(token, at + 2)
        if low is not None and 0xDC00 <= low < 0xE000:
            return chr(0x10000 + ((unit - 0xD800) << 10) + (low - 0xDC00)), at + 6
    return chr(unit), at


def _utf8(token: bytes, at: int) -> tuple[str | None, int]:
    """The character of the UTF-8 sequence at ``at`` and the offset just past it."""
    lead = token[at]
    length = 2 if 0xC2 <= lead <= 0xDF else 3 if 0xE0 <= lead <= 0xEF else 4
    if lead > 0xF4 or lead < 0xC2:
        return None, at
    try:
        char = token[at : at + length].decode("utf-8", "surrogatepass")
    except UnicodeDecodeError:
        return None, at
    return (char, at + length) if len(char) == 1 else (None, at)


def char_offsets(token: bytes, expected: str) -> tuple[int, ...] | None:
    """Offset in ``token`` of each character of its value, then of the closing quote.

    ``token`` is one raw JSON string, quotes included. None unless it decodes to
    exactly ``expected``, so a caller never maps a string onto bytes that are not it.
    """
    if len(token) < 2 or token[0] != _QUOTE or token[-1] != _QUOTE:
        return None
    end = len(token) - 1
    offsets: list[int] = []
    chars: list[str] = []
    at = 1
    while at < end:
        offsets.append(at)
        byte = token[at]
        if byte == _BACKSLASH:
            char, at = _escape(token, at)
        elif byte < 0x80:
            char, at = chr(byte), at + 1
        else:
            char, at = _utf8(token, at)
        if char is None or at > end:
            return None
        chars.append(char)
    offsets.append(end)
    return tuple(offsets) if "".join(chars) == expected else None
