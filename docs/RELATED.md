# Related work

Survey date: 23 December 2026. Method: web search, GitHub repository search, and reading the source pages. This is a search, not a proof. Projects that I did not find may exist.

## Result first

**Request delta coding for LLM agents is not new. thinwire was not the first.** At least four earlier public projects do it, and two providers do it inside their own API.

- [Portway](https://github.com/rath/portway) (first release 28 September 2026) is the same idea as thinwire's first mechanism. It is a proxy pair. The agent side sends each request as a zstd delta against an earlier request. It names slow and metered links as a use case. It is more mature than thinwire (version 0.9.0, Anthropic and OpenAI Responses formats, Homebrew package).
- [Muka-AI-Trim](https://github.com/Attect/Muka-AI-Trim) (September 2026) is also a proxy pair. It keeps a shared cache of content chunks on both sides and sends references to chunks.
- [ai-proxy](https://github.com/wow-look-at-my/ai-proxy) (November 2026) and the [IRT protocol draft](https://github.com/codexvn/irt-protocol) (December 2026) do the same on the request side.
- [OpenAI WebSocket mode](https://developers.openai.com/api/docs/guides/websocket-mode) (April 2026) and the xAI copy of it let the client send only the new input items.

The old README sentence "I found no project that codes agent requests as deltas" was wrong.

What I did not find:

- A proxy that learns the JSON shape of stream chunks and sends only the text pieces.
- One drop-in proxy pair that joins delta requests, a compact stream and resume.

These two points may still be new. The evidence is weak. It is one day of searching.

## The three mechanisms

- **D** = request delta coding on the client link (send only what is new since an earlier request).
- **C** = compact stream on the client link (remove the repeated JSON around each text piece).
- **R** = resume (the answer keeps arriving at a server while the client link is down, and the client continues from the last piece without a second generation).

## Table

| Name | Date | What it does | D | C | R | Key difference from thinwire |
|---|---|---|---|---|---|---|
| [Portway](https://github.com/rath/portway) | Sep 2026 | Proxy pair. zstd delta against an earlier request body (RFC 9842 frame). | yes | partly | no | Same request idea, byte exact, more formats. No shape coding of the stream. Cancels the answer when the client drops. |
| [Muka-AI-Trim](https://github.com/Attect/Muka-AI-Trim) | Sep 2026 | Proxy pair. Shared chunk cache, sends chunk references. | yes | no | no | Works when history is edited, not only appended. Stream passes through unchanged. |
| [ai-proxy](https://github.com/wow-look-at-my/ai-proxy) | Nov 2026 | Relay that decodes zstd and zstd delta uploads. | yes | no | no | Relay side only. The client must speak its delta headers. |
| [IRT protocol](https://github.com/codexvn/irt-protocol) | Dec 2026 | Draft spec for delta transfer of LLM request bodies. | yes | no | no | A spec and test vectors, no implementation. |
| [Claude Code issue 102929](https://github.com/anthropics/claude-code/issues/102929) | Oct 2026 | Asks Anthropic to accept zstd and cross-turn prefix deltas. | proposal | no | no | A request to the provider, not a tool. |
| [OpenAI WebSocket mode](https://developers.openai.com/api/docs/guides/websocket-mode) | Apr 2026 | Client sends only new input items on one long connection. | yes | no | no | OpenAI Responses API only. App must change. State is lost when the connection closes. |
| [OpenAI conversation state](https://developers.openai.com/api/docs/guides/conversation-state) | 2025 | `previous_response_id` and Conversations keep history on the server. | yes | no | no | OpenAI only. App must change. Needs stored data. |
| [OpenAI background mode](https://developers.openai.com/api/docs/guides/background) | 2025 | Answer keeps running. Client resumes the stream from an event number. | no | no | yes | OpenAI only. App must change. |
| [OpenAI Realtime API](https://developers.openai.com/api/docs/guides/realtime-conversations) | 2024 | Stateful session, client sends new items. | yes | no | not verified | Built for voice. 60 minute sessions. |
| [xAI WebSocket mode](https://docs.grok.com/developers/advanced-api-usage/websocket-mode.md) | 2026 | Same design as OpenAI WebSocket mode. | yes | no | no | xAI only. App must change. |
| [Gemini Interactions API](https://ai.google.dev/gemini-api/docs/interactions) | 2026 | `previous_interaction_id` keeps history on the server. Has a background mode. | yes | no | partly | Google only. App must change. Stream resume not verified. |
| [Gemini Live API sessions](https://ai.google.dev/gemini-api/docs/live-session) | 2025 | Session resume handles for live sessions. | partly | no | partly | Resumes a session, not one answer. Built for audio and video. |
| [Claude Managed Agents](https://platform.claude.com/docs/en/managed-agents/events-and-streaming.md) | 2026 (beta) | Stateful agent sessions. Client sends events and can reconnect. | yes | no | yes | The agent loop runs at Anthropic. Not for an agent on your own device. |
| [Anthropic prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) | 2024 | Cheaper and faster reads of a repeated prefix. | no | no | no | Saves cost. The client still uploads everything. |
| [Peashoot](https://github.com/Chang-Chia-Chi/Peashoot) | Sep 2026 | Record, replay and stream resume proxy for agent traffic. | no | no | yes | One proxy, not a pair. No byte saving. |
| [Streamweld](https://github.com/satwiksps/streamweld) | Aug 2026 | Resume layer for self-hosted model servers. | no | no | yes | For your own inference servers on Kubernetes. |
| [Robust-AI-Proxy](https://github.com/akumaburn/Robust-AI-Proxy) | 2026 | Retries a stalled upstream stream. | no | no | no | Sends the request again. Fixes the provider side, not the client link. |
| [Ably AI Transport](https://ably.com/docs/ai-transport.md) | 2026 | Hosted channel between your agent backend and browser clients. | no | no | yes | For an app's own backend. Does not proxy provider APIs. |
| [Vercel resumable-stream](https://github.com/vercel/resumable-stream) | 2025 | Library. Stream survives a lost reader. Uses Redis. | no | no | yes | Library inside your backend. |
| [Upstash resumable streams](https://upstash.com/blog/resumable-llm-streams) | Apr 2025 | Pattern with Redis streams. | no | no | yes | Backend pattern. A reconnect replays from the start. |
| [streamhub](https://github.com/gtoxlili/streamhub) | Apr 2026 | Go library for resumable streams on Redis. | no | no | yes | Library inside your backend. |
| [Durable Streams](https://github.com/durable-streams/durable-streams) | Dec 2025 | HTTP protocol for replayable streams with offsets. | no | no | yes | General protocol. No byte saving claimed. |
| [MCP Streamable HTTP](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports) | 2025 | Event ids and `Last-Event-ID` for resuming a stream. | no | no | partly | Between agent and tool server, not agent and model. Optional for servers. |
| [A2A](https://a2a-protocol.org/latest/specification/) | 2025 to 2026 | Tasks keep state on the server. Client can subscribe again. | partly | no | partly | Between agents. Not for model API calls. |
| [AG-UI state deltas](https://docs.ag-ui.com/concepts/state) | 2025 | JSON Patch updates of agent state to a frontend. | no | no | no | Agent to user interface, not agent to model. |
| [LangGraph delta channels](https://www.langchain.com/blog/delta-channels-evolving-agent-runtime) | May 2026 | Saves only new state per step in checkpoints. | no | no | no | Storage, not network. |
| [Eloquent](https://arxiv.org/abs/2401.12961) | 2024 | Repeats unacknowledged tokens in each packet to avoid stalls. | no | no | no | Fights packet loss stalls. Does not shrink data. No full disconnects. |
| [tacc](https://github.com/elijah0528/tacc) | Nov 2025 | Codec that sends model output as token ids. | no | partly | no | A codec library, not a proxy. Weak for streaming by its own README. |
| [io.net blog post](https://io.net/blog/how-we-cut-our-llm-streaming-bandwidth-by-98-with-two-small-changes) | 2026 | Token batching in vLLM and gzip on the stream. | no | partly | no | Done on the provider side. I could read only the summary. |
| [LLMBridge](https://arxiv.org/abs/2410.11857) | Oct 2024 | Cost proxy for users in developing regions. | no | no | no | Saves tokens and money, not bytes on the link. |
| [Headroom](https://github.com/headroomlabs-ai/headroom) | 2026 | Shrinks what the model reads (tool output, history). | no | no | no | Changes the prompt. thinwire does not change the prompt. |
| [Kong AI Gateway](https://developer.konghq.com/ai-gateway/) | n/a | Gateway with prompt compression for token cost. | no | no | no | Token saving on the provider side. |
| [LiteLLM](https://docs.litellm.ai/docs/simple_proxy), [Portkey](https://portkey.ai/docs/product/ai-gateway), [Helicone](https://docs.helicone.ai/gateway/overview), [Bifrost](https://docs.getbifrost.ai/overview) | n/a | Gateways: routing, keys, caching, logs. | no | no | no | Their feature pages list none of the three. |
| [Cloudflare AI Gateway WebSockets](https://developers.cloudflare.com/ai-gateway/usage/websockets-api/) | beta | One long connection to the gateway. | no | no | no | Saves handshakes only. |
| [OpenRouter streaming](https://openrouter.ai/docs/api/reference/streaming) | n/a | Normal stream with keep-alive comments. | no | no | no | No resume and no compact format on its page. |
| [RFC 9842](https://www.rfc-editor.org/rfc/rfc9842.html) | Sep 2025 | Shared dictionaries for brotli and zstd in HTTP. | building block | no | no | Defined for responses. Portway reuses its frame for requests. |
| [RFC 3229](https://www.rfc-editor.org/rfc/rfc3229.html) | Jan 2002 | Delta encoding for HTTP responses. | no | no | no | Responses to GET only. Requests are out of its scope. |
| [QUIC, RFC 9000](https://www.rfc-editor.org/rfc/rfc9000.html) | May 2021 | Connection migration and 0-RTT. | no | no | no | Keeps a connection alive across network changes. Does not shrink data. |
| [mosh](https://mosh.org/) | 2012 | Syncs terminal state over UDP, survives roaming. | no | no | partly | The model for thinwire. For terminals, not APIs. |
| [SMS-LLM](https://bernardvantonder.github.io/SMS-LLM) | 2024 | Proposal: LLM access over SMS for basic phones. | no | no | no | Different channel. Chat only, no agents. |
| [Arapai](https://arxiv.org/abs/2603.03339) | Mar 2026 | Offline tutor with a small model on the device. | no | no | no | Avoids the network. No cloud model. |

Dates without a day are approximate. For the provider features, some years come from my memory and not from the page.

## Notes per item

### Closest: request delta proxies

**Portway.** [github.com/rath/portway](https://github.com/rath/portway). Created 25 September 2026, version 0.1.0 on 28 September, version 0.9.0 on 18 December (dates from its changelog and from GitHub search). Written in Rust, MIT license. A sender runs next to the agent. A receiver runs on a host you control. The sender keeps up to eight confirmed request bodies and picks the one with the longest shared prefix as the dictionary. The receiver answers with the SHA-256 of what it stored, and the sender uses a base only if the hash matches. Its own benchmark shows about 1 KiB per turn when each turn adds 4 KiB to a large context. It supports Anthropic Messages, OpenAI Responses and any HTTP API with a finite body. Stream: it can decode and encode responses again with a normal content coding and it counts the bytes saved on the download. It does not code the chunk shape. Resume: no. Its protocol page says that when the client drops, it waits up to 2 seconds and then cancels the answer. I verified these points in its README, `docs/protocol.md` and `CHANGELOG.md`.

**Muka-AI-Trim.** [github.com/Attect/Muka-AI-Trim](https://github.com/Attect/Muka-AI-Trim). Created 23 September 2026 (GitHub search). README in Chinese. Two processes, one on the laptop and one on a proxy machine. It splits each request into raw byte parts and references to chunks named by a BLAKE3 hash. Both sides keep the chunks in memory. It reports 776 bytes on the link for a 125 KB request in a steady session. It rebuilds the request byte for byte and checks a hash before it forwards. It supports chat completions, Responses and Anthropic Messages. The stream is forwarded chunk by chunk with no change. I found no resume in its README.

**ai-proxy.** [github.com/wow-look-at-my/ai-proxy](https://github.com/wow-look-at-my/ai-proxy), first pull request [merged 9 November 2026](https://github.com/wow-look-at-my/ai-proxy/pull/1). Go, MIT license. Its README describes it as a relay that makes "a slow link cheap to use". The relay never parses the body. It only undoes zstd or a zstd delta that the client applied. The client names the base by SHA-256. A missing base gives status 409 and the client sends in full. It is the relay half only. The client must add the delta headers itself. No stream change and no resume.

**IRT (Incremental Request Transfer).** [github.com/codexvn/irt-protocol](https://github.com/codexvn/irt-protocol). Created 5 December 2026. README in Chinese. A draft protocol with test vectors and no SDK. The client sends the difference to the last request body, by vcdiff or by zstd with a dictionary. It defines HTTP headers and WebSocket frames. Its README reports, on real request logs, a median of 207 KiB per body, 51.4 KiB with plain zstd and 0.5 KiB with the earlier body as dictionary.

**Claude Code issue 102929.** [github.com/anthropics/claude-code/issues/102929](https://github.com/anthropics/claude-code/issues/102929). Opened 17 October 2026. A user asks Anthropic to accept zstd bodies and proposes a delta against the previous request. The user measured about 1 to 2 percent of the raw size with this delta. The issue also says that the Anthropic API accepts gzip request bodies. An older issue, [90457](https://github.com/anthropics/claude-code/issues/90457), reports a test where gzip bodies returned status 200 and zstd bodies returned 400. This is a user test, not a statement from Anthropic.

### Provider features

**OpenAI WebSocket mode.** [Guide](https://developers.openai.com/api/docs/guides/websocket-mode), [engineering post of 22 April 2026](https://openai.com/index/speeding-up-agentic-workflows-with-websockets). The client keeps one connection and sends `previous_response_id` with only the new input items. This is request delta coding done by the provider. Limits that matter on a weak link: the state lives in the memory of one connection, a connection lasts at most 60 minutes, and after a drop the client must send the full context again unless the response was stored. The stream events are unchanged. The post gives latency inside OpenAI as the reason, not client bandwidth. Covers D for one provider and one API format, and the app must be written for it.

**OpenAI conversation state.** [Guide](https://developers.openai.com/api/docs/guides/conversation-state). With `previous_response_id` or a conversation object, the client sends only the new input over plain HTTP. Earlier tokens are still billed. Responses are stored for 30 days by default. Covers D. Needs stored data and app changes.

**OpenAI background mode.** [Guide](https://developers.openai.com/api/docs/guides/background). The answer keeps running when the connection drops. The client asks for the stream again with `starting_after` set to the last event number. Covers R. Together with conversation state, one provider already gives D and R to an app that is written for the Responses API.

**OpenAI Realtime API.** [Guide](https://developers.openai.com/api/docs/guides/realtime-conversations). The session holds the conversation on the server. Sessions last 60 minutes. I could not verify resume after a drop.

**xAI WebSocket mode.** [Docs](https://docs.grok.com/developers/advanced-api-usage/websocket-mode.md). Same design as OpenAI. Connection limit 59 minutes.

**Gemini Interactions API.** [Docs](https://ai.google.dev/gemini-api/docs/interactions). `previous_interaction_id` lets the server load the history. Tools and system instruction must be sent again each turn. It has a background mode. I could not verify stream resume from an event id on that page.

**Gemini Live API.** [Docs](https://ai.google.dev/gemini-api/docs/live-session). A connection lasts about 10 minutes. Resume handles stay valid for 2 hours. It resumes the session, not a half-received answer. Built for audio and video.

**Anthropic.** [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) saves cost and server time, and the client still sends the full prompt. [Managed Agents](https://platform.claude.com/docs/en/managed-agents/events-and-streaming.md) (beta) keep the session at Anthropic, so the client sends only new events and can reconnect with the event history. That removes the problem by moving the agent loop to the provider.

### Resumable streams

**Peashoot.** [github.com/Chang-Chia-Chi/Peashoot](https://github.com/Chang-Chia-Chi/Peashoot). Created 12 September 2026. Kotlin. A single proxy in front of Anthropic and OpenAI formats. When the client drops, the proxy keeps the answer for a time window. When the client sends the same request again, the proxy serves the stored answer and makes no second provider call. This is thinwire's resume idea in a drop-in proxy for provider APIs. Differences: the client repeats the full request to resume, and nothing reduces bytes. The README says its resume demo was not yet run against a real client.

**Streamweld.** [github.com/satwiksps/streamweld](https://github.com/satwiksps/streamweld). Created 22 August 2026. Go. Each generation gets an id and a journal. A reader resumes with `Last-Event-ID`. A lost reader does not stop the generation. For self-hosted inference servers.

**Robust-AI-Proxy.** [github.com/akumaburn/Robust-AI-Proxy](https://github.com/akumaburn/Robust-AI-Proxy). Detects a stalled provider and sends the request again. It is retry, not resume.

**Ably AI Transport.** [Docs](https://ably.com/docs/ai-transport.md). A hosted channel that carries your agent's output to browser clients. A client that lost its connection continues from a stored position. It does not call or proxy the model provider.

**Vercel resumable-stream.** [github.com/vercel/resumable-stream](https://github.com/vercel/resumable-stream). A library for an app backend. The producer runs to the end even if the first reader leaves. Needs Redis.

**Upstash.** [Blog post, 14 April 2025](https://upstash.com/blog/resumable-llm-streams). A backend pattern with Redis streams. The generator is not tied to a client connection.

**streamhub.** [github.com/gtoxlili/streamhub](https://github.com/gtoxlili/streamhub). Go library. Redis streams keep the chunks so that a subscriber can replay what it missed.

**Durable Streams.** [github.com/durable-streams/durable-streams](https://github.com/durable-streams/durable-streams). An HTTP protocol from Electric for ordered streams that a reader can resume by offset. Lists LLM token streams as a use case.

**Cloudflare Agents resumable streaming.** [Docs](https://developers.cloudflare.com/agents/api-reference/resumable-streaming/). I could not open this page. Not verified.

### Agent protocols

**MCP.** [Transport spec](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports). A server may give ids to its events. A client may reconnect with `Last-Event-ID` and the server may replay. The spec says a disconnect should not count as a cancel. This is the link between an agent and its tools, so it does not touch the model request.

**A2A.** [Spec](https://a2a-protocol.org/latest/specification/). Tasks hold state on the server. A client continues a task by id and can open a new stream after a network break. This is the link between agents.

**AG-UI and LangGraph.** [AG-UI state](https://docs.ag-ui.com/concepts/state) sends JSON Patch deltas of agent state to a user interface. [LangGraph delta channels](https://www.langchain.com/blog/delta-channels-evolving-agent-runtime) store only the new state per step. Both use the delta idea in another place. Neither changes the request to the model.

### Research and transport

**Eloquent.** [arXiv 2401.12961](https://arxiv.org/abs/2401.12961), SIGCOMM NAIC workshop, August 2024. Each packet carries the new tokens and the tokens that are not yet acknowledged. One lost packet then does not stall the text. It handles packet loss on the downlink only. It does not handle the request size or a full disconnect.

**tacc.** [github.com/elijah0528/tacc](https://github.com/elijah0528/tacc). A codec that sends token ids in a compact integer format. It targets bandwidth-limited links. Its README says the gain is smaller for streamed text. It is a library that both ends must use. It is the nearest thing I found to a compact stream format, but it is not a proxy.

**io.net blog post.** [Link](https://io.net/blog/how-we-cut-our-llm-streaming-bandwidth-by-98-with-two-small-changes). The page summary reports a drop from 364 to 7.5 bytes per token by batching tokens and gzip on the stream. I could read only the summary, not the article body. This is a provider-side change. It shows that plain gzip on the stream is a strong baseline that thinwire has not measured.

**LLMBridge.** [arXiv 2410.11857](https://arxiv.org/abs/2410.11857). A proxy for users in developing regions, with a WhatsApp service. It lowers cost by model choice, context choice and caching. It does not measure bytes on the client link.

**LM4D.** [ACM page](https://dl.acm.org/doi/full/10.1145/3794786.3830731). A paper on access to language models by telephone. I could not open the page. Not verified.

**SMS-LLM and Arapai.** [SMS-LLM](https://bernardvantonder.github.io/SMS-LLM) proposes model access over SMS. [Arapai](https://arxiv.org/abs/2603.03339) runs a small model on the device. Both serve low connectivity users by leaving the normal API path. Neither makes the API path cheaper.

**HTTP mechanisms.** [RFC 9842](https://www.rfc-editor.org/rfc/rfc9842.html) lets an earlier response be the dictionary for a later response. It is written for responses, but Portway uses its zstd frame for requests. [RFC 3229](https://www.rfc-editor.org/rfc/rfc3229.html) defined deltas for GET responses in 2002 and excluded requests. HTTP/2 and HTTP/3 header compression shrink headers only, and LLM request bodies are far larger than the headers (I did not read those RFCs again for this survey). [QUIC](https://www.rfc-editor.org/rfc/rfc9000.html) can move a connection to a new network path and can send data early, but the data stays the same size.

**mosh.** [mosh.org](https://mosh.org/). Syncs the newest screen state over UDP, can skip old frames, and follows the client to a new IP address. thinwire borrows the goal. thinwire runs on TCP and does not roam yet.

### Gateways and data saver tools

I read the feature pages of [LiteLLM](https://docs.litellm.ai/docs/simple_proxy), [Portkey](https://portkey.ai/docs/product/ai-gateway), [Helicone](https://docs.helicone.ai/gateway/overview), [Kong](https://developer.konghq.com/ai-gateway/), [Bifrost](https://docs.getbifrost.ai/overview), [Cloudflare AI Gateway](https://developers.cloudflare.com/ai-gateway/usage/websockets-api/) and [OpenRouter](https://openrouter.ai/docs/api/reference/streaming). None lists a delta for the client link, a compact stream, or a stream resume. They sit near the provider and manage keys, routing, cost and logs. This is a check of overview pages, so a feature deeper in their docs could be missed. [Headroom](https://github.com/headroomlabs-ai/headroom) and Kong's prompt compressor shrink the prompt that the model reads. That saves tokens and it changes the model input. thinwire does not change the model input.

I searched for a data saver proxy of the Opera Mini kind for LLM APIs and found none besides the delta proxies above.

### Searches with no useful result

GitHub repository searches for "mosh llm", "llm 2g", "llm proxy slow network", "llm unreliable network resume", "claude code slow connection proxy", "llm proxy mobile data saver", "sse compaction proxy" and "zstd dictionary llm proxy" gave no project of this kind. The useful queries were "llm delta proxy", "llm request delta compression", "openai proxy bandwidth" and "llm stream resume proxy".

## What is new in thinwire and what is not

**Not new**

- Request delta coding for agent traffic. Portway, Muka-AI-Trim, ai-proxy and IRT did it before thinwire. OpenAI, xAI and Google offer it inside their stateful APIs.
- A proxy pair for slow and metered links. Portway and Muka-AI-Trim have the same shape and name the same use case.
- Resume without a second generation. OpenAI background mode, Peashoot, Streamweld and several libraries do it.
- thinwire's request numbers are in the same range as the earlier tools. thinwire sends about 700 bytes per turn in its own benchmark. Portway reports about 1 KiB and Muka-AI-Trim reports 776 bytes, each on its own benchmark. The benchmarks differ, so this is not a ranking.

**Earlier tools are ahead of thinwire in some points**

- They rebuild the request byte for byte and check a hash before they forward it. thinwire rebuilds the same content but not the same bytes, and has no hash check.
- They support the Anthropic and Responses formats. thinwire supports chat completions only.
- Portway and IRT use zstd with a long window. thinwire uses zlib, which can look back only 32 KiB in its dictionary.
- Muka-AI-Trim still saves bytes when the agent edits or shortens its history.

**Possibly new (weak evidence, one day of search)**

- Compact stream by learning the chunk shape in a proxy. I found no project that does this. The nearest are tacc (a token id codec) and gzip on the stream. thinwire has not yet measured itself against gzip or zstd on the stream, so the real gain over that simple baseline is unknown.
- All three mechanisms in one drop-in proxy pair for provider APIs. Portway and Muka-AI-Trim do D only. Peashoot does R only. OpenAI gives D and R, but only for its own API and only for apps written for it.
- Resume across the thin link by frame number inside the same proxy pair that does the delta, so a resume costs a few bytes and not a full request.

**Honest summary.** thinwire is a new combination of known parts, and one part (the compact stream) may be new. Its main idea, the request delta, was published by others three months earlier. A fair README must say this and name Portway first.

## Ideas from earlier work that thinwire should adopt

- **Hash check of the rebuilt request** (Portway, Muka-AI-Trim, IRT): a wrong prompt must never reach the provider, and a full resend is the safe fallback.
- **Byte exact rebuild without parsing JSON again** (Muka-AI-Trim, ai-proxy): keeps the provider's prompt cache safe and makes every API format work.
- **zstd with the earlier body as dictionary and a long window** (Portway, IRT, issue 102929): zlib sees only 32 KiB of the old conversation.
- **The RFC 9842 `dcz` frame for the delta** (Portway): a standard frame lets other tools and future providers decode it.
- **Content chunks named by hash** (Muka-AI-Trim): saves bytes when the agent compacts or edits history, where a prefix delta fails.
- **Stored bases kept apart per API key** (Portway, ai-proxy): one user must not decode against another user's conversation.
- **Anthropic Messages and OpenAI Responses formats** (all three delta proxies): most coding agents use these, not chat completions.
- **Shadow mode and replay of recorded traffic** (Muka-AI-Trim): lets a user measure the saving on real sessions before trusting the tool.
- **A gzip or zstd stream as a benchmark baseline** (io.net post, Portway): shows how much the shape coding adds over plain compression.
- **A benchmark against Portway and Muka-AI-Trim on the same session**: the only fair way to compare.
- **Optional padding of text frames** ([OpenAI stream obfuscation field](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events)): OpenAI pads chunks against a side channel on chunk sizes, and thinwire's bare text frames remove that padding.
- **Repeat unacknowledged tokens in each packet** (Eloquent): useful if thinwire moves to UDP or QUIC, where one lost packet should not stall the text.
- **Roaming across IP changes** (mosh, QUIC connection migration): a phone that changes network should keep its session without a new handshake.
- **A time window and clear rules for resume** (Peashoot, Streamweld): say how long an answer is kept and when a repeat counts as a new request.
- **Keep-alive frames during silence** (Peashoot, OpenRouter): a long thinking pause should not look like a dead link.
