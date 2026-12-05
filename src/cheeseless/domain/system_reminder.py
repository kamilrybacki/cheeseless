"""Well-formed ``<system-reminder>`` spans inside one user text (ADR 0027).

Agent harnesses inject ``<system-reminder>...</system-reminder>`` spans inside user
text; they relay the agent's own file and tool output. Only the text strictly between
a well-formed pair is a relay. Exact, case-sensitive tags only; pairs do not nest. An
unterminated opening tag, a stray closing tag and any pair containing another opening
tag give no span, so that text stays strict.
"""

from __future__ import annotations

import re

OPEN = "<system-reminder>"
CLOSE = "</system-reminder>"
_TAG = re.compile(re.escape(OPEN) + "|" + re.escape(CLOSE))

Span = tuple[int, int]


def reminder_spans(text: str) -> list[Span]:
    """``(start, end)`` offsets of the text inside each well-formed, non-nested pair."""
    spans: list[Span] = []
    depth = 0
    nested = False
    start = 0
    for tag in _TAG.finditer(text):
        if tag.group() == OPEN:
            if depth == 0:
                start, nested = tag.end(), False
            else:
                nested = True
            depth += 1
        elif depth > 0:
            depth -= 1
            if depth == 0 and not nested:
                spans.append((start, tag.start()))
    return spans


def outside_spans(text: str, inner: list[Span]) -> list[str]:
    """The text between the reminder spans, tags included, to be scanned strictly."""
    pieces: list[str] = []
    at = 0
    for start, end in inner:
        pieces.append(text[at:start])
        at = end
    pieces.append(text[at:])
    return [piece for piece in pieces if piece]
