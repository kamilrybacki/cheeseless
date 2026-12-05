"""Host-only ``gate-report`` output: one ``gate-report-v1`` JSON line (read-only).

The only port it touches is ``GateObservation``. Nothing here is exposed on MCP or UDS.
stdout carries exactly one report line on success and nothing on failure; a typed error
goes to stderr as one JSON line built from the error catalogue, never from raw store text.
"""

from __future__ import annotations

import json
from typing import TextIO

from cheeseless.app.gate_report import ResultUnverifiable, read_gate_report
from cheeseless.domain.gate_report import encode_gate_report
from cheeseless.ports.gate_observe import GateObservation
from cheeseless.ports.store import StoreError

EXIT_OK = 0
EXIT_ERROR_LINE = 1
EXIT_UNVERIFIABLE = 4
EXIT_INTERRUPTED = 130
STORE_ERROR_CODE = "store_unreadable"


def run_gate_report(port: GateObservation, lineage: str, *, out: TextIO, err: TextIO) -> int:
    """Print the lineage's verified gate report and return the exit code.

    0 for a report line (NONE included); 4 with a typed ``result_unverifiable`` error on
    stderr when the stored result fails HMAC verification; 1 with a fixed error line for
    an unreadable store. A closed pipe exits 0 and an interrupt 130, both silently.
    """
    try:
        line = encode_gate_report(lineage, read_gate_report(port, lineage))
        out.write(line + "\n")
        out.flush()
        return EXIT_OK
    except ResultUnverifiable as exc:
        return _error_line(
            err,
            {
                "error": exc.error.code.value,
                "reason": exc.error.reason,
                "hint": exc.error.hint,
                "docs": exc.error.docs,
            },
            EXIT_UNVERIFIABLE,
        )
    except BrokenPipeError:
        return EXIT_OK
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    except (StoreError, OSError, ValueError):
        return _error_line(err, {"error": STORE_ERROR_CODE}, EXIT_ERROR_LINE)


def _error_line(err: TextIO, payload: dict[str, str], code: int) -> int:
    try:
        err.write(json.dumps(payload, separators=(",", ":")) + "\n")
        err.flush()
    except OSError:
        pass  # stderr itself is broken; the exit code is all that is left to report
    return code
