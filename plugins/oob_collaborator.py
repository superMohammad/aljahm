"""Out-of-band collaborator: a listener that persists across tool calls so the agent can prove BLIND
and out-of-band findings (blind RCE, blind SSRF, out-of-band SQLi/XXE) and catch reverse-shell/callback
connections.

The listener binds every interface, so a target on the same host, the same network, or a remote/public
network can all reach it. The callback address advertised to the agent is chosen by callback_host(): the
ALJAHM_OOB_CALLBACK_HOST override when set (use it for a target behind NAT or on the internet, for example a
tunnel or a public IP you control), otherwise the host's auto-detected outbound IP, falling back to
127.0.0.1 only when detection fails. Each run gets an unguessable token; interactions and payloads are
stored bounded and truncated, and received data is NEVER executed. It runs in the harness process (outside
the sandbox). Each collaborator's listeners are registered with the job-resource registry, so the run
worker shuts them down when the job ends and the listening sockets and their threads do not leak across the
server process.
"""

import contextlib
import logging
import os
import secrets
import socket
import socketserver
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler

from aljahm import resources
from aljahm.catalog import Tool, ToolContext
from aljahm.jsontypes import JsonObject

log = logging.getLogger(__name__)

CALLBACK_HOST_ENV = "ALJAHM_OOB_CALLBACK_HOST"
BIND_HOST = "0.0.0.0"
MAX_INTERACTIONS = 500
MAX_BODY_BYTES = 4096
TOKEN_BYTES = 8


def outbound_ip() -> str:
    """Return the host's primary outbound IPv4 address. No packets are sent: the UDP socket only makes
    the kernel pick the route it would use to reach a public address. Raises OSError if no route exists."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))  # TEST-NET-1 (RFC 5737): unrouted, never actually contacted
        return str(probe.getsockname()[0])


def callback_host() -> str:
    """Choose the address a target should call back to: the explicit ALJAHM_OOB_CALLBACK_HOST override, else
    the auto-detected outbound IP, else loopback. The loopback fallback is the only fallback and it is
    logged so the choice is never silent."""
    override = os.environ.get(CALLBACK_HOST_ENV)
    if override:
        return override
    try:
        return outbound_ip()
    except OSError as error:
        log.warning(
            "OOB outbound IP detection failed; advertising loopback callback",
            extra={"override_env": CALLBACK_HOST_ENV, "reason": str(error)},
        )
        return "127.0.0.1"


@dataclass
class Interaction:
    kind: str
    at: float
    source: str
    detail: str


@dataclass
class Collaborator:
    token: str
    http_port: int
    tcp_port: int
    interactions: list[Interaction] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    servers: list[socketserver.BaseServer] = field(default_factory=list)

    def record(self, kind: str, source: str, detail: str) -> None:
        with self.lock:
            if len(self.interactions) < MAX_INTERACTIONS:
                self.interactions.append(Interaction(kind, time.time(), source, detail[:MAX_BODY_BYTES]))


_STATE: dict[str, Collaborator] = {}
_STATE_LOCK = threading.Lock()


class _ThreadingTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _http_handler(collaborator: Collaborator) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _hit(self, method: str) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(min(length, MAX_BODY_BYTES)).decode("utf-8", errors="replace") if length else ""
            collaborator.record("http", self.client_address[0], f"{method} {self.path} {body}".strip())
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"ok")

        def do_GET(self) -> None:
            self._hit("GET")

        def do_POST(self) -> None:
            self._hit("POST")

        def log_message(self, *_: object) -> None:
            return

    return Handler


def _tcp_handler(collaborator: Collaborator) -> type[socketserver.BaseRequestHandler]:
    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            data = self.request.recv(MAX_BODY_BYTES)
            collaborator.record("tcp", self.client_address[0], data.decode("utf-8", errors="replace"))

    return Handler


def _start_server(port: int, handler: type[socketserver.BaseRequestHandler]) -> _ThreadingTCPServer:
    server = _ThreadingTCPServer((BIND_HOST, port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _close(token: str) -> None:
    with _STATE_LOCK:
        collaborator = _STATE.pop(token, None)
    if collaborator is None:
        return
    for server in collaborator.servers:
        # shutdown() must run off the serving thread, which it does here (the run worker or atexit).
        with contextlib.suppress(Exception):
            server.shutdown()
            server.server_close()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((BIND_HOST, 0))
        return int(probe.getsockname()[1])


def _register(arguments: JsonObject, context: ToolContext) -> str:
    token = secrets.token_hex(TOKEN_BYTES)
    collaborator = Collaborator(token=token, http_port=_free_port(), tcp_port=_free_port())
    collaborator.servers = [
        _start_server(collaborator.http_port, _http_handler(collaborator)),
        _start_server(collaborator.tcp_port, _tcp_handler(collaborator)),
    ]
    with _STATE_LOCK:
        _STATE[token] = collaborator
    resources.register(str(context.workspace.root.resolve()), lambda: _close(token))
    time.sleep(0.2)
    host = callback_host()
    return (
        f"Collaborator ready. token={token}\n"
        f"HTTP callback: http://{host}:{collaborator.http_port}/{token}\n"
        f"TCP catcher:   {host} port {collaborator.tcp_port} (e.g. bash -c 'echo {token} > /dev/tcp/{host}/{collaborator.tcp_port}')\n"
        f"Put the token in a blind payload (URL, reverse shell, out-of-band request), then call oob_poll with it to prove the interaction.\n"
        f"The listener accepts connections on every interface; {host} is the address the target should reach. "
        f"Set {CALLBACK_HOST_ENV} to override it (for example a tunnel or public IP for a remote target). "
        f"No DNS listener; use the HTTP/TCP endpoints above."
    )


def _poll(arguments: JsonObject, context: ToolContext) -> str:
    token = str(arguments["token"])
    with _STATE_LOCK:
        collaborator = _STATE.get(token)
    if collaborator is None:
        return f"No collaborator for token {token!r}. Call oob_register first (a token does not survive a new job)."
    with collaborator.lock:
        hits = list(collaborator.interactions)
    if not hits:
        return "No interactions yet. If you just sent the payload, wait a moment and poll again."
    lines = [f"{len(hits)} interaction(s) for token {token}:"]
    lines += [f"  [{hit.kind}] from {hit.source} at {time.strftime('%H:%M:%S', time.localtime(hit.at))}: {hit.detail}" for hit in hits]
    return "\n".join(lines)


TOOLS: tuple[Tool, ...] = (
    Tool(
        name="oob_register",
        title="Register OOB collaborator",
        description=(
            "Start an out-of-band listener and get a unique token with HTTP and TCP callback endpoints "
            "reachable by the target (local, same-network or remote). Use for BLIND or out-of-band findings "
            "(blind RCE/SSRF, out-of-band SQLi/XXE) and to catch reverse shells: embed the token/endpoint in "
            "a payload, then poll with oob_poll to prove the interaction."
        ),
        parameters={"type": "object", "additionalProperties": False, "properties": {}},
        run=_register,
    ),
    Tool(
        name="oob_poll",
        title="Poll OOB collaborator",
        description="Return the out-of-band interactions (HTTP/TCP hits) received for a token from oob_register.",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["token"],
            "properties": {"token": {"type": "string", "description": "The token returned by oob_register"}},
        },
        run=_poll,
    ),
)
