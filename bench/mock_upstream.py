"""A fake provider. It streams chunks in the OpenAI chat completion format,
or Anthropic Messages events when the request path is /v1/messages."""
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
        self.seen = {}      # headers of the last request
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
        self.server.seen = dict(self.headers.items())
        if self.path.startswith("/v1/messages"):
            return self.anthropic(body)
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

    def anthropic(self, body):
        """Answer like the Anthropic Messages API: a text block, then a tool call."""
        if not self.headers.get("x-api-key") or not self.headers.get("anthropic-version"):
            return self.send_json(401, {"type": "error", "error": {
                "type": "authentication_error", "message": "x-api-key and anthropic-version are required"}})
        with self.server.glock:
            self.server.gens += 1
        seed = hashlib.sha256(json.dumps(body["messages"], sort_keys=True).encode()).hexdigest()
        rng = random.Random(seed)
        words = [" " + rng.choice(WORDS) for _ in range(self.server.tokens)]
        tool = {"type": "tool_use", "id": "toolu_01" + seed[:22], "name": "read_file"}
        arg = '{"path": "src/mod_%d/file_%d.py", "limit": %d}' % (
            rng.randint(1, 40), rng.randint(1, 400), rng.randint(1, 90))
        message = {"id": "msg_01" + seed[22:46], "type": "message", "role": "assistant", "content": [],
                   "model": "claude-sonnet-4-5-20250929", "stop_reason": None, "stop_sequence": None,
                   "usage": {"input_tokens": len(json.dumps(body)) // 4, "output_tokens": 1}}
        usage = {"output_tokens": self.server.tokens + 24}
        if not body.get("stream"):
            message.update(stop_reason="tool_use", usage=dict(message["usage"], **usage), content=[
                {"type": "text", "text": "".join(words)}, dict(tool, input=json.loads(arg))])
            return self.send_json(200, message)

        def event(name, **fields):
            data = json.dumps(dict(type=name, **fields), separators=(",", ":"))
            self.wfile.write(("event: %s\ndata: %s\n\n" % (name, data)).encode())

        def block(index, start, kind, key, pieces):
            event("content_block_start", index=index, content_block=start)
            for i, piece in enumerate(pieces):
                if index == 0 and i == 1:
                    event("ping")
                event("content_block_delta", index=index, delta={"type": kind, key: piece})
                self.wfile.flush()
                time.sleep(0.001)
            event("content_block_stop", index=index)

        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            event("message_start", message=message)
            block(0, {"type": "text", "text": ""}, "text_delta", "text", words)
            block(1, dict(tool, input={}), "input_json_delta", "partial_json",
                  [""] + [arg[i:i + 9] for i in range(0, len(arg), 9)])
            event("message_delta", delta={"stop_reason": "tool_use", "stop_sequence": None}, usage=usage)
            event("message_stop")
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
