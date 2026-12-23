"""A TCP link that counts bytes and can cut connections at random points."""
import random
import socket
import threading
import time


class BadLink:
    def __init__(self, target_port, mean_cut=None, seed=1, up_rate=None, down_rate=None):
        self.rate = {"up": up_rate, "down": down_rate}   # bytes per second, None = no limit
        self.target = ("127.0.0.1", target_port)
        self.mean_cut = mean_cut
        self.rng = random.Random(seed)
        self.lock = threading.Lock()
        self.up = self.down = self.conns = self.cuts = 0
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            try:
                a, _ = self.sock.accept()
            except OSError:
                return
            try:
                b = socket.create_connection(self.target)
            except OSError:
                a.close()
                continue
            with self.lock:
                self.conns += 1
                budget = self.rng.expovariate(1 / self.mean_cut) if self.mean_cut else None
            box = [budget]
            threading.Thread(target=self.pump, args=(a, b, "up", box), daemon=True).start()
            threading.Thread(target=self.pump, args=(b, a, "down", box), daemon=True).start()

    def pump(self, src, dst, way, box):
        try:
            while True:
                data = src.recv(1024 if self.rate[way] else 65536)
                if not data:
                    break
                cut = False
                with self.lock:
                    if box[0] is not None:      # the cut budget counts bytes in both directions
                        if len(data) >= box[0]:
                            data, cut = data[:int(box[0])], True
                            self.cuts += 1
                        box[0] -= len(data)
                    if way == "up":
                        self.up += len(data)
                    else:
                        self.down += len(data)
                if self.rate[way]:
                    time.sleep(len(data) / self.rate[way])
                dst.sendall(data)
                if cut:
                    break
        except OSError:
            pass
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()
