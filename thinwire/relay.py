"""Relay: runs on a server with a good connection to the model provider."""
import http.client
import json
import socket
import socketserver
import ssl
import threading
import time
import zlib
from collections import OrderedDict
from urllib.parse import urlsplit

from .wire import (FORWARD, canon, decode_request, frame, packer, recv, request_sid, split_text,
                   unvarint, varint)

KEEP = 32         # accepted requests remembered per session (two per conversation in parallel)
JOB_TTL = 600     # seconds a finished answer stays available for resume
FIRST_WAIT = 0.25     # seconds the `A` frame waits for the first events, to share one write with them
RESUME_WRITE = 128    # bytes in the first write after a resume, each later write may be twice as big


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

    def serve(self, conn, sid, token, job, n, first=b"", limit=0):
        """Send the events of `job` from number `n` on stream `sid` of one connection.
        `first` is a frame to send together with the first events (the `A` frame).
        It goes out after FIRST_WAIT seconds at the latest, so the edge always gets a
        quick answer to a `Q` or `S` frame.

        `limit` is the most bytes to put in one write, 0 for no limit. A resume starts
        with small writes that double each time. With TLS one write is one record, and
        a record that is cut in the middle is lost as a whole. After a drop the link is
        likely bad, so small records make sure some events get through before the next cut.
        """
        try:
            while conn.live(sid, token):
                with job.cv:
                    if len(job.events) <= n and not job.done:
                        job.cv.wait(FIRST_WAIT if first else 30)
                if self.flush:
                    time.sleep(self.flush)   # collect several pieces into one write
                with job.cv:
                    batch = job.events[n:]
                    done = job.done
                while batch or first:
                    take, size = 1, len(batch[0]) if batch else 0
                    while take < len(batch) and (not limit or size + len(batch[take]) <= limit):
                        size += len(batch[take])
                        take += 1
                    if not conn.write(sid, token, first + b"".join(batch[:take])):
                        return
                    n += min(take, len(batch))
                    batch = batch[take:]
                    first = b""
                    limit *= 2
                if done and n >= len(job.events):
                    return
        finally:
            conn.end(sid, token)


class Conn:
    """One connection from an edge. The frames of many requests share it.

    Each request in flight has a stream number. A `C` frame names the stream of the
    frames that follow. Every stream has its own sender thread. The write lock keeps
    the frames of different streams whole.
    """

    def __init__(self, sock):
        self.sock = sock
        self.wlock = threading.Lock()
        self.out = 0            # stream of the last frame written
        self.streams = {}       # stream number -> token of the thread that serves it
        self.closed = False

    def start(self, relay, sid, job, n, first=b"", limit=0):
        token = object()
        with self.wlock:
            self.streams[sid] = token      # a thread that served this number before stops
        threading.Thread(target=relay.serve, args=(self, sid, token, job, n, first, limit),
                         daemon=True).start()

    def live(self, sid, token):
        with self.wlock:
            return not self.closed and self.streams.get(sid) is token

    def end(self, sid, token=None):
        with self.wlock:
            if token is None or self.streams.get(sid) is token:
                self.streams.pop(sid, None)

    def write(self, sid, token, data):
        """Write whole frames in one call. sid None: frames that belong to no stream.
        Returns False when the connection is gone or the stream has a new owner."""
        with self.wlock:
            if self.closed or (token is not None and self.streams.get(sid) is not token):
                return False
            if sid is not None and sid != self.out:
                data = frame(b"C", varint(sid)) + data
                self.out = sid
            try:
                self.sock.sendall(data)
                return True
            except OSError:
                self.closed = True
                return False

    def close(self):
        with self.wlock:
            self.closed = True
            self.streams.clear()


def make_handler(relay):
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            sock = self.request
            conn, cur = Conn(sock), 0
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                if hasattr(socket, "TCP_KEEPIDLE"):     # find a vanished edge after 5 minutes
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 300)
                if isinstance(sock, ssl.SSLSocket):     # handshake here, not in the accept loop
                    sock.settimeout(30)
                    sock.do_handshake()
                    sock.settimeout(None)
                while True:
                    kind, payload = recv(self.rfile)
                    if kind == b"C":
                        cur = unvarint(payload)
                    elif kind == b"P":
                        conn.write(None, None, frame(b"P"))
                    elif kind == b"K":                  # the edge gave up this stream
                        conn.end(cur)
                    elif kind == b"Q":
                        with relay.lock:
                            store = dict(relay.sessions.get(request_sid(payload), {}))
                        head, entry = decode_request(payload, store)
                        if entry is None:
                            conn.end(cur)
                            conn.write(cur, None, frame(b"M"))
                            continue
                        job = relay.start_job(head, entry)
                        conn.start(relay, cur, job, 0, frame(b"A"))
                    elif kind == b"S":
                        want = json.loads(payload)
                        with relay.lock:
                            job = relay.jobs.get(want["rid"])
                        if job is None:
                            conn.end(cur)
                            conn.write(cur, None, frame(b"U"))
                            continue
                        conn.start(relay, cur, job, want["n"], frame(b"A"), RESUME_WRITE)
                    else:
                        return
            except (OSError, ConnectionError, ValueError, KeyError, zlib.error):
                return
            finally:
                conn.close()
    return Handler


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def server_context(cert, key):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    ctx.num_tickets = 1     # one session ticket is enough for the edge, a second one costs bytes
    return ctx


def make_server(host, port, upstream, flush=0.05, cert=None, key=None):
    server = Server((host, port), make_handler(Relay(upstream, flush)))
    if cert:
        server.socket = server_context(cert, key).wrap_socket(
            server.socket, server_side=True, do_handshake_on_connect=False)
    return server
