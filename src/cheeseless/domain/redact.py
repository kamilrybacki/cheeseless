"""Generic secret redaction for operator-facing text (role events).

Pure domain: only ``re``. Redaction is best effort on top of the structural rule that
role events never carry raw records. Known token shapes, secret-looking assignments,
URL credentials, PEM blocks and hidden-content sentinels are replaced by ``REDACTED``.
"""

import re

from cheeseless.domain.dlp import redact_sentinels

REDACTED = "[REDACTED]"

_PEM = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
)
_TOKEN_SHAPES = re.compile(
    "|".join(
        (
            r"gh[pousr]_[A-Za-z0-9]{20,}",
            r"github_pat_[A-Za-z0-9_]{20,}",
            r"sk-[A-Za-z0-9_-]{16,}",
            r"A[KS]IA[0-9A-Z]{16}",
            r"xox[abprs]-[A-Za-z0-9-]{10,}",
            r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
            r"AIza[0-9A-Za-z_-]{35}",
            r"glpat-[A-Za-z0-9_-]{20,}",
        )
    )
)
_BEARER = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{16,}")
# Anchored on the keyword, with a bounded name suffix: a free-running ``[A-Za-z0-9_.-]*``
# prefix made every start position rescan the whole run (quadratic on "a.a.a.").
_ASSIGNMENT = re.compile(
    r"(?i)((?:token|secret|passw(?:or)?d|passwd|api[_-]?key|credential|private[_-]?key)"
    r"[A-Za-z0-9_.-]{0,64}+[\"']?\s*[:=]\s*[\"']?)([^\s\"',;]{6,})"
)
_URL_CREDENTIALS = re.compile(r"(://[^\s/:@]+:)[^\s/@]+(@)")


def redact_text(text: str) -> str:
    """Return ``text`` with secret-looking spans replaced by ``REDACTED``."""
    if not text:
        return text
    out = _PEM.sub(REDACTED, text)
    out = _TOKEN_SHAPES.sub(REDACTED, out)
    out = _BEARER.sub(lambda m: m.group(1) + REDACTED, out)
    out = _ASSIGNMENT.sub(_keep_name, out)
    out = _URL_CREDENTIALS.sub(lambda m: m.group(1) + REDACTED + m.group(2), out)
    return redact_sentinels(out)


def _keep_name(match: re.Match[str]) -> str:
    return match.group(1) + (REDACTED if match.group(2) != REDACTED else match.group(2))
