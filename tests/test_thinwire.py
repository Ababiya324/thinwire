import http.client
import json
import unittest

from bench import run as bench
from bench.mock_upstream import Mock
from thinwire import edge, relay
from thinwire.wire import (decode_request, encode_request, fill_text, packer, rebuild,
                           split_text, unpacker)

KEY = {"Authorization": "Bearer k"}


def msg(i, text="hello"):
    words = " ".join("w%d" % ((i * 7919 + k * 104729) % 5000) for k in range(60))
    return {"role": "user", "content": "%s %d %s" % (text, i, words)}


class WireTest(unittest.TestCase):
    def roundtrip(self, base, messages, params=None, headers=KEY):
        params = params or {"model": "m", "stream": True}
        store = {base["rid"]: base} if base else {}
        payload = encode_request("b" * 12, "a" * 12, "/v1/chat/completions", params, messages, headers, base)
        head, entry = decode_request(payload, store)
        self.assertEqual(entry["messages"], messages)
        self.assertEqual(entry["params"], params)
        self.assertEqual(entry["headers"], headers)
        self.assertEqual(head["sid"], "a" * 12)
        return payload

    def base(self, n):
        return {"rid": "c" * 12, "params": {"model": "m", "stream": True},
                "messages": [msg(i) for i in range(n)], "headers": KEY}

    def test_full_request(self):
        self.roundtrip(None, [msg(i) for i in range(5)])

    def test_new_messages_at_the_end(self):
        base = self.base(40)
        full = self.roundtrip(None, base["messages"] + [msg(99)])
        delta = self.roundtrip(base, base["messages"] + [msg(99)])
        self.assertLess(len(delta), len(full) / 3)

    def test_change_in_the_middle(self):
        base = self.base(10)
        messages = base["messages"][:4] + [msg(77, "edited")] + base["messages"][5:]
        self.roundtrip(base, messages)

    def test_history_cut_at_the_start(self):
        base = self.base(10)
        self.roundtrip(base, [msg(500, "summary")] + base["messages"][6:] + [msg(11)])

    def test_same_messages_new_params_and_key(self):
        base = self.base(3)
        self.roundtrip(base, base["messages"], {"model": "other", "stream": False},
                       {"Authorization": "Bearer new"})

    def test_empty_and_unrelated(self):
        self.roundtrip(self.base(3), [])
        self.roundtrip(self.base(3), [msg(1000, "different")])

    def test_repeated_text_is_cheap(self):
        base = self.base(3)
        big = {"role": "user", "content": " ".join("word%d" % ((i * 7919) % 1000) for i in range(800))}
        base["messages"].append(big)
        first = self.roundtrip(None, [big])
        again = self.roundtrip(base, base["messages"] + [big])
        self.assertLess(len(again), len(first) / 10)

    def test_unknown_base(self):
        payload = encode_request("b" * 12, "a" * 12, "/p", {}, [msg(1)], {}, self.base(2))
        self.assertIsNone(decode_request(payload, {})[1])


    def test_headers_travel_only_when_they_change(self):
        base = self.base(3)
        claude = {"x-api-key": "sk-ant-" + "0123456789abcdef" * 4, "anthropic-version": "2023-06-01"}
        base["headers"] = claude
        same = self.roundtrip(base, base["messages"] + [msg(9)], headers=claude)
        changed = self.roundtrip(base, base["messages"] + [msg(9)],
                                 headers=dict(claude, **{"anthropic-beta": "some-beta-2026-01-01"}))
        self.assertNotIn(b"sk-ant", same)
        self.assertGreater(len(changed), len(same) + 20)


class StreamTest(unittest.TestCase):
    def check(self, chunk, text):
        shape, got = split_text(chunk)
        self.assertEqual(got, text)
        self.assertEqual(fill_text(shape, text), chunk)
        self.assertEqual(shape, split_text(fill_text(shape, "other"))[0])
        return shape

    def test_text_piece_of_each_format(self):
        self.check({"choices": [{"index": 0, "delta": {"content": " hi"}, "finish_reason": None}]}, " hi")
        delta = {"@": "content_block_delta", "type": "content_block_delta", "index": 0}
        text = self.check(dict(delta, delta={"type": "text_delta", "text": " hi"}), " hi")
        tool = self.check(dict(delta, delta={"type": "input_json_delta", "partial_json": '{"a'}), '{"a')
        self.check(dict(delta, delta={"type": "thinking_delta", "thinking": "hm"}), "hm")
        self.assertNotEqual(text, tool)
        self.assertNotEqual(text, self.check(dict(delta, index=1, delta={"type": "text_delta", "text": "x"}), "x"))

    def test_chunks_without_a_text_piece(self):
        for chunk in ({"@": "ping", "type": "ping"},
                      {"type": "content_block_stop", "index": 0},
                      {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 5}},
                      {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "s"}},
                      {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                      {"choices": []}):
            self.assertEqual(split_text(chunk), (None, None))

    def test_packed_chunks_come_back_in_order(self):
        pack, unpack = packer(), unpacker()
        chunks = [b'{"type":"content_block_start","index":%d}' % i for i in range(5)] + [b"{}"]
        packed = [pack(c) for c in chunks]
        self.assertEqual([unpack(p) for p in packed], chunks)
        self.assertLess(len(packed[1]), len(chunks[1]) / 2)

    def test_rebuild(self):
        self.assertEqual(rebuild({"id": "a", "model": "m"}, {"-": ["model"], "choices": []}),
                         {"id": "a", "choices": []})


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.turns, bench.TURNS = bench.TURNS, 6

    def tearDown(self):
        bench.TURNS = self.turns

    def test_same_answers_fewer_bytes(self):
        direct, thin = bench.run("direct"), bench.run("thinwire")
        self.assertEqual(thin["replies"], direct["replies"])
        self.assertLess(thin["up"] * 5, direct["up"])
        self.assertLess(thin["down"] * 10, direct["down"])

    def test_provider_with_extra_fields_in_every_chunk(self):
        direct = bench.run("direct", style="openrouter")
        thin = bench.run("thinwire", style="openrouter", mean_cut=1500)
        self.assertEqual(thin["replies"], direct["replies"])
        self.assertLess(thin["down"] * 10, direct["down"])

    def test_survives_cut_links_without_new_generations(self):
        direct = bench.run("direct")
        thin = bench.run("thinwire", mean_cut=1500)
        self.assertGreater(thin["cuts"], 0)
        self.assertEqual(thin["replies"], direct["replies"])
        self.assertEqual(thin["gens"], 6)


class AnthropicTest(unittest.TestCase):
    """The Anthropic Messages format: POST /v1/messages, named SSE events, no [DONE]."""

    def setUp(self):
        self.turns, bench.TURNS = bench.TURNS, 6

    def tearDown(self):
        bench.TURNS = self.turns

    def test_same_answers_fewer_bytes(self):
        direct = bench.run("direct", style="anthropic")
        thin = bench.run("thinwire", style="anthropic")
        self.assertEqual(len(direct["replies"]), 6)
        self.assertIn('{"path": "src/mod_', direct["replies"][0])     # text and tool input
        self.assertEqual(thin["replies"], direct["replies"])
        self.assertLess(thin["up"] * 5, direct["up"])
        self.assertLess(thin["down"] * 10, direct["down"])

    def test_headers_reach_the_provider(self):
        thin = bench.run("thinwire", style="anthropic")
        for name, value in bench.CLAUDE_HEADERS.items():
            self.assertEqual(thin["seen"].get(name), value)
        self.assertNotIn("Authorization", thin["seen"])
        self.assertEqual(bench.run("thinwire")["seen"].get("Authorization"), bench.KEY)

    def test_survives_cut_links_without_new_generations(self):
        direct = bench.run("direct", style="anthropic")
        thin = bench.run("thinwire", style="anthropic", mean_cut=1500)
        self.assertGreater(thin["cuts"], 0)
        self.assertEqual(thin["replies"], direct["replies"])
        self.assertEqual(thin["gens"], 6)

    def post(self, port, body, headers):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conn.request("POST", "/v1/messages", json.dumps(body).encode(),
                     dict(headers, **{"Content-Type": "application/json"}))
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def pair(self):
        mock = Mock()
        up = bench.spawn(mock)
        relay_port = bench.spawn(relay.make_server("127.0.0.1", 0, "http://127.0.0.1:%d" % up, flush=0))
        return mock, up, bench.spawn(edge.make_server("127.0.0.1", 0, "127.0.0.1", relay_port))

    def test_stream_is_valid_anthropic_sse(self):
        mock, up, port = self.pair()
        body = {"model": "claude-sonnet-4-5", "max_tokens": 64, "stream": True,
                "system": "Be short.", "messages": [msg(1)]}
        status, direct = self.post(up, body, bench.CLAUDE_HEADERS)
        status, thin = self.post(port, body, bench.CLAUDE_HEADERS)
        self.assertEqual(status, 200)

        def events(data):
            out = []
            for block in data.decode().strip().split("\n\n"):
                name, payload = block.split("\n")
                self.assertTrue(name.startswith("event: ") and payload.startswith("data: "))
                out.append((name[7:], json.loads(payload[6:])))
                self.assertEqual(out[-1][0], out[-1][1]["type"])
            return out

        self.assertEqual(events(thin), events(direct))
        self.assertEqual(events(thin)[-1][0], "message_stop")
        self.assertNotIn(b"[DONE]", thin)
        self.assertEqual(mock.gens, 2)

    def test_non_stream_and_error_pass_through(self):
        mock, up, port = self.pair()
        body = {"model": "claude-sonnet-4-5", "max_tokens": 64, "messages": [msg(1)]}
        status, data = self.post(port, body, bench.CLAUDE_HEADERS)
        self.assertEqual((status, data), self.post(up, body, bench.CLAUDE_HEADERS))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["content"][1]["type"], "tool_use")
        for stream in (False, True):       # no key: the provider's 401 comes back as it is
            status, data = self.post(port, dict(body, stream=stream), {"anthropic-version": "2023-06-01"})
            self.assertEqual(status, 401)
            self.assertEqual(json.loads(data)["error"]["type"], "authentication_error")


if __name__ == "__main__":
    unittest.main()
