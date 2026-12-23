"""Benchmark: a 30-turn agent session, direct to the API and through thinwire."""
import gzip
import http.client
import json
import random
import sys
import threading
import time

from thinwire import edge, relay

from . import tlscert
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


CLAUDE_HEADERS = {"x-api-key": "sk-ant-test-0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN",
                  "anthropic-version": "2023-06-01", "anthropic-beta": "prompt-caching-2024-07-31"}
CLAUDE_TOOLS = [{"name": t["function"]["name"], "description": t["function"]["description"],
                 "input_schema": t["function"]["parameters"]} for t in TOOLS]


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


def chat(port, messages, ctx=None):
    body = json.dumps({"model": "gpt-4o-mini", "stream": True, "temperature": 0.2,
                       "tools": TOOLS, "messages": messages}).encode()
    text, done = "", False
    try:
        if ctx:
            conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=60, context=ctx)
        else:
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


def chat_anthropic(port, messages, ctx=None):
    """The same turn in the Anthropic Messages format. The reply is the text and the tool input."""
    body = json.dumps({"model": "claude-sonnet-4-5", "stream": True, "max_tokens": 1024,
                       "system": messages[0]["content"], "tools": CLAUDE_TOOLS,
                       "messages": messages[1:]}).encode()
    text, done = "", False
    try:
        if ctx:
            conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=60, context=ctx)
        else:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        conn.request("POST", "/v1/messages", body, dict(CLAUDE_HEADERS, **{"Content-Type": "application/json"}))
        resp = conn.getresponse()
        if resp.status != 200:
            raise Incomplete
        name = None
        for line in resp:
            line = line.strip()
            if line.startswith(b"event:"):
                name = line[6:].strip().decode()
            elif line.startswith(b"data:"):
                d = json.loads(line[5:])
                if d["type"] == "error" or d["type"] != name:
                    raise Incomplete
                if d["type"] == "content_block_delta":
                    text += d["delta"].get("text") or d["delta"].get("partial_json") or ""
                done = d["type"] == "message_stop"
        conn.close()
    except (OSError, http.client.HTTPException, ValueError):
        raise Incomplete
    if not done:
        raise Incomplete
    return text, len(body)


def session(port, max_tries=1, ctx=None, seed=7, chat=chat):
    rng = random.Random(seed)
    task = "" if seed == 7 else " Start in module %d." % seed     # other seeds: another conversation
    messages = [{"role": "system", "content": "You are a coding agent. " + "Follow the rules. " * 80},
                {"role": "user", "content": "Find and fix the failing test in this repository." + task}]
    replies, tries, raw, gz = [], 0, 0, 0
    for _ in range(TURNS):
        for attempt in range(max_tries):
            tries += 1
            try:
                reply, n = chat(port, messages, ctx)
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


def sessions(port, count, max_tries=1, ctx=None, chat=chat):
    """Run `count` different sessions at the same time, like an agent with sub-agents.
    Returns the same values as session(), with one list of replies per session."""
    out = [None] * count

    def one(i):
        out[i] = session(port, max_tries, ctx, seed=100 + i, chat=chat)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    replies = [o[0] for o in out]
    return ((None if None in replies else replies),) + tuple(sum(o[k] for o in out) for k in (1, 2, 3))


def run(mode, mean_cut=None, max_tries=1, up_rate=None, down_rate=None, style="openai", tls=False,
        parallel=1, **link_options):
    """Run one session. With tls=True the counted link carries real TLS:
    client to provider in direct mode, edge to relay in thinwire mode.
    With parallel=4 four different sessions run at the same time."""
    ctx = None
    if mode == "direct":
        mock = Mock(style=style, tls_ctx=tlscert.provider_context() if tls else None)
        link = BadLink(spawn(mock), mean_cut, up_rate=up_rate, down_rate=down_rate)
        port = link.port
        ctx = tlscert.client_context() if tls else None
    else:
        mock = Mock(style=style)
        chain, key, root = tlscert.make() if tls else (None, None, None)
        relay_port = spawn(relay.make_server("127.0.0.1", 0, "http://127.0.0.1:%d" % spawn(mock),
                                             cert=chain, key=key))
        link = BadLink(relay_port, mean_cut, up_rate=up_rate, down_rate=down_rate)
        server = edge.make_server("127.0.0.1", 0, "127.0.0.1", link.port, tls=tls, cafile=root,
                                  **link_options)
        port = spawn(server)
    t0 = time.time()
    chat_fn = chat_anthropic if style == "anthropic" else chat
    if parallel > 1:
        replies, tries, raw, gz = sessions(port, parallel, max_tries, ctx, chat_fn)
    else:
        replies, tries, raw, gz = session(port, max_tries, ctx, chat=chat_fn)
    out = dict(seen=mock.seen, secs=time.time() - t0, replies=replies, tries=tries, up=link.up, down=link.down,
               cuts=link.cuts, conns=link.conns, gens=mock.gens, gz=gz, raw=raw)
    if mode != "direct":
        out.update(server.edge.link.stats)
    return out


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
    table(rows)
    print()
    print("Direct uplink if the client gzips every request body: %d B (bodies only)" % d["gz"])
    print("Uplink reduction, clean link: %.1fx. Downlink reduction: %.1fx. Total: %.1fx" % (
        d["up"] / t["up"], d["down"] / t["down"], (d["up"] + d["down"]) / (t["up"] + t["down"])))
    print("Uplink reduction against the gzip case: %.1fx" % (d["gz"] / t["up"]))
    print()
    tls(t)


def table(rows):
    print("%-42s %10s %10s %6s %6s %12s %10s" % (
        "run", "uplink B", "downlink B", "conns", "cuts", "generations", "finished"))
    for name, r in rows:
        print("%-42s %10d %10d %6d %6d %12d %10s" % (
            name, r["up"], r["down"], r["conns"], r["cuts"], r["gens"], "yes" if r["replies"] else "NO"))


def tls(plain=None):
    """The same session with real TLS on the counted link, so handshake bytes are counted too."""
    if not tlscert.available():
        print("TLS runs skipped: the openssl command line tool is not installed.")
        return
    plain = plain or run("thinwire")
    hs = tlscert.handshake_bytes()
    small = tlscert.handshake_bytes(client_ctx=tlscert.client_context(small_handshake=True))
    print("TLS on the counted link (%s, %s, RSA 2048 chain of 2 certificates)" % (hs["version"], hs["openssl"]))
    for name, h in (("default", hs), ("--small-handshake", small)):
        print("Full handshake, %-17s %5d B up, %5d B down, %5d B total" % ((name + ":",) + h["full"] + (sum(h["full"]),)))
        print("Resumed handshake, %-14s %5d B up, %5d B down, %5d B total" % ((name + ":",) + h["resumed"] + (sum(h["resumed"]),)))
    print("Each write costs %d B more with TLS." % hs["record"])
    print()
    d = run("direct", tls=True)
    rows = [("Clean link, direct, TLS", d), ("Clean link, thinwire, no TLS", plain)]
    for opts, label in (({}, "TLS"), ({"small_handshake": True}, "TLS small")):
        for mean in (None, 20000, 3000):
            t = run("thinwire", mean, tls=True, **opts)
            if t["replies"] is not None:    # None: the session did not finish, the table shows it
                assert t["replies"] == d["replies"], "thinwire with TLS changed the answers"
                assert t["gens"] == TURNS, "thinwire with TLS made the model generate again"
            name = "Cut about every %d KB" % (mean // 1000) if mean else "Clean link"
            rows.append(("%s, thinwire, %s" % (name, label), t))
    table(rows)
    print("resumed handshakes: " + ", ".join(str(r.get("resumed_handshakes", "-")) for _, r in rows[2:]))
    print()
    t = rows[2][1]
    print("TLS cost for thinwire on the clean link: %d B up, %d B down (%d connections)" % (
        t["up"] - plain["up"], t["down"] - plain["down"], t["conns"]))
    full = tlscert.handshake_bytes(server_ctx=tlscert.provider_context())["full"]
    saved = (TURNS - 1) * full[0], (TURNS - 1) * full[1]
    print("The direct client above opens a new connection for every request (%d full handshakes)." % d["conns"])
    print("Estimate for a direct client with keep-alive (one handshake for the session):")
    print("  measured direct TLS bytes less %d full handshakes of %d B up and %d B down: %d B up, %d B down" % (
        TURNS - 1, full[0], full[1], d["up"] - saved[0], d["down"] - saved[1]))


def parallel():
    """Four different sessions at the same time, to see what sharing one connection costs."""
    rows = []
    for tls_on in (False, True):
        if tls_on and not tlscert.available():
            print("TLS runs skipped: the openssl command line tool is not installed.")
            break
        name = "TLS" if tls_on else "no TLS"
        d = run("direct", parallel=4, tls=tls_on)
        rows.append(("4 sessions, direct, " + name, d))
        for mean in (None, 20000):
            t = run("thinwire", mean, parallel=4, tls=tls_on)
            assert t["replies"] == d["replies"], "thinwire changed the answers of parallel sessions"
            assert t["gens"] == 4 * TURNS, "thinwire made the model generate again"
            rows.append(("4 sessions, thinwire, %s%s" % (name, ", cut 20 KB" if mean else ""), t))
    table(rows)


def anthropic():
    """The same session in the Anthropic Messages format."""
    d = run("direct", style="anthropic")
    t = run("thinwire", style="anthropic")
    c = run("thinwire", 3000, style="anthropic")
    assert t["replies"] == d["replies"] == c["replies"], "thinwire changed the answers"
    assert c["gens"] == TURNS, "thinwire made the model generate again"
    for name, r in (("Clean link, direct", d), ("Clean link, thinwire", t), ("Cut about every 3 KB, thinwire", c)):
        print("%-34s uplink %9d B  downlink %9d B  cuts %3d  generations %d" % (
            name, r["up"], r["down"], r["cuts"], r["gens"]))
    print("Uplink reduction: %.1fx. Downlink reduction: %.1fx. Total: %.1fx" % (
        d["up"] / t["up"], d["down"] / t["down"], (d["up"] + d["down"]) / (t["up"] + t["down"])))


def slow():
    """The same session on a 2G (EDGE) class link: 60 kbit/s up, 120 kbit/s down."""
    for mode in ("thinwire", "direct"):
        r = run(mode, up_rate=7500, down_rate=15000)
        print("%-9s %7.1f s  uplink %8d B  downlink %8d B  finished %s" % (
            mode, r["secs"], r["up"], r["down"], "yes" if r["replies"] else "NO"), flush=True)


if __name__ == "__main__":
    {"slow": slow, "tls": tls, "parallel": parallel, "anthropic": anthropic}.get("".join(sys.argv[1:]), main)()
