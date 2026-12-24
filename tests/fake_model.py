"""A model that does what a test tells it to, for running the real agent CLIs without paying.

It speaks just enough of Anthropic's Messages API and OpenAI's Responses API: every request for
an answer gets the next step of a script, which is a command to run, a file to write, something
to say, or trouble.

The CLIs run in a box whose only way out is cheeseless's own proxy, and that one connects
through the proxy this machine has in ``HTTPS_PROXY``. The fake plays this last proxy. It takes
CONNECT for any host and answers as that host, with a certificate from a throwaway CA. So
nothing in cheeseless is patched, and no request can get past it to a real API.
"""

from __future__ import annotations

import json
import ssl
import subprocess
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HOST = "model.test"
ACCOUNT = "account-1"
_NAMES = (HOST, "api.anthropic.com", "api.openai.com", "chatgpt.com", "auth.openai.com")
_ACCOUNTS = {  # what chatgpt.com tells Codex about a login
    "accounts": [
        {
            "id": ACCOUNT,
            "structure": "personal",
            "plan_type": "pro",
            "workspace_backend_origin": "https://chatgpt.com",
            "account_routing_override": "NO_CONSTRAINT",
        }
    ],
    "account_ordering": [ACCOUNT],
    "default_account_id": ACCOUNT,
}


@dataclass(frozen=True)
class Say:
    """Answer with text, which ends the turn."""

    text: str


@dataclass(frozen=True)
class Run:
    """Have the agent run a shell command."""

    command: str


@dataclass(frozen=True)
class Write:
    """Have the agent write a file with its own editing tool."""

    path: str
    text: str


@dataclass(frozen=True)
class Fail:
    """Refuse the request, however often it is repeated."""

    status: int
    message: str


Step = Say | Run | Write | Fail


@dataclass(frozen=True)
class Request:
    path: str
    headers: Mapping[str, str]  # names in lower case
    body: dict[str, Any]

    @property
    def text(self) -> str:
        return json.dumps(self.body)

    @property
    def tools(self) -> set[str]:
        """The names of everything the CLI offers its model, however it nests them."""
        groups = [self.body.get("tools") or []]
        groups += [i["tools"] for i in self.body.get("input", []) if i.get("tools")]
        found = [tool for group in groups for tool in group]
        found += [inner for tool in found for inner in tool.get("tools", [])]
        return {tool["name"] for tool in found if "name" in tool}


class FakeModel:
    """``proxy`` goes into HTTPS_PROXY, ``ca`` into whatever makes a CLI trust one more CA."""

    def __init__(self, folder: Path) -> None:
        self.ca, context = _certificates(folder)
        self.steps: list[Step] = []
        self.requests: list[Request] = []  # those that asked for an answer
        self.strays: list[str] = []  # everything else a CLI wanted
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.model, self._server.context = self, context
        self.proxy = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()

    def script(self, *steps: Step) -> None:
        """Start over with these steps."""
        self.steps, self.requests, self.strays = list(steps), [], []

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def next(self, request: Request) -> Step:
        self.requests.append(request)
        if not self.steps:
            return Fail(400, "the script is over")
        return self.steps[0] if isinstance(self.steps[0], Fail) else self.steps.pop(0)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    model: FakeModel
    context: ssl.SSLContext

    def handle_error(self, request: object, client_address: object) -> None:
        """A CLI that is killed drops its connections. That is no news."""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _Server

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_CONNECT(self) -> None:
        self.send_response_only(200)
        self.end_headers()
        self.connection = self.server.context.wrap_socket(self.connection, server_side=True)
        self.rfile = self.connection.makefile("rb")
        self.wfile = self.connection.makefile("wb", 0)
        self.close_connection = False

    def do_GET(self) -> None:
        if self.path.endswith("/wham/accounts/check"):
            self._reply(200, "application/json", json.dumps(_ACCOUNTS).encode())
            return
        self.server.model.strays.append(self.path)
        # Codex tries a WebSocket first. 426 sends it straight to plain HTTPS.
        self._reply(426 if "Upgrade" in self.headers else 404, "application/json", b"{}")

    def do_POST(self) -> None:
        model = self.server.model
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        path = self.path.partition("?")[0]
        answer = next((a for end, a in _ANSWERS.items() if path.endswith(end)), None)
        headers = {name.lower(): value for name, value in self.headers.items()}
        request = Request(path, headers, json.loads(raw)) if answer else None
        if answer is None or request is None or not request.tools:
            model.strays.append(path)
            self._reply(404, "application/json", b"{}")
            return
        step = model.next(request)
        if isinstance(step, Fail):
            error = {"type": "invalid_request_error", "message": step.message}
            text = json.dumps({"type": "error", "error": error})
            self._reply(step.status, "application/json", text.encode())
        else:
            events = answer(step, request, len(model.requests))
            stream = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
            self._reply(200, "text/event-stream", stream.encode())

    def _reply(self, status: int, kind: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _messages(step: Say | Run | Write, request: Request, number: int) -> Iterator[dict[str, Any]]:
    """Anthropic's stream. Each answer costs 1000 tokens in and 100 out."""
    start: dict[str, Any] = {"type": "text", "text": ""}
    message: dict[str, Any] = {"id": f"msg_{number}", "type": "message", "role": "assistant"}
    if isinstance(step, Say):
        reason = "end_turn"
        delta = {"type": "text_delta", "text": step.text}
    else:
        if isinstance(step, Run):
            name, given = "Bash", {"command": step.command, "description": "do it"}
        else:
            name, given = "Write", {"file_path": step.path, "content": step.text}
        reason = "tool_use"
        start = {"type": "tool_use", "id": f"toolu_{number}", "name": name, "input": {}}
        delta = {"type": "input_json_delta", "partial_json": json.dumps(given)}
    message |= {"model": request.body["model"], "content": []}
    message |= {"stop_reason": None, "stop_sequence": None}
    message["usage"] = {"input_tokens": 1000, "output_tokens": 1}
    yield {"type": "message_start", "message": message}
    yield {"type": "content_block_start", "index": 0, "content_block": start}
    yield {"type": "content_block_delta", "index": 0, "delta": delta}
    yield {"type": "content_block_stop", "index": 0}
    ended = {"stop_reason": reason, "stop_sequence": None}
    yield {"type": "message_delta", "delta": ended, "usage": {"output_tokens": 100}}
    yield {"type": "message_stop"}


def _responses(step: Say | Run | Write, request: Request, number: int) -> Iterator[dict[str, Any]]:
    """OpenAI's stream. Most models get one tool: JavaScript, in which the others are functions."""
    if isinstance(step, Say):
        content = [{"type": "output_text", "text": step.text}]
        item = {"type": "message", "role": "assistant", "content": content}
    else:
        if isinstance(step, Run):
            name, given = "exec_command", json.dumps({"cmd": step.command})
        else:
            lines = "".join(f"+{line}\n" for line in step.text.splitlines())
            head = f"*** Begin Patch\n*** Add File: {step.path}\n"
            name, given = "apply_patch", f"{head}{lines}*** End Patch\n"
        if "exec" in request.tools:
            value = given if isinstance(step, Run) else json.dumps(given)
            name, given = "exec", f"text(await tools.{name}({value}));"
        item = {"type": "custom_tool_call", "name": name, "input": given}
        if name == "exec_command":
            item = {"type": "function_call", "name": name, "arguments": given}
        item["call_id"] = f"call_{number}"
    usage = {"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100}
    yield {"type": "response.created", "response": {"id": f"resp_{number}"}}
    yield {"type": "response.output_item.done", "output_index": 0, "item": item}
    yield {"type": "response.completed", "response": {"id": f"resp_{number}", "usage": usage}}


_ANSWERS = {"/messages": _messages, "/responses": _responses}


def _certificates(folder: Path) -> tuple[Path, ssl.SSLContext]:
    """A CA for one test run and a certificate for the hosts it plays."""
    folder.mkdir(parents=True, exist_ok=True)
    key = ("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes")
    names = ",".join(f"DNS:{name}" for name in _NAMES)
    (folder / "names").write_text(f"subjectAltName={names}\nbasicConstraints=CA:FALSE\n")
    for args in (
        ("req", "-x509", *key, "-keyout", "ca.key", "-out", "ca.pem", "-subj", "/CN=Test CA"),
        ("req", *key, "-keyout", "host.key", "-out", "host.csr", "-subj", f"/CN={HOST}"),
        ("x509", "-req", "-in", "host.csr", "-CA", "ca.pem", "-CAkey", "ca.key")
        + ("-CAcreateserial", "-extfile", "names", "-out", "host.pem"),
    ):
        subprocess.run(["openssl", *args], cwd=folder, check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "host.pem", folder / "host.key")
    return folder / "ca.pem", context
