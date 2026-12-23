"""A fake provider that streams chunks in the OpenAI chat completion format."""
import hashlib
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WORDS = ("the of and to in is that for it as with was on be by this are or from at which "
         "request server client returns value file error check update state config module "
         "function handler cache index query result token buffer thread lock retry").split()


class Mock(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, tokens=120, style="openai", tls_ctx=None):
        self.style = style
        self.tls_ctx = tls_ctx
        self.gens = 0
        self.tokens = tokens
        self.glock = threading.Lock()
        super().__init__(("127.0.0.1", 0), Handler)

    def get_request(self):
        sock, addr = super().get_request()
        if self.tls_ctx:    # the handshake runs later, in the thread of this connection
            sock = self.tls_ctx.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
        return sock, addr


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        try:   # a cut link can deliver half a request
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        except (TypeError, ValueError, OSError):
            return
        with self.server.glock:
            self.server.gens += 1
        seed = hashlib.sha256(json.dumps(body["messages"], sort_keys=True).encode()).hexdigest()
        rng = random.Random(seed)
        base = {"id": "chatcmpl-" + seed[:29], "object": "chat.completion.chunk",
                "created": 1766500000, "model": "gpt-4o-mini-2024-07-18",
                "service_tier": "default", "system_fingerprint": "fp_" + seed[30:40]}

        router = self.server.style == "openrouter"
        if router:      # OpenRouter adds fields and repeats the role in every chunk
            base["provider"] = "OpenAI"

        def chunk(delta, finish=None):
            choice = {"index": 0, "delta": delta, "logprobs": None, "finish_reason": finish}
            if router:
                choice["delta"] = dict({"role": "assistant"}, **delta)
                choice["native_finish_reason"] = finish
            c = dict(base, choices=[choice])
            return b"data: " + json.dumps(c, separators=(",", ":")).encode() + b"\n\n"

        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if router:
                self.wfile.write(b": OPENROUTER PROCESSING\n\n")
                first = dict(base, choices=[], prompt_filter_results=[{"prompt_index": 0}])
                self.wfile.write(b"data: " + json.dumps(first).encode() + b"\n\n")
            self.wfile.write(chunk({"role": "assistant", "content": "", "refusal": None}))
            for _ in range(self.server.tokens):
                self.wfile.write(chunk({"content": " " + rng.choice(WORDS)}))
                self.wfile.flush()
                time.sleep(0.001)
            self.wfile.write(chunk({}, "stop"))
            self.wfile.write(b"data: [DONE]\n\n")
        except (BrokenPipeError, ConnectionResetError):
            pass
