"""Relay: runs on a server with a good connection to the model provider."""
import http.client
import json
import socketserver
import ssl
import threading
import time
import zlib
from collections import OrderedDict
from urllib.parse import urlsplit

from .wire import FORWARD, canon, decode_request, frame, packer, recv, request_sid, send, split_text

KEEP = 8          # accepted requests remembered per session
JOB_TTL = 600     # seconds a finished answer stays available for resume


class Job:
    def __init__(self):
        self.events = []
        self.cv = threading.Condition()
        self.done = False
        self.finished_at = None

    def put(self, kind, payload=b""):
        with self.cv:
            self.events.append(frame(kind, payload))
            self.cv.notify_all()

    def finish(self):
        with self.cv:
            self.done = True
            self.finished_at = time.time()
            self.cv.notify_all()


class Relay:
    def __init__(self, upstream, flush=0.05):
        self.upstream = urlsplit(upstream)
        self.flush = flush
        self.lock = threading.Lock()
        self.sessions = {}
        self.jobs = {}

    def start_job(self, head, entry):
        with self.lock:
            now = time.time()
            for rid in [r for r, j in self.jobs.items()
                        if j.finished_at and now - j.finished_at > JOB_TTL]:
                del self.jobs[rid]
            store = self.sessions.setdefault(head["sid"], OrderedDict())
            store[entry["rid"]] = entry
            while len(store) > KEEP:
                store.popitem(last=False)
            job = self.jobs.get(entry["rid"])
            if job is None:
                job = self.jobs[entry["rid"]] = Job()
                threading.Thread(target=self.work, args=(job, head["path"], entry),
                                 daemon=True).start()
            return job

    def work(self, job, path, entry):
        """Call the provider. This thread does not depend on the client connection,
        so the answer keeps arriving here while the client link is down."""
        terminal = False
        try:
            body = dict(entry["params"], messages=entry["messages"])
            u = self.upstream
            cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
            conn = cls(u.netloc, timeout=600)
            headers = {"Content-Type": "application/json"}
            headers.update((k, v) for k, v in entry["headers"].items() if k in FORWARD)
            conn.request("POST", u.path.rstrip("/") + path, json.dumps(body).encode(), headers)
            resp = conn.getresponse()
            if resp.status != 200 or not body.get("stream"):
                text = resp.read().decode("utf-8", "replace")
                job.put(b"R", zlib.compress(canon({"status": resp.status, "body": text}), 9))
                terminal = True
                return
            head = last_shape = name = None
            pack = packer()
            for line in resp:
                line = line.strip()
                if line.startswith(b"event:"):       # Anthropic names each event
                    name = line[6:].strip().decode()
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    job.put(b"E")
                    terminal = True
                    break
                chunk = json.loads(data)
                if head is None:     # only OpenAI chunks repeat their top fields
                    head = {k: v for k, v in chunk.items()
                            if k not in ("choices", "usage")} if "choices" in chunk else {}
                    if head:
                        job.put(b"H", canon(head))
                rest = {k: v for k, v in chunk.items() if k not in head or head[k] != v}
                missing = [k for k in head if k not in chunk]
                if missing:
                    rest["-"] = missing
                if name:
                    rest["@"], name = name, None
                shape, text = split_text(rest)
                if shape is not None and shape == last_shape:
                    job.put(b"T", text.encode())      # same shape as before: text only
                else:
                    job.put(b"J", pack(canon(rest)))
                    last_shape = shape or last_shape
                if not head and chunk.get("type") in ("message_stop", "error"):
                    job.put(b"E", b"-")               # Anthropic ends without [DONE]
                    terminal = True
                    break
        except Exception as e:  # report every upstream failure to the client
            job.put(b"X", canon({"error": "upstream: %s" % e}))
            terminal = True
        finally:
            if not terminal:
                job.put(b"X", canon({"error": "upstream closed the stream early"}))
            job.finish()

    def serve(self, sock, job, n):
        while True:
            with job.cv:
                while len(job.events) <= n and not job.done:
                    job.cv.wait(30)
            if self.flush:
                time.sleep(self.flush)   # collect several pieces into one write
            with job.cv:
                batch = job.events[n:]
                done = job.done
            if batch:
                sock.sendall(b"".join(batch))
                n += len(batch)
            elif done:
                return


def make_handler(relay):
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                while True:
                    kind, payload = recv(self.rfile)
                    if kind == b"Q":
                        with relay.lock:
                            store = dict(relay.sessions.get(request_sid(payload), {}))
                        head, entry = decode_request(payload, store)
                        if entry is None:
                            send(self.request, b"M")
                            continue
                        job = relay.start_job(head, entry)
                        send(self.request, b"A")
                        return relay.serve(self.request, job, 0)
                    if kind == b"S":
                        want = json.loads(payload)
                        with relay.lock:
                            job = relay.jobs.get(want["rid"])
                        if job is None:
                            send(self.request, b"U")
                            continue
                        return relay.serve(self.request, job, want["n"])
                    return
            except (OSError, ConnectionError, ValueError, KeyError, zlib.error):
                return
    return Handler


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def make_server(host, port, upstream, flush=0.05, cert=None, key=None):
    server = Server((host, port), make_handler(Relay(upstream, flush)))
    if cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
    return server
