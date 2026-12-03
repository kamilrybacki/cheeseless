"""Timeouts shared by the inbound adapters (CLI, UDS client, MCP)."""

# How long an MCP gate call waits for the verifier. A gate call runs a whole suite, so
# this must outlast every host-side run bound: the session timeout (300 s by default)
# and the dev reference timeout (1800 s). A short socket timeout here reports a slow but
# healthy check (for example ``author_crosscheck``) as ``infra_error``.
MCP_GATE_TIMEOUT = 1860.0
