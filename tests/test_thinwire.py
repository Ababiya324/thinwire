import unittest

from bench import run as bench
from thinwire.wire import decode_request, encode_request


def msg(i, text="hello"):
    words = " ".join("w%d" % ((i * 7919 + k * 104729) % 5000) for k in range(60))
    return {"role": "user", "content": "%s %d %s" % (text, i, words)}


class WireTest(unittest.TestCase):
    def roundtrip(self, base, messages, params=None, auth="Bearer k"):
        params = params or {"model": "m", "stream": True}
        store = {base["rid"]: base} if base else {}
        payload = encode_request("b" * 12, "a" * 12, "/v1/chat/completions", params, messages, auth, base)
        head, entry = decode_request(payload, store)
        self.assertEqual(entry["messages"], messages)
        self.assertEqual(entry["params"], params)
        self.assertEqual(entry["auth"], auth)
        self.assertEqual(head["sid"], "a" * 12)
        return payload

    def base(self, n):
        return {"rid": "c" * 12, "params": {"model": "m", "stream": True},
                "messages": [msg(i) for i in range(n)], "auth": "Bearer k"}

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
        self.roundtrip(base, base["messages"], {"model": "other", "stream": False}, "Bearer new")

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
        payload = encode_request("b" * 12, "a" * 12, "/p", {}, [msg(1)], None, self.base(2))
        self.assertIsNone(decode_request(payload, {})[1])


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


if __name__ == "__main__":
    unittest.main()
