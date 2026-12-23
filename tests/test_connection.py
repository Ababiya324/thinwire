"""Tests for the shared edge to relay connection: parallel requests, resume, keepalive, TLS."""
import ssl
import threading
import time
import unittest

from bench import run as bench
from bench import tlscert
from bench.badlink import BadLink
from bench.mock_upstream import Mock
from thinwire import edge, relay


_direct = {}


def direct(parallel=1):
    """The answers of the 6-turn session without thinwire. Run once and remembered."""
    if parallel not in _direct:
        turns, bench.TURNS = bench.TURNS, 6
        _direct[parallel] = bench.run("direct", parallel=parallel)
        bench.TURNS = turns
    return _direct[parallel]


class OneConnectionTest(unittest.TestCase):
    def setUp(self):
        self.turns, bench.TURNS = bench.TURNS, 6

    def tearDown(self):
        bench.TURNS = self.turns

    def test_clean_session_opens_one_connection(self):
        thin = bench.run("thinwire")
        self.assertEqual(thin["replies"], direct()["replies"])
        self.assertEqual(direct()["conns"], 6)
        self.assertEqual(thin["conns"], 1)

    def test_parallel_requests_share_one_connection(self):
        thin = bench.run("thinwire", parallel=4)
        self.assertEqual(len(thin["replies"]), 4)
        self.assertEqual(thin["replies"], direct(4)["replies"])
        self.assertEqual(len(set(map(tuple, thin["replies"]))), 4)     # four different conversations
        self.assertEqual(thin["gens"], 24)
        self.assertEqual(thin["conns"], 1)
        self.assertLess(thin["up"] * 5, direct(4)["up"])
        self.assertLess(thin["down"] * 10, direct(4)["down"])

    def test_cut_in_parallel_streams_resumes_without_new_generations(self):
        thin = bench.run("thinwire", parallel=4, mean_cut=4000)
        self.assertGreater(thin["cuts"], 3)
        self.assertEqual(thin["replies"], direct(4)["replies"])
        self.assertEqual(thin["gens"], 24)                              # one generation per request


class LinkTest(unittest.TestCase):
    """Drive the edge without its HTTP server, to look at the connection itself."""

    def start(self, **options):
        self.mock = Mock()
        server = relay.make_server("127.0.0.1", 0, "http://127.0.0.1:%d" % bench.spawn(self.mock))
        self.link = BadLink(bench.spawn(server))
        return edge.Edge("127.0.0.1", self.link.port, **options)

    def ask(self, e, text):
        body = {"model": "m", "stream": True, "messages": [{"role": "user", "content": text}]}
        return e.call("/v1/chat/completions", body, {})

    def test_ping_keeps_an_idle_connection_and_costs_two_bytes(self):
        e = self.start(keepalive=0.1, idle_close=0)
        self.assertEqual(list(self.ask(e, "one"))[-1][0], b"E")
        up, down = self.link.up, self.link.down
        time.sleep(0.75)
        sent, back = self.link.up - up, self.link.down - down
        self.assertGreaterEqual(sent, 6)                                # 3 pings or more
        self.assertLessEqual(sent, 16)                                  # about 7 fit in the time
        self.assertEqual(sent % 2, 0)                                   # a ping is 2 bytes
        self.assertIn(back, (sent, sent - 2))                           # and so is its answer
        self.assertEqual(list(self.ask(e, "two"))[-1][0], b"E")
        self.assertEqual(self.link.conns, 1)

    def test_idle_connection_is_closed_and_opened_again_on_demand(self):
        e = self.start(keepalive=0.05, idle_close=0.2)
        first = list(self.ask(e, "one"))
        time.sleep(0.6)
        up = self.link.up
        time.sleep(0.3)
        self.assertEqual(self.link.up, up)                              # closed: no more pings
        self.assertEqual(list(self.ask(e, "one")), first)
        self.assertEqual(self.link.conns, 2)

    def test_dead_connection_is_replaced(self):
        e = self.start(keepalive=0.05, idle_close=0)
        e.link.dead_after = 0.2
        first = list(self.ask(e, "one"))
        self.link.rate["down"] = 0.001                                  # the link goes silent
        time.sleep(1.0)
        self.link.rate["down"] = None
        self.assertEqual(list(self.ask(e, "one")), first)
        self.assertGreaterEqual(self.link.conns, 2)

    def test_abandoned_stream_does_not_leak_into_the_next_request(self):
        e = self.start()
        want = list(self.ask(e, "two"))
        gen = self.ask(e, "one")
        for _ in range(5):
            next(gen)
        gen.close()                                                     # the app went away
        self.assertEqual(list(self.ask(e, "two")), want)
        self.assertEqual(self.link.conns, 1)

    def test_requests_started_together_get_their_own_answers(self):
        e = self.start()
        want = {t: list(self.ask(e, t)) for t in ("a", "b", "c", "d", "e")}
        got = {}

        def one(t):
            got[t] = list(self.ask(e, t))

        threads = [threading.Thread(target=one, args=(t,)) for t in want]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(got, want)
        self.assertEqual(self.link.conns, 1)
        self.assertEqual(self.mock.gens, 10)


@unittest.skipUnless(tlscert.available(), "the openssl command line tool is not installed")
class TlsTest(unittest.TestCase):
    def setUp(self):
        self.turns, bench.TURNS = bench.TURNS, 6

    def tearDown(self):
        bench.TURNS = self.turns

    def test_tls_session_pays_one_handshake(self):
        plain, thin = bench.run("thinwire"), bench.run("thinwire", tls=True)
        self.assertEqual(thin["replies"], plain["replies"])
        self.assertEqual(thin["conns"], 1)
        hs = tlscert.handshake_bytes()
        self.assertLess(thin["up"] + thin["down"],
                        plain["up"] + plain["down"] + sum(hs["full"]) + 2000)

    @unittest.skipUnless(hasattr(ssl, "OP_IGNORE_UNEXPECTED_EOF"), "needs Python 3.10 with OpenSSL 3")
    def test_reconnect_resumes_the_tls_session(self):
        thin = bench.run("thinwire", tls=True, mean_cut=8000)
        self.assertGreater(thin["cuts"], 0)
        self.assertEqual(thin["replies"], direct()["replies"])
        self.assertEqual(thin["gens"], 6)
        self.assertGreater(thin["resumed_handshakes"], 0)

    def test_parallel_streams_with_tls_and_cuts(self):
        thin = bench.run("thinwire", tls=True, parallel=4, mean_cut=8000)
        self.assertGreater(thin["cuts"], 0)
        self.assertEqual(thin["replies"], direct(4)["replies"])
        self.assertEqual(thin["gens"], 24)

    def test_resumed_handshake_is_smaller(self):
        hs = tlscert.handshake_bytes()
        self.assertFalse(hs["full_reused"])
        self.assertTrue(hs["resumed_reused"])
        self.assertLess(sum(hs["resumed"]), sum(hs["full"]))


if __name__ == "__main__":
    unittest.main()
