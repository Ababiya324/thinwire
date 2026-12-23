"""Measure thinwire against a real provider. Run this on your own machine.

    export THINWIRE_KEY=sk-...
    python -m bench.real --upstream https://openrouter.ai/api --model openai/gpt-4o-mini

Every turn is sent twice with the same messages: once directly, once through thinwire.
Direct bytes are the request body and the raw stream body (no TLS, no HTTP headers),
so the direct numbers are a little lower than the true cost.
"""
import argparse
import http.client
import json
import os
import random
import time
from urllib.parse import urlsplit

from thinwire import __version__, edge, relay

from .badlink import BadLink
from .run import spawn, tool_output


def stream(conn, path, body, auth):
    raw = json.dumps(body).encode()
    conn.request("POST", path, raw, {"Content-Type": "application/json", "Authorization": auth})
    resp = conn.getresponse()
    if resp.status != 200:
        raise SystemExit("%s returned %d: %s" % (conn.host, resp.status, resp.read()[:300]))
    data = resp.read()
    text = ""
    for line in data.split(b"\n"):
        line = line.strip()
        if line.startswith(b"data:") and line != b"data: [DONE]":
            for c in json.loads(line[5:]).get("choices", []):
                text += c.get("delta", {}).get("content") or ""
    if not text:
        raise SystemExit("no text in the stream. content-type %s, first bytes: %r" % (
            resp.getheader("Content-Type"), data[:600]))
    return text, len(raw), len(data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--turns", type=int, default=10)
    ap.add_argument("--path", default="/v1/chat/completions")
    ap.add_argument("--pause", type=float, default=0, help="seconds to wait between turns")
    a = ap.parse_args()
    print("thinwire %s, server %s, model %s" % (__version__, urlsplit(a.upstream).netloc, a.model), flush=True)
    auth = "Bearer " + os.environ.get("THINWIRE_KEY", "")
    u = urlsplit(a.upstream)
    path = u.path.rstrip("/") + a.path
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection

    relay_port = spawn(relay.make_server("127.0.0.1", 0, a.upstream))
    link = BadLink(relay_port)
    edge_port = spawn(edge.make_server("127.0.0.1", 0, "127.0.0.1", link.port))

    rng = random.Random(7)
    messages = [{"role": "system", "content": "You are a coding agent. Answer in about 80 words."},
                {"role": "user", "content": "Plan how to find a failing test in a repository."}]
    up = down = 0
    for turn in range(a.turns):
        body = {"model": a.model, "stream": True, "max_tokens": 200, "messages": messages}
        reply, n_up, n_down = stream(cls(u.netloc, timeout=120), path, body, auth)
        up, down = up + n_up, down + n_down
        again, _, _ = stream(http.client.HTTPConnection("127.0.0.1", edge_port, timeout=120),
                             a.path, body, auth)
        messages += [{"role": "assistant", "content": reply},
                     {"role": "user", "content": tool_output(rng) + "\nContinue."}]
        print("turn %2d  direct %8d up %8d down   thinwire %7d up %7d down" % (
            turn + 1, up, down, link.up, link.down), flush=True)
        time.sleep(a.pause)
    print("uplink %.1fx smaller, downlink %.1fx smaller, total %.1fx smaller" % (
        up / link.up, down / link.down, (up + down) / (link.up + link.down)))


if __name__ == "__main__":
    main()
