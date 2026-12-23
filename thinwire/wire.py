"""Frame format and request delta coding shared by the edge and the relay."""
import json
import zlib


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def unvarint(data):
    n = shift = 0
    for c in data:
        n |= (c & 0x7F) << shift
        shift += 7
    return n


def frame(kind, payload=b""):
    return kind + varint(len(payload)) + payload


def send(sock, kind, payload=b""):
    sock.sendall(frame(kind, payload))


def recv(f):
    kind = f.read(1)
    if not kind:
        raise ConnectionError("link closed")
    n = shift = 0
    while True:
        c = f.read(1)
        if not c:
            raise ConnectionError("link closed")
        n |= (c[0] & 0x7F) << shift
        shift += 7
        if not c[0] & 0x80:
            break
    payload = f.read(n)
    if len(payload) != n:
        raise ConnectionError("link closed")
    return kind, payload


NO_BASE = "0" * 12
FORWARD = ("Authorization", "x-api-key", "anthropic-version", "anthropic-beta")   # headers the provider needs


def _dictionary(base):
    """The end of the base conversation, used as a compression dictionary.
    Text that the new messages repeat from the old ones then costs almost nothing."""
    return canon(base["messages"])[-32768:]


def encode_request(rid, sid, path, params, messages, headers, base):
    """Encode a chat request as a difference against `base`, an earlier accepted request.
    `headers` is the dict of forwarded headers (API key, API version).

    An agent sends its whole history again on every turn. Here only the messages
    between the shared prefix and the shared suffix travel over the link.
    Layout: sid (12 bytes), base rid (12 bytes), then the compressed head.
    """
    head = {"rid": rid, "path": path}
    new = messages
    if base is None:
        head["params"] = params
        head["headers"] = headers
        comp = zlib.compressobj(9)
    else:
        old = base["messages"]
        limit = min(len(old), len(messages))
        p = 0
        while p < limit and old[p] == messages[p]:
            p += 1
        s = 0
        while s < limit - p and old[-1 - s] == messages[-1 - s]:
            s += 1
        head.update(p=p, s=s)
        new = messages[p:len(messages) - s]
        if base["params"] != params:
            head["params"] = params
        if base["headers"] != headers:
            head["headers"] = headers
        comp = zlib.compressobj(9, zdict=_dictionary(base))
    head["m"] = new
    prefix = (sid + (base["rid"] if base else NO_BASE)).encode()
    return prefix + comp.compress(canon(head)) + comp.flush()


def request_sid(payload):
    return payload[:12].decode()


def decode_request(payload, store):
    """Return (head, entry). entry is None when the base request is not known here."""
    sid, b = payload[:12].decode(), payload[12:24].decode()
    if b == NO_BASE:
        head = json.loads(zlib.decompress(payload[24:]))
        head["sid"] = sid
        return head, {"rid": head["rid"], "params": head["params"],
                      "messages": head["m"], "headers": head["headers"]}
    base = store.get(b)
    if base is None:
        return {"sid": sid}, None
    de = zlib.decompressobj(zdict=_dictionary(base))
    head = json.loads(de.decompress(payload[24:]) + de.flush())
    head["sid"] = sid
    old, p, s = base["messages"], head["p"], head["s"]
    messages = old[:p] + head["m"] + (old[len(old) - s:] if s else [])
    return head, {"rid": head["rid"],
                  "params": head["params"] if "params" in head else base["params"],
                  "messages": messages,
                  "headers": head["headers"] if "headers" in head else base["headers"]}


# Where the text piece of a stream chunk sits, for each stream format.
TEXT_PATHS = (("choices", 0, "delta", "content"),   # OpenAI chat completions
              ("delta", "text"),                    # Anthropic text_delta
              ("delta", "partial_json"),            # Anthropic input_json_delta (tool input)
              ("delta", "thinking"))                # Anthropic thinking_delta


def _holder(obj, path):
    """The dict that holds the text piece at `path`, or None if the chunk has none."""
    for key in path[:-1]:
        if key == 0:
            if not isinstance(obj, list) or len(obj) != 1:
                return None
        elif not isinstance(obj, dict) or key not in obj:
            return None
        obj = obj[key]
    return obj if isinstance(obj, dict) and isinstance(obj.get(path[-1]), str) else None


def split_text(rest):
    """Split a stream chunk into (shape, text).

    The shape is the chunk with its text piece removed, and the path of that piece.
    Providers repeat the same shape for almost every chunk, whatever extra fields
    they add, so after the first chunk of a shape only the text has to travel.
    The SSE event name ("@") is a field of the chunk here, so it is part of the shape.
    Returns (None, None) for a chunk with no single text piece.
    """
    for path in TEXT_PATHS:
        holder = _holder(rest, path)
        if holder is not None:
            blank = json.loads(canon(rest))
            _holder(blank, path)[path[-1]] = ""
            return (path, blank), holder[path[-1]]
    return None, None


def fill_text(shape, text):
    path, blank = shape
    chunk = json.loads(canon(blank))
    _holder(chunk, path)[path[-1]] = text
    return chunk


def rebuild(head, rest):
    """Put the shared fields back into a chunk. "-" lists shared fields this chunk lacks."""
    chunk = dict(head, **rest)
    for key in chunk.pop("-", []):
        chunk.pop(key, None)
    return chunk


TAIL = b"\x00\x00\xff\xff"   # every sync flush ends with these bytes, so they do not travel


def packer():
    """Compress the `J` chunks of one stream. Each chunk can use the ones before it,
    so field names that come back in every chunk cost little after the first time."""
    comp = zlib.compressobj(9, zlib.DEFLATED, -15)
    return lambda data: (comp.compress(data) + comp.flush(zlib.Z_SYNC_FLUSH))[:-4]


def unpacker():
    de = zlib.decompressobj(-15)
    return lambda data: de.decompress(data + TAIL)
