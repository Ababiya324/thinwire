import argparse

from . import edge, relay


def hostport(text):
    host, _, port = text.rpartition(":")
    return host or "127.0.0.1", int(port)


def main():
    ap = argparse.ArgumentParser(prog="thinwire")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("relay", help="run on a server near the model provider")
    r.add_argument("--listen", default="0.0.0.0:7447")
    r.add_argument("--upstream", required=True, help="for example https://api.openai.com")
    r.add_argument("--flush-ms", type=int, default=50)
    r.add_argument("--cert")
    r.add_argument("--key")
    e = sub.add_parser("edge", help="run on your own device")
    e.add_argument("--listen", default="127.0.0.1:8787")
    e.add_argument("--relay", required=True, help="host:port of the relay")
    e.add_argument("--tls", action="store_true")
    e.add_argument("--cafile")
    e.add_argument("--keepalive", type=int, default=45,
                   help="seconds of silence before a ping, 0 for no pings (default 45)")
    e.add_argument("--idle-close", type=int, default=300,
                   help="close the connection after this many seconds with no request, 0 for never (default 300)")
    e.add_argument("--small-handshake", action="store_true",
                   help="offer the X25519 key exchange only: a smaller TLS handshake, no post-quantum key")
    a = ap.parse_args()
    if a.cmd == "relay":
        h, p = hostport(a.listen)
        if not a.cert:
            print("warning: no --cert given, the link is not encrypted. Use this for tests only.")
        srv = relay.make_server(h, p, a.upstream, a.flush_ms / 1000, a.cert, a.key)
    else:
        h, p = hostport(a.listen)
        rh, rp = hostport(a.relay)
        srv = edge.make_server(h, p, rh, rp, a.tls, a.cafile, keepalive=a.keepalive,
                               idle_close=a.idle_close, small_handshake=a.small_handshake)
    print("thinwire %s listening on %s:%d" % (a.cmd, h, p))
    srv.serve_forever()


if __name__ == "__main__":
    main()
