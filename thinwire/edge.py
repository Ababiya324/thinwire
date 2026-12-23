"""Edge: runs on the user's device and looks like the provider's API on localhost.
It accepts the OpenAI chat completions format and the Anthropic Messages format."""
import json
import os
import socket
import ssl
import threading
import time
import zlib
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .wire import FORWARD, canon, encode_request, fill_text, rebuild, recv, send, split_text, unpacker

KEEP = 8


class Edge:
    def __init__(self, relay_host, relay_port, tls=False, cafile=None, patience=120):
        self.addr = (relay_host, relay_port)
        self.ctx = ssl.create_default_context(cafile=cafile) if tls else None
        self.patience = patience          # seconds without progress before giving up
        self.sid = os.urandom(6).hex()
        self.history = OrderedDict()
        self.lock = threading.Lock()

    def connect(self):
        s = socket.create_connection(self.addr, timeout=120)
        if self.ctx:
            s = self.ctx.wrap_socket(s, server_hostname=self.addr[0])
        return s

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

    def call(self, path, body, headers):
        """Yield (kind, payload) events for one request. Reconnects and resumes on its own."""
        rid = os.urandom(6).hex()
        messages = body["messages"]
        params = {k: v for k, v in body.items() if k != "messages"}
        entry = {"rid": rid, "params": params, "messages": messages, "headers": headers}
        use_base, sent, n, delay = True, False, 0, 0.2
        deadline = time.time() + self.patience

        def request_frame():
            base = self.pick_base(messages) if use_base else None
            return encode_request(rid, self.sid, path, params, messages, headers, base)

        while True:
            sock = None
            try:
                sock = self.connect()
                f = sock.makefile("rb")
                if sent:
                    send(sock, b"S", canon({"rid": rid, "n": n}))
                else:
                    send(sock, b"Q", request_frame())
                    sent = True
                while True:
                    kind, payload = recv(f)
                    if kind == b"M":            # relay does not know our base: send in full
                        use_base = False
                        send(sock, b"Q", request_frame())
                    elif kind == b"U":          # relay never got the request: send it again
                        send(sock, b"Q", request_frame())
                    elif kind == b"A":
                        with self.lock:
                            self.history[rid] = entry
                            while len(self.history) > KEEP:
                                self.history.popitem(last=False)
                    else:
                        n += 1
                        delay = 0.2
                        deadline = time.time() + self.patience
                        yield kind, payload
                        if kind in (b"E", b"X", b"R"):
                            return
            except (OSError, ConnectionError):
                if time.time() > deadline:
                    yield b"X", canon({"error": "thinwire: relay unreachable"})
                    return
                time.sleep(delay)
                delay = min(delay * 2, 5)
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass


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
                return self.reply(400, '{"error":"thinwire supports requests with a messages list only"}')
            head, shape, started, unpack = {}, None, False, unpacker()
            headers = {k: ",".join(self.headers.get_all(k)) for k in FORWARD if k in self.headers}
            anthropic = self.path.split("?")[0].endswith("/messages")

            def event(obj):
                name = obj.pop("@", None)       # the SSE event name, if the provider sent one
                if name:
                    self.wfile.write(b"event: " + name.encode() + b"\n")
                self.wfile.write(b"data: " + json.dumps(obj, separators=(",", ":")).encode() + b"\n\n")
                self.wfile.flush()

            def failure(payload):
                """An error from thinwire itself, in the format of the provider."""
                d = json.loads(payload)
                if anthropic:
                    d = {"@": "error", "type": "error",
                         "error": {"type": "api_error", "message": d["error"]}}
                return d

            try:
                for kind, payload in edge.call(self.path, body, headers):
                    if kind == b"R":
                        d = json.loads(zlib.decompress(payload))
                        return self.reply(d["status"], d["body"])
                    if kind == b"X" and not started:
                        d = failure(payload)
                        d.pop("@", None)
                        return self.reply(502, json.dumps(d))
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
                        rest = json.loads(unpack(payload))
                        shape = split_text(rest)[0] or shape
                        event(rebuild(head, rest))
                    elif kind == b"X":
                        event(failure(payload))
                    elif kind == b"E" and not payload:
                        self.wfile.write(b"data: [DONE]\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True


def make_server(host, port, relay_host, relay_port, tls=False, cafile=None, patience=120):
    return Server((host, port), make_handler(Edge(relay_host, relay_port, tls, cafile, patience)))
