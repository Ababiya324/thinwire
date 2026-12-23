"""Edge: runs on the user's device and looks like an OpenAI-compatible API on localhost."""
import json
import os
import ssl
import threading
import time
import zlib
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .link import Link
from .wire import canon, encode_request, fill_text, rebuild, split_text

KEEP = 8


class Edge:
    def __init__(self, relay_host, relay_port, tls=False, cafile=None, patience=120,
                 keepalive=45, idle_close=300, small_handshake=False):
        ctx = ssl.create_default_context(cafile=cafile) if tls else None
        if ctx and hasattr(ssl, "OP_IGNORE_UNEXPECTED_EOF"):
            # A link that ends with no TLS goodbye is normal here. Without this option
            # OpenSSL then marks the session as not reusable, and every reconnect pays a
            # full handshake. A cut-off answer is still noticed: every frame has a length
            # and every answer has an end frame.
            ctx.options |= ssl.OP_IGNORE_UNEXPECTED_EOF
        if ctx and small_handshake:
            # Offer the X25519 key exchange only. Newer OpenSSL versions also offer a
            # post-quantum key by default. That key adds about 2 KB to every handshake.
            ctx.set_ecdh_curve("X25519")
        self.link = Link((relay_host, relay_port), ctx, keepalive, idle_close)
        self.patience = patience          # seconds without progress before giving up
        self.sid = os.urandom(6).hex()
        self.history = OrderedDict()
        self.lock = threading.Lock()

    def pick_base(self, messages):
        """Choose the remembered request that shares the longest prefix with this one."""
        best, best_len = None, 0
        with self.lock:
            for entry in self.history.values():
                old, p = entry["messages"], 0
                while p < min(len(old), len(messages)) and old[p] == messages[p]:
                    p += 1
                if p > best_len:
                    best, best_len = entry, p
        return best

    def accepted(self, entry):
        """Remember a request that the relay has, as a possible base for later requests."""
        with self.lock:
            if entry["rid"] not in self.history:
                self.history[entry["rid"]] = entry
                while len(self.history) > KEEP:
                    self.history.popitem(last=False)

    def call(self, path, body, auth):
        """Yield (kind, payload) events for one request. Resumes on its own after the
        link drops. All calls share one connection to the relay."""
        rid = os.urandom(6).hex()
        messages = body["messages"]
        params = {k: v for k, v in body.items() if k != "messages"}
        entry = {"rid": rid, "params": params, "messages": messages, "auth": auth}
        use_base, sent, n, clean = True, False, 0, False
        deadline = time.time() + self.patience
        link, st = self.link, self.link.open()

        def request_frame():
            base = self.pick_base(messages) if use_base else None
            return encode_request(rid, self.sid, path, params, messages, auth, base)

        try:
            while True:
                try:
                    gen = link.ensure()
                    if sent:
                        link.send(st, gen, b"S", canon({"rid": rid, "n": n}))
                    else:
                        link.send(st, gen, b"Q", request_frame())
                        sent = True
                    while True:
                        kind, payload = link.recv(st, gen, deadline - time.time())
                        if kind == b"M":            # relay does not know our base: send in full
                            use_base = False
                            link.send(st, gen, b"Q", request_frame())
                        elif kind == b"U":          # relay never got the request: send it again
                            link.send(st, gen, b"Q", request_frame())
                        elif kind == b"A":
                            self.accepted(entry)
                        else:
                            if n == 0:      # the `A` frame can be lost in a cut. An answer
                                self.accepted(entry)    # frame also shows the relay has the request.
                            n += 1
                            deadline = time.time() + self.patience
                            clean = kind in (b"E", b"X", b"R")
                            yield kind, payload
                            if clean:
                                return
                except (OSError, ConnectionError):
                    if time.time() > deadline:
                        yield b"X", canon({"error": "thinwire: relay unreachable"})
                        return
                    link.pause()
        finally:
            link.close(st, clean)


def make_handler(edge):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, text):
            data = text.encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            try:
                body = json.loads(raw)
                if not isinstance(body.get("messages"), list):
                    raise ValueError
            except ValueError:
                return self.reply(400, '{"error":"thinwire supports chat completion requests only"}')
            head, shape, started = {}, None, False

            def event(obj):
                self.wfile.write(b"data: " + json.dumps(obj, separators=(",", ":")).encode() + b"\n\n")
                self.wfile.flush()

            try:
                for kind, payload in edge.call(self.path, body, self.headers.get("Authorization")):
                    if kind == b"R":
                        d = json.loads(zlib.decompress(payload))
                        return self.reply(d["status"], d["body"])
                    if kind == b"X" and not started:
                        return self.reply(502, payload.decode())
                    if not started:
                        started = True
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                    if kind == b"H":
                        head = json.loads(payload)
                    elif kind == b"T":
                        event(rebuild(head, fill_text(shape, payload.decode())))
                    elif kind == b"J":
                        rest = json.loads(payload)
                        shape = split_text(rest)[0]
                        event(rebuild(head, rest))
                    elif kind == b"X":
                        event(json.loads(payload))
                    elif kind == b"E":
                        self.wfile.write(b"data: [DONE]\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True


def make_server(host, port, relay_host, relay_port, tls=False, cafile=None, patience=120, **link_options):
    """link_options: keepalive, idle_close, small_handshake (see Edge)."""
    edge = Edge(relay_host, relay_port, tls, cafile, patience, **link_options)
    server = Server((host, port), make_handler(edge))
    server.edge = edge
    return server
