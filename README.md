# thinwire

**A transport that makes LLM APIs and LLM agents usable on slow, metered and unstable networks.**

`mosh` made SSH work on bad networks. thinwire does the same for LLM APIs.
It needs no change in your app. It uses the Python standard library only.

## The problem

LLM APIs were designed for data-center networks. On a weak mobile link they waste data in three ways.

1. **The uplink grows with the square of the session length.** An agent sends its whole history again on every turn. Turn 30 uploads the same 100 KB that turn 29 already uploaded.
2. **The downlink is mostly packaging.** Each streamed word of about 5 bytes arrives inside about 250 bytes of JSON.
3. **A dropped connection throws the answer away.** The stream cannot continue. The client sends the full request again, and the model generates (and bills) again.

For a user who pays per megabyte on a 2G or 3G link, this decides if an agent is usable at all.

## What thinwire does

```
 your app ──HTTP──> edge (your device) ══ thin link ══> relay (server) ──HTTPS──> provider
            OpenAI format              small binary frames            OpenAI format
         or Anthropic format                                       or Anthropic format
```

- **Request delta coding.** The edge sends only the messages that are new since an earlier request. The relay rebuilds the full request. The old conversation also serves as a compression dictionary, so text that a new message repeats costs almost nothing.
- **Compact stream.** The relay learns the shape of the provider's stream chunks. After the first chunk of a shape it sends only the text. The edge puts the shape back, so your app sees a normal stream in the format of its provider.
- **Resume.** The relay keeps reading the answer while the link is down. The edge reconnects and continues from the last frame it received. The model never generates twice.
- **One connection.** The edge keeps one connection to the relay open and sends all requests over it, also several at the same time. With TLS the session pays one handshake, not one per request.

## Measured result

`python -m bench.run` runs a 30-turn coding agent session (120 output tokens per turn, tool results of 2 to 6 KB) against a fake provider that uses the OpenAI stream format. A test link counts the bytes and cuts connections at random points.

| Run | Uplink | Downlink | Cuts | Model generations | Session finished |
|---|---|---|---|---|---|
| Clean link, direct | 1,873,890 B | 1,077,903 B | 0 | 30 | yes |
| Clean link, thinwire | 20,994 B | 35,870 B | 0 | 30 | yes |
| Cut about every 20 KB, direct (200 retries per turn) | 20,940,390 B | 2,104,421 B | 1,128 | 124 | **no** |
| Cut about every 20 KB, thinwire | 21,052 B | 35,886 B | 2 | 30 | yes |
| Cut about every 3 KB, direct (200 retries per turn) | 480,313 B | 77,783 B | 200 | 31 | **no** |
| Cut about every 3 KB, thinwire | 25,141 B | 36,147 B | 22 | 30 | yes |

- Clean link: **89x** less uplink, **30x** less downlink, **52x** less in total.
- Against a client that gzips every request body (258,792 B): still **12x** less uplink. Whether a provider accepts gzip request bodies differs by provider.
- On the bad links the direct client never finishes the session. thinwire finishes it with the same answers and exactly 30 generations.

### Anthropic Messages format

thinwire also accepts the Anthropic Messages format (`POST /v1/messages`). Point the Claude SDK at the edge and it works with no other change.

- The edge forwards the headers `x-api-key`, `anthropic-version` and `anthropic-beta` through the relay to the provider. They travel only when they change.
- Request delta coding works the same way, because it only needs the `messages` list. `system` and `tools` travel once.
- The stream keeps its event names (`event: content_block_delta` and so on). The relay sends only the text for text pieces, tool input pieces and thinking pieces.
- The stream ends at `message_stop`. Non-stream answers and error answers come back with their status code and body.

`python -m bench.run anthropic` runs the same 30-turn session against a fake provider that uses the Anthropic stream format. Each turn is 120 text tokens and one tool call.

| Run | Uplink | Downlink | Cuts | Model generations | Session finished |
|---|---|---|---|---|---|
| Clean link, direct | 1,894,419 B | 493,256 B | 0 | 30 | yes |
| Clean link, thinwire | 21,013 B | 41,257 B | 0 | 30 | yes |
| Cut about every 3 KB, thinwire | 24,390 B | 41,371 B | 22 | 30 | yes |

That is **90x** less uplink, **12x** less downlink and **38x** less in total on the clean link. The downlink gain is smaller than for the OpenAI format because an Anthropic chunk has less packaging to remove (about 125 bytes per text piece, against about 290). This format is not yet measured against the real Claude API.

### Time on a 2G class link

`python -m bench.run slow` runs the same session on a link limited to 60 kbit/s up and 120 kbit/s down (EDGE class).

| Run | Time for the 30 turns | Finished |
|---|---|---|
| Direct | 322.5 s | yes |
| thinwire | 8.4 s | yes |

That is **38x** less waiting on the network. These times were measured before the chunk compression of the `J` frames was added. The fake provider answers in about 0.1 s per turn, so this is network time only. A real model adds the same thinking time to both rows.

### TLS and one connection

The tables above count bytes with no TLS on the link. In real use the link must use TLS, and every new TLS connection starts with a handshake. `python -m bench.run tls` runs the same 30-turn session with real TLS between edge and relay. The test link then counts the handshake bytes too. The test certificate chain is made with the `openssl` tool: an RSA 2048 server certificate and one RSA 2048 intermediate.

Measured cost of TLS itself (TLS 1.3, Python 3.13 with OpenSSL 3.5):

| | Uplink | Downlink | Total |
|---|---|---|---|
| Full handshake | 1,578 B | 3,547 B | 5,125 B |
| Resumed handshake (session ticket) | 1,849 B | 1,584 B | 3,433 B |
| Full handshake with `--small-handshake` | 597 B | 2,481 B | 3,078 B |
| Resumed handshake with `--small-handshake` | 615 B | 518 B | 1,133 B |
| Each write | 22 B | | |

A typical delta request is about 700 bytes. So one full handshake costs more than seven requests.

Up to version 0.2.0 the edge opened a new connection for every request and for every resume. Now it keeps one connection open. The same session, before and after this change:

| Run | Before: one connection per request | After: one connection |
|---|---|---|
| Clean link, no TLS | 20,993 B up, 35,870 B down, 30 connections | 20,994 B up, 35,870 B down, 1 connection |
| Clean link, TLS | 68,984 B up, 152,900 B down, 30 connections | 23,227 B up, 41,485 B down, 1 connection |
| Cut about every 20 KB, TLS | 91,428 B up, 187,068 B down, 48 connections | 28,519 B up, 46,660 B down, 4 connections |
| Cut about every 3 KB, TLS | **not finished** (no request got through) | 133,736 B up, 93,532 B down, 80 connections |
| Clean link, TLS, `--small-handshake` | | 22,251 B up, 40,353 B down, 1 connection |
| Cut about every 20 KB, TLS, `--small-handshake` | | 23,563 B up, 43,668 B down, 3 connections |
| Cut about every 3 KB, TLS, `--small-handshake` | | 46,349 B up, 58,285 B down, 41 connections |

- Clean link with TLS: 221,884 B before, 64,712 B after. That is **3.4x** less. TLS now adds 7,848 B to the whole session (5,125 B of that is the one handshake).
- Before this change TLS made the session about four times bigger than the tables above show (221,884 B against 56,863 B). Those tables hid that cost.
- A direct client with TLS and a new connection for every request: 1,924,706 B up, 1,273,803 B down (measured, 30 full handshakes). thinwire with TLS is **49x** smaller in total.
- A direct client with TLS and keep-alive pays one handshake for the session. This is an estimate, not a run: the measured direct bytes less 29 full handshakes (1,578 B up and 3,802 B down each) give 1,878,944 B up and 1,163,545 B down. thinwire with TLS is **47x** smaller than that.
- After a cut the edge opens the connection again with the saved TLS session. All requests in flight resume from the last frame they got. In the two cut runs above the edge completed 2 and 26 resumed handshakes. Most other connection attempts were cut in the middle of the handshake.
- The link that cuts about every 3 KB is still expensive with TLS: 227,268 B, which is 3.5x the clean session. A resumed handshake of 3,433 B is bigger than the usual distance between two cuts, so most connections die in the handshake. `--small-handshake` brings this run to 104,634 B.
- The numbers of the cut runs change by a few percent from run to run, because the cut points depend on thread timing.

`--small-handshake` (edge option) offers only the X25519 key exchange. OpenSSL 3.5 also offers a post-quantum key by default, and that key adds about 2 KB to each handshake. With the option the link has no protection against an attacker who records traffic now and breaks it later with a quantum computer. It is off by default.

**Keepalive.** Mobile networks drop idle connections. After 45 seconds of silence the edge sends a ping frame and the relay answers. A ping is 2 bytes each way, or 24 bytes each way with TLS (measured). A connection kept open for one hour with no traffic costs 80 pings: 320 B per hour with no TLS, 3,840 B per hour with TLS. IP and TCP headers are not counted here. After 5 minutes with no request the edge closes the connection (at most 6 pings, 288 B with TLS). The next request opens it again with a resumed handshake. `--keepalive` and `--idle-close` change both times. The 45 seconds are a careful guess. They are not tuned on a real mobile network.

**Requests at the same time.** `python -m bench.run parallel` runs four different sessions at the same time over one connection. Result with no TLS: 84,404 B up and 145,073 B down, with the same answers as direct and 120 generations. Four separate sessions cost 83,976 B up and 143,480 B down, so sharing the connection costs 428 B up and 1,593 B down. With cuts about every 20 KB: 87,639 B up, 145,237 B down, 15 cuts, still 120 generations.

### What these numbers are

They count TCP payload bytes on a simulated link with a fake provider that uses the OpenAI or the Anthropic stream format. IP and TCP headers are not counted. The link in these runs is simulated. A real cellular network is not measured yet.

### Real model servers

GitHub runs `bench.real` on every push (workflow `real-provider`) and saves the output on the `bench-results` branch.

| Server | Version | Uplink | Downlink | Total |
|---|---|---|---|---|
| OpenRouter, `openai/gpt-4o-mini`, 10 turns | 0.3.0 | 24.1x less (183,904 B to 7,632 B) | 32.8x less (619,777 B to 18,880 B) | 30.3x less |
| Ollama, `qwen2.5:0.5b`, 8 turns | 0.3.0 | 23.8x less (103,270 B to 4,330 B) | 32.8x less (329,055 B to 10,040 B) | 30.1x less |
| Ollama, `qwen2.5:0.5b`, 8 turns | 0.2.0 | 23.3x less (103,220 B to 4,432 B) | 41.6x less (332,006 B to 7,982 B) | 35.1x less |
| Ollama, `qwen2.5:0.5b`, 8 turns | 0.1.1 | 24.8x less (107,043 B to 4,315 B) | 31.1x less (375,227 B to 12,049 B) | 29.5x less |
| OpenRouter, `openai/gpt-4o-mini`, 10 turns | 0.2.0 | 23.4x less (184,684 B to 7,887 B) | 33.7x less (627,478 B to 18,607 B) | 30.7x less |
| OpenRouter, `openai/gpt-4o-mini`, 10 turns | 0.1.1 | 24.6x less (180,938 B to 7,348 B) | 26.6x less (618,975 B to 23,230 B) | 26.2x less |
| OpenRouter, `openai/gpt-4o-mini`, 10 turns | 0.1.0 | 16.9x less (182,375 B to 10,770 B) | 2.5x less (622,640 B to 250,055 B) | 3.1x less |

- OpenRouter is a real provider reached over the internet from a GitHub machine. Direct bytes count the request body and the stream body only (no TLS, no HTTP headers).
- The Ollama server runs on the same GitHub machine as the test. It is a real model server with its own stream format.
- The 0.1.0 downlink result on OpenRouter was poor. OpenRouter adds fields to every chunk, and 0.1.0 recognised only the plain OpenAI chunk shape. Version 0.1.1 learns the chunk shape from the stream itself, and the downlink went from 2.5x to 26.6x.
- The OpenRouter step runs when the repository has a secret named `OPENROUTER_KEY` and the commit message contains `[real]`, or when the workflow is started by hand.

To measure against a real provider on your own machine:

```
export THINWIRE_KEY=sk-...
python -m bench.real --upstream https://openrouter.ai/api --model openai/gpt-4o-mini
```

## Use

```
# on a server with a good connection
python -m thinwire relay --upstream https://api.openai.com --cert cert.pem --key key.pem

# on your device
python -m thinwire edge --relay your.server:7447 --tls
```

Then set the base URL of your app or SDK to `http://127.0.0.1:8787/v1`. For the Claude API, start the relay with `--upstream https://api.anthropic.com` and set the base URL of the Anthropic SDK to `http://127.0.0.1:8787`. Your API key travels through the relay to the provider, so run your own relay and always use `--tls` outside of tests.

## Protocol

Every frame is `kind (1 byte)`, `length (varint)`, `payload`.

The edge keeps one connection to the relay. Each request in flight has a stream number. A frame carries no stream number of its own: a `C` frame names the stream of the frames that follow it, in each direction. Both sides start on stream 0. So a session with one request at a time never sends a `C` frame, and a text frame with 5 bytes of text is still 7 bytes. When requests run at the same time, a `C` frame (3 bytes) is sent each time the stream changes. The relay collects the frames of 50 ms into one write, so this is far less than one `C` per frame.

| Kind | Direction | Meaning |
|---|---|---|
| `Q` | edge to relay | Request. Session id and base request id (12 bytes each), then zlib JSON with `p` and `s` (number of shared messages at the start and at the end), `m` (the new messages). `params` and `headers` (the forwarded headers, for example the API key) appear only if they changed. |
| `C` | both | Stream change. The payload is a stream number (varint). The frames that follow belong to this stream. |
| `S` | edge to relay | Resume request `rid` from event number `n`. Sent for every request in flight after the connection was opened again. |
| `K` | edge to relay | The edge gave up the current stream (the app went away). The relay stops sending it. The model still finishes its answer. |
| `P` | both | Ping. The edge sends it after 45 seconds of silence. The relay sends one back. No payload, 2 bytes. |
| `A` | relay to edge | Request or resume accepted. Both sides now remember the request as a possible base. Sent at most 0.25 seconds after `Q` or `S`, together with the first answer frames if they are ready. |
| `M` | relay to edge | Base not known. The edge sends the request in full. |
| `U` | relay to edge | Request not known. The edge sends it again. |
| `H` | relay to edge | Fields that are the same in every stream chunk (id, model, created). Sent once. Not sent for the Anthropic format, where chunks share no top fields. |
| `T` | relay to edge | One text piece as raw UTF-8. The chunk has the same shape as the last `J` chunk that held text. |
| `J` | relay to edge | A chunk with a new shape (role, tool call, finish reason, usage) as compact JSON. The field `@` holds the SSE event name if the provider sent one. The JSON is compressed with one zlib stream per answer, so each chunk can reuse the chunks before it. |
| `E` `X` `R` | relay to edge | End of stream, error, complete non-stream response. An empty `E` tells the edge to write `data: [DONE]`. `E` with the payload `-` ends a stream that has no end marker (Anthropic). |

## Earlier work and what is new

The full survey is in [docs/RELATED.md](docs/RELATED.md). In short:

- **Request delta coding is not new.** [Portway](https://github.com/rath/portway) (September 2026) is an earlier proxy pair that sends each agent request as a delta against an earlier one, also for slow and metered links. [Muka-AI-Trim](https://github.com/Attect/Muka-AI-Trim), [ai-proxy](https://github.com/wow-look-at-my/ai-proxy) and the [IRT draft](https://github.com/codexvn/irt-protocol) do the same. OpenAI's Responses API (WebSocket mode, `previous_response_id`) does it inside the provider, for apps written for that API.
- **Resume is not new.** OpenAI background mode, [Peashoot](https://github.com/Chang-Chia-Chi/Peashoot), Ably AI Transport, Vercel `resumable-stream` and `streamhub` keep an answer alive while the reader is away.
- Eloquent (arXiv 2401.12961) reduces stalls from packet loss in token streaming.
- **What may be new:** the compact stream that learns the chunk shape, and the join of delta requests, a compact stream and resume in one drop-in proxy pair. I found no project that does either. This comes from a web and GitHub search on 23 December 2026, not from a proof. Please tell me if you know one.
- Some earlier tools are ahead of thinwire: they rebuild requests byte for byte with a hash check, and some support the OpenAI Responses format.

After a resume the relay starts with small writes (128 bytes, then twice as much each time). With TLS a write is one record, and a record that is cut in the middle is lost as a whole.

An edge and a relay of version 0.2.0 do not know the frames `C`, `K` and `P`. Update both sides together.

## Limits of version 0.3.0

- OpenAI chat completion requests (`/v1/chat/completions`) and Anthropic Messages requests (`/v1/messages`) only. No Responses API format yet.
- The Anthropic format is tested against the fake provider only, not against the real Claude API.
- Only the headers `Authorization`, `x-api-key`, `anthropic-version` and `anthropic-beta` reach the provider.
- Chunks are rebuilt with the same content but not the same bytes.
- Relay state is in memory. After a relay restart the edge sends the next request in full.
- Not yet tested on a real cellular network.
- All requests share one TCP connection. A lost packet delays every request in flight until TCP repairs it.
- A request that is cut during upload is sent again in full. Only answers resume in the middle.
- A link that dies with no close signal is noticed late: the edge pings after 45 seconds of silence and gives the answer 120 seconds.
- The short TLS handshake after a drop needs Python 3.10 or newer with OpenSSL 3 on the edge. Older versions pay a full handshake after a link that ended with no TLS goodbye. A relay restart also costs one full handshake.
- With TLS every write costs 22 bytes more. The fake provider is fast, so many text pieces share one write. A real model sends text more slowly, so the TLS cost per answer will be higher than in the table. This is not measured yet.
- The TLS numbers come from one machine (Python 3.13, OpenSSL 3.5) and a test certificate chain. A real chain and another OpenSSL version give other handshake sizes.
- Each side remembers the last 32 requests of a session. This is enough for about 16 conversations at the same time. With more, requests lose their base and are sent in full.

## Tests

```
python -m unittest -v
```

## License

MIT
