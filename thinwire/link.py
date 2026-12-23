"""The edge side of the link: one long-lived connection to the relay, shared by all requests.

Frames of different requests travel on the same connection. Each request has a
stream number. A `C` frame names the stream of the frames that follow it, so a
frame carries no stream number of its own. A session with one request at a time
uses stream 0 only and never sends a `C` frame.
"""
import queue
import socket
import threading
import time

from .wire import frame, recv, unvarint, varint


# With TLS the first write on a new connection goes out alone, before the reader
# thread starts. Later writes wait until the first frame has come back. Right after
# the handshake the server sends a session ticket. OpenSSL handles it inside a read
# call, and a write from another thread at that moment can stall or break the
# connection (seen with Python 3.13 and OpenSSL 3.5). The relay answers the first
# frame at once, so this wait is one round trip at most.
FIRST_ANSWER = 30       # seconds to wait for that first frame


class Stream:
    def __init__(self, sid):
        self.sid = sid
        self.q = queue.Queue()      # (connection number, kind, payload); kind None: link down
        self.gen = 0                # last connection this stream wrote on


class _Conn:
    def __init__(self, sock, gen, tls):
        self.sock = sock
        self.gen = gen
        self.out = 0                # stream of the last frame written
        self.ticket = False         # True when the TLS session of this connection is saved
        self.fresh = True           # nothing written yet
        self.ready = threading.Event()      # set when later writes may go out
        if not tls:
            self.ready.set()


class Link:
    def __init__(self, addr, ctx=None, keepalive=45, idle_close=300, dead_after=120):
        self.addr = addr
        self.ctx = ctx
        self.keepalive = keepalive      # seconds of silence before a ping
        self.idle_close = idle_close    # seconds with no request before the connection is closed
        self.dead_after = dead_after    # seconds a ping may stay without any answer
        self.lock = threading.Lock()    # guards the fields below
        self.wlock = threading.Lock()   # one writer at a time on the socket
        self.clock = threading.Lock()   # one connection attempt at a time
        self.conn = None
        self.gen = 0
        self.streams = {}
        self.retired = set()            # stream numbers that must wait for the next connection
        self.session = None             # TLS session, reused so a reconnect is a short handshake
        self.delay = 0                  # seconds to wait before the next connection attempt
        self.next_try = 0
        self.last_rx = self.last_ping = self.idle_since = 0
        self.ping_at = None
        self.stats = {"connections": 0, "resumed_handshakes": 0}

    # ---- streams

    def open(self):
        with self.lock:
            sid = 0
            while sid in self.streams or sid in self.retired:
                sid += 1
            st = self.streams[sid] = Stream(sid)
            return st

    def close(self, st, clean):
        """Give the stream number back. `clean` means the relay sent the last frame of
        the answer. If not, the relay may still send frames for this number, so the
        number is not used again on this connection and the relay is told to stop."""
        with self.lock:
            self.streams.pop(st.sid, None)
            self.idle_since = time.time()
            c = self.conn
            used = not clean and c is not None and st.gen == c.gen   # frames may still come
            if used:
                self.retired.add(st.sid)
        if used:
            try:
                self.send(st, c.gen, b"K")
            except OSError:
                pass

    # ---- connection

    def ensure(self):
        """Return the number of the live connection. Open one if there is none."""
        with self.clock:
            with self.lock:
                if self.conn is not None:
                    return self.conn.gen
                if time.time() < self.next_try:
                    raise ConnectionError("waiting before the next connection attempt")
                session = self.session
            try:
                sock = socket.create_connection(self.addr, timeout=30)
                if self.ctx:
                    sock = self.ctx.wrap_socket(sock, server_hostname=self.addr[0], session=session)
                sock.settimeout(None)
            except OSError:
                with self.lock:
                    self._back_off()
                raise
            with self.lock:
                self.gen += 1
                c = self.conn = _Conn(sock, self.gen, self.ctx is not None)
                self.retired.clear()
                self.last_rx = self.last_ping = self.idle_since = time.time()
                self.ping_at = None
                self.stats["connections"] += 1
                self.stats["resumed_handshakes"] += bool(getattr(sock, "session_reused", False))
            return c.gen

    def _keep_session(self, c):
        """Save the TLS session once it has a ticket. The ticket comes after the handshake."""
        if self.ctx and not c.ticket:
            try:
                s = c.sock.session
                if s is not None and s.has_ticket:
                    self.session, c.ticket = s, True
            except (OSError, ValueError, AttributeError):
                pass

    def _back_off(self):
        """Wait longer after each failure in a row: 0, 0.2, 0.4 ... 5 seconds.
        A connection that delivered a frame sets the wait back to 0. Caller holds the lock."""
        self.next_try = time.time() + self.delay
        self.delay = min(max(self.delay * 2, 0.2), 5)

    def pause(self):
        """Sleep until the next connection attempt is allowed."""
        with self.lock:
            wait = self.next_try - time.time()
        time.sleep(max(wait, 0.02))

    def drop(self, gen, back_off=True):
        """Close connection `gen` and tell every open stream. Does nothing if it is gone already."""
        with self.lock:
            c = self.conn
            if c is None or c.gen != gen:
                return
            self.conn = None
            c.ready.set()               # wake writers that wait, their write then fails
            self._keep_session(c)
            if back_off:
                self._back_off()
            for st in self.streams.values():
                st.q.put((gen, None, None))
        for close in (lambda: c.sock.shutdown(socket.SHUT_RDWR), c.sock.close):
            try:
                close()
            except OSError:
                pass

    # ---- frames

    def send(self, st, gen, kind, payload=b""):
        with self.wlock:
            with self.lock:
                c = self.conn
            if c is None or c.gen != gen:
                raise ConnectionError("link down")
            data = frame(kind, payload)
            if c.out != st.sid:
                data = frame(b"C", varint(st.sid)) + data
                c.out = st.sid
            try:
                if c.fresh:
                    c.sock.sendall(data)    # one write, so TLS makes one record
                    c.fresh = False
                    threading.Thread(target=self._read, args=(c,), daemon=True).start()
                    if self.keepalive:
                        threading.Thread(target=self._watch, args=(c,), daemon=True).start()
                else:
                    if not c.ready.wait(FIRST_ANSWER):
                        raise ConnectionError("no answer to the first frame")
                    c.sock.sendall(data)
            except OSError:
                self.drop(gen)
                raise
            st.gen = gen

    def recv(self, st, gen, timeout):
        """Next frame of this stream on connection `gen`."""
        while True:
            try:
                g, kind, payload = st.q.get(timeout=max(timeout, 0.01))
            except queue.Empty:
                raise ConnectionError("no answer")
            if g != gen:
                continue                    # left over from an older connection
            if kind is None:
                raise ConnectionError("link down")
            return kind, payload

    def _read(self, c):
        cur = 0
        try:
            f = c.sock.makefile("rb")
            while True:
                kind, payload = recv(f)
                with self.lock:
                    self.last_rx = time.time()
                    self.ping_at = None
                    self.delay = 0
                    st = self.streams.get(cur)
                    self._keep_session(c)
                c.ready.set()
                if kind == b"C":
                    cur = unvarint(payload)
                elif kind != b"P" and st is not None:
                    st.q.put((c.gen, kind, payload))
        except (OSError, ConnectionError, ValueError):
            pass
        self.drop(c.gen)

    def _watch(self, c):
        """Keep the connection alive with pings, close it when it is idle or dead."""
        tick = min(x for x in (self.keepalive, self.idle_close, self.dead_after) if x) / 4
        while True:
            time.sleep(tick)
            now = time.time()
            with self.lock:
                if self.conn is not c:
                    return
                idle = (self.idle_close and not self.streams
                        and now - self.idle_since >= self.idle_close)
                dead = self.ping_at is not None and now - self.ping_at >= self.dead_after
                due = now - max(self.last_rx, self.last_ping) >= self.keepalive
            if idle or dead:
                return self.drop(c.gen, back_off=False)
            if due and c.ready.is_set() and self.wlock.acquire(False):   # a writer at work is traffic too
                try:
                    c.sock.sendall(frame(b"P"))
                except OSError:
                    return self.drop(c.gen)
                finally:
                    self.wlock.release()
                with self.lock:
                    self.last_ping = now
                    if self.ping_at is None:
                        self.ping_at = now
