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
```

- **Request delta coding.** The edge sends only the messages that are new since an earlier request. The relay rebuilds the full request.
- **Compact stream.** The relay removes the repeated JSON around every text piece. The edge puts it back, so your app sees a normal OpenAI stream.
- **Resume.** The relay keeps reading the answer while the link is down. The edge reconnects and continues from the last frame it received. The model never generates twice.

## Measured result

`python -m bench.run` runs a 30-turn coding agent session (120 output tokens per turn, tool results of 2 to 6 KB) against a fake provider that uses the OpenAI stream format. A test link counts the bytes and cuts connections at random points.

| Run | Uplink | Downlink | Cuts | Model generations | Session finished |
|---|---|---|---|---|---|
| Clean link, direct | 1,873,890 B | 1,077,903 B | 0 | 30 | yes |
| Clean link, thinwire | 28,632 B | 38,133 B | 0 | 30 | yes |
| Cut about every 20 KB, direct (200 retries per turn) | 20,940,390 B | 2,104,421 B | 1,128 | 124 | **no** |
| Cut about every 20 KB, thinwire | 30,532 B | 38,204 B | 5 | 30 | yes |
| Cut about every 3 KB, direct (200 retries per turn) | 480,313 B | 77,783 B | 200 | 31 | **no** |
| Cut about every 3 KB, thinwire | 34,761 B | 38,474 B | 26 | 30 | yes |

- Clean link: **65x** less uplink, **28x** less downlink, **44x** less in total.
- Against a client that gzips every request body (258,792 B): still **9x** less uplink. Most providers do not accept gzip request bodies.
- On the bad links the direct client never finishes the session. thinwire finishes it with the same answers and exactly 30 generations.

### Time on a 2G class link

`python -m bench.run slow` runs the same session on a link limited to 60 kbit/s up and 120 kbit/s down (EDGE class).

| Run | Time for the 30 turns | Finished |
|---|---|---|
| Direct | 322.5 s | yes |
| thinwire | 9.2 s | yes |

That is **35x** less waiting on the network. The fake provider answers in about 0.1 s per turn, so this is network time only. A real model adds the same thinking time to both rows.

### What these numbers are

They count TCP payload bytes on a simulated link with a fake provider that uses the OpenAI stream format. They are not yet measured on a real cellular network.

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

Then set the base URL of your app or SDK to `http://127.0.0.1:8787/v1`. Your API key travels through the relay to the provider, so run your own relay and always use `--tls` outside of tests.

## Protocol

Every frame is `kind (1 byte)`, `length (varint)`, `payload`.

| Kind | Direction | Meaning |
|---|---|---|
| `Q` | edge to relay | Request. zlib JSON with `b` (earlier request used as base), `p` and `s` (number of shared messages at the start and at the end), `m` (the new messages). `params` and `auth` appear only if they changed. |
| `S` | edge to relay | Resume request `rid` from event number `n`. |
| `A` | relay to edge | Request accepted. Both sides now remember it as a possible base. |
| `M` | relay to edge | Base not known. The edge sends the request in full. |
| `U` | relay to edge | Request not known. The edge sends it again. |
| `H` | relay to edge | Fields that are the same in every stream chunk (id, model, created). Sent once. |
| `T` | relay to edge | One text piece as raw UTF-8. |
| `J` | relay to edge | Any other chunk (role, tool call, finish reason, usage) as compact JSON. |
| `E` `X` `R` | relay to edge | End of stream, error, complete non-stream response. |

## Earlier work and what is new

- Resumable LLM streams already exist (Ably AI Transport, Vercel `resumable-stream`, `streamhub`). They are libraries for an app's own backend. They do not reduce bytes.
- Eloquent (arXiv 2401.12961) reduces stalls from packet loss in token streaming.
- I found no project that codes agent requests as deltas, or that joins delta requests, a compact stream and resume in one drop-in proxy for metered links. This comes from a short search on 23 December 2026. Please tell me if you know one.

## Limits of version 0.1

- Chat completion requests only (`/v1/chat/completions` format). No Anthropic or Responses API format yet.
- Chunks are rebuilt with the same content but not the same bytes.
- Relay state is in memory. After a relay restart the edge sends the next request in full.
- No coding of repeated text inside a new message yet (for example a file that is read twice).
- Not yet tested on a real cellular network.

## License

MIT
