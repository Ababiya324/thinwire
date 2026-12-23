"""Benchmark: a 30-turn agent session, direct to the API and through thinwire."""
import gzip
import http.client
import json
import random
import sys
import threading
import time

from thinwire import edge, relay

from .badlink import BadLink
from .mock_upstream import Mock

TURNS = 30
KEY = "Bearer sk-test-0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN"
TOOLS = [{"type": "function", "function": {
    "name": name, "description": "Tool %s. " % name + "Use it when the task needs it. " * 6,
    "parameters": {"type": "object", "required": ["path"], "properties": {
        "path": {"type": "string", "description": "Path inside the repository."},
        "query": {"type": "string", "description": "Text to search for."},
        "limit": {"type": "integer", "description": "Maximum number of results."}}}}}
    for name in ("read_file", "search_code", "list_dir", "run_tests", "write_file", "git_diff")]


class Incomplete(Exception):
    pass


def tool_output(rng):
    lines = []
    for _ in range(rng.randint(12, 40)):
        lines.append(json.dumps({
            "path": "src/mod_%d/file_%d.py" % (rng.randint(1, 40), rng.randint(1, 400)),
            "line": rng.randint(1, 900),
            "text": "def %s_%d(self, ctx): return self.%s.get(ctx.key_%d)" % (
                rng.choice(["handle", "load", "store", "parse", "check"]), rng.randint(1, 999),
                rng.choice(["cache", "index", "config", "state"]), rng.randint(1, 99))}))
    return "Tool result:\n" + "\n".join(lines)


def chat(port, messages):
    body = json.dumps({"model": "gpt-4o-mini", "stream": True, "temperature": 0.2,
                       "tools": TOOLS, "messages": messages}).encode()
    text, done = "", False
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        conn.request("POST", "/v1/chat/completions", body,
                     {"Content-Type": "application/json", "Authorization": KEY})
        resp = conn.getresponse()
        for line in resp:
            line = line.strip()
            if line == b"data: [DONE]":
                done = True
            elif line.startswith(b"data:"):
                d = json.loads(line[5:])
                if "error" in d:
                    raise Incomplete
                for c in d["choices"]:
                    text += c["delta"].get("content") or ""
        conn.close()
    except (OSError, http.client.HTTPException, ValueError):
        raise Incomplete
    if not done:
        raise Incomplete
    return text, len(body)


def session(port, max_tries=1):
    rng = random.Random(7)
    messages = [{"role": "system", "content": "You are a coding agent. " + "Follow the rules. " * 80},
                {"role": "user", "content": "Find and fix the failing test in this repository."}]
    replies, tries, raw, gz = [], 0, 0, 0
    for _ in range(TURNS):
        for attempt in range(max_tries):
            tries += 1
            try:
                reply, n = chat(port, messages)
                break
            except Incomplete:
                if attempt == max_tries - 1:
                    return None, tries, raw, gz
        raw += n
        gz += len(gzip.compress(json.dumps({"tools": TOOLS, "messages": messages}).encode(), 9))
        replies.append(reply)
        messages += [{"role": "assistant", "content": reply},
                     {"role": "user", "content": tool_output(rng)}]
    return replies, tries, raw, gz


def spawn(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


def run(mode, mean_cut=None, max_tries=1, up_rate=None, down_rate=None, style="openai"):
    mock = Mock(style=style)
    up_port = spawn(mock)
    if mode == "direct":
        link = BadLink(up_port, mean_cut, up_rate=up_rate, down_rate=down_rate)
        port = link.port
    else:
        relay_port = spawn(relay.make_server("127.0.0.1", 0, "http://127.0.0.1:%d" % up_port))
        link = BadLink(relay_port, mean_cut, up_rate=up_rate, down_rate=down_rate)
        port = spawn(edge.make_server("127.0.0.1", 0, "127.0.0.1", link.port))
    t0 = time.time()
    replies, tries, raw, gz = session(port, max_tries)
    return dict(secs=time.time() - t0, replies=replies, tries=tries, up=link.up, down=link.down, cuts=link.cuts,
                gens=mock.gens, gz=gz, raw=raw)


def main():
    rows = []
    d = run("direct")
    t = run("thinwire")
    assert t["replies"] == d["replies"], "thinwire changed the answers"
    rows.append(("Clean link, direct", d))
    rows.append(("Clean link, thinwire", t))
    for mean in (20000, 3000):
        dl = run("direct", mean, max_tries=200)
        tl = run("thinwire", mean)
        assert tl["replies"] == d["replies"], "thinwire lost data on a bad link"
        assert tl["gens"] == TURNS, "thinwire made the model generate again"
        rows.append(("Cut about every %d KB, direct" % (mean // 1000), dl))
        rows.append(("Cut about every %d KB, thinwire" % (mean // 1000), tl))
    print("%-34s %10s %10s %6s %12s %10s" % ("run", "uplink B", "downlink B", "cuts", "generations", "finished"))
    for name, r in rows:
        print("%-34s %10d %10d %6d %12d %10s" % (name, r["up"], r["down"], r["cuts"], r["gens"],
                                                  "yes" if r["replies"] else "NO"))
    print()
    print("Direct uplink if the client gzips every request body: %d B (bodies only)" % d["gz"])
    print("Uplink reduction, clean link: %.1fx. Downlink reduction: %.1fx. Total: %.1fx" % (
        d["up"] / t["up"], d["down"] / t["down"], (d["up"] + d["down"]) / (t["up"] + t["down"])))
    print("Uplink reduction against the gzip case: %.1fx" % (d["gz"] / t["up"]))


def slow():
    """The same session on a 2G (EDGE) class link: 60 kbit/s up, 120 kbit/s down."""
    for mode in ("thinwire", "direct"):
        r = run(mode, up_rate=7500, down_rate=15000)
        print("%-9s %7.1f s  uplink %8d B  downlink %8d B  finished %s" % (
            mode, r["secs"], r["up"], r["down"], "yes" if r["replies"] else "NO"), flush=True)


if __name__ == "__main__":
    slow() if sys.argv[1:] == ["slow"] else main()
