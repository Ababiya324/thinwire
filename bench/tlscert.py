"""Test certificates and a handshake byte counter for the TLS benchmark.

The certificates are made with the `openssl` command line tool at test time.
The chain looks like a common real one: an RSA 2048 server certificate signed by an
RSA 2048 intermediate, signed by a root. The server sends two certificates.
A real chain can be bigger (it carries more extensions) or smaller (ECDSA keys).
"""
import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading

from .badlink import BadLink

_made = None


def available():
    return shutil.which("openssl") is not None


def make():
    """Return (chain_file, key_file, root_file). The files are made once per process."""
    global _made
    if _made:
        return _made
    if not available():
        raise RuntimeError("the openssl command line tool is not installed")
    d = tempfile.mkdtemp(prefix="thinwire-tls-")

    def ssl_cmd(*args):
        subprocess.run(("openssl",) + args, cwd=d, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def put(name, text):
        with open(os.path.join(d, name), "w") as f:
            f.write(text)

    ids = "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n"
    put("ca.ext", "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n" + ids)
    put("leaf.ext", "basicConstraints=CA:FALSE\nsubjectAltName=IP:127.0.0.1,DNS:localhost\n" + ids)
    ssl_cmd("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "root.key", "-out", "root.pem",
            "-subj", "/CN=thinwire test root", "-days", "2",
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    for name, cn, ext, ca in (("inter", "thinwire test intermediate", "ca.ext", "root"),
                              ("leaf", "127.0.0.1", "leaf.ext", "inter")):
        ssl_cmd("req", "-newkey", "rsa:2048", "-nodes", "-keyout", name + ".key",
                "-out", name + ".csr", "-subj", "/CN=" + cn)
        ssl_cmd("x509", "-req", "-in", name + ".csr", "-CA", ca + ".pem", "-CAkey", ca + ".key",
                "-CAcreateserial", "-out", name + ".pem", "-days", "2", "-extfile", ext)
    with open(os.path.join(d, "leaf.pem")) as a, open(os.path.join(d, "inter.pem")) as b:
        put("chain.pem", a.read() + b.read())
    _made = tuple(os.path.join(d, n) for n in ("chain.pem", "leaf.key", "root.pem"))
    return _made


def server_context():
    """The same TLS settings as the relay."""
    from thinwire.relay import server_context as relay_context
    chain, key, _ = make()
    return relay_context(chain, key)


def provider_context():
    """Library default settings, for the fake provider in the direct runs."""
    chain, key, _ = make()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(chain, key)
    return ctx


def client_context(small_handshake=False):
    ctx = ssl.create_default_context(cafile=make()[2])
    if small_handshake:
        ctx.set_ecdh_curve("X25519")
    return ctx


def _echo_server(ctx):
    """A TLS server that sends every byte back. Returns its port."""
    lsock = socket.socket()
    lsock.bind(("127.0.0.1", 0))
    lsock.listen(8)

    def serve(conn):
        try:
            conn = ctx.wrap_socket(conn, server_side=True)
            while True:
                data = conn.recv(100)
                if not data:
                    break
                conn.sendall(data)
        except OSError:
            pass
        finally:
            conn.close()

    def loop():
        while True:
            conn, _ = lsock.accept()
            threading.Thread(target=serve, args=(conn,), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return lsock.getsockname()[1]


def handshake_bytes(server_ctx=None, client_ctx=None):
    """Measure the bytes that TLS itself costs on the test link.

    Returns a dict. `full` and `resumed` are (uplink, downlink) bytes of a handshake
    with the session tickets that the server sends after it. `record` is the bytes
    that TLS adds to one write.
    """
    server_ctx = server_ctx or server_context()
    client_ctx = client_ctx or client_context()
    link = BadLink(_echo_server(server_ctx))
    out = {}
    session = None
    for name in ("full", "resumed"):
        up0, down0 = link.up, link.down
        raw = socket.create_connection(("127.0.0.1", link.port), timeout=10)
        s = client_ctx.wrap_socket(raw, server_hostname="127.0.0.1", session=session)
        marks = []
        for _ in range(2):          # two round trips of 2 bytes each
            s.sendall(b"hi")
            got = b""
            while len(got) < 2:
                got += s.recv(2)
            marks.append((link.up - up0, link.down - down0))
        rec_up = marks[1][0] - marks[0][0]
        rec_down = marks[1][1] - marks[0][1]
        out[name] = (marks[0][0] - rec_up, marks[0][1] - rec_down)
        out["record"] = rec_up - 2
        out[name + "_reused"] = s.session_reused
        out["version"] = s.version()
        session = s.session
        s.close()
    out["openssl"] = ssl.OPENSSL_VERSION
    return out


if __name__ == "__main__":
    for k, v in handshake_bytes().items():
        print(k, v)
