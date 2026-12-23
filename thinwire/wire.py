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


def _dictionary(base):
    """The end of the base conversation, used as a compression dictionary.
    Text that the new messages repeat from the old ones then costs almost nothing."""
    return canon(base["messages"])[-32768:]


def encode_request(rid, sid, path, params, messages, auth, base):
    """Encode a chat request as a difference against `base`, an earlier accepted request.

    An agent sends its whole history again on every turn. Here only the messages
    between the shared prefix and the shared suffix travel over the link.
    Layout: sid (12 bytes), base rid (12 bytes), then the compressed head.
    """
    head = {"rid": rid, "path": path}
    new = messages
    if base is None:
        head["params"] = params
        head["auth"] = auth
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
        if base["auth"] != auth:
            head["auth"] = auth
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
                      "messages": head["m"], "auth": head["auth"]}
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
                  "auth": head["auth"] if "auth" in head else base["auth"]}


def split_text(rest):
    """Split a stream chunk into (shape, text).

    The shape is the chunk with its text piece removed. Providers repeat the same
    shape for almost every chunk, whatever extra fields they add, so after the
    first chunk of a shape only the text has to travel.
    Returns (None, None) for a chunk with no single text piece.
    """
    try:
        choices = rest["choices"]
        text = choices[0]["delta"]["content"]
    except (KeyError, IndexError, TypeError):
        return None, None
    if len(choices) != 1 or not isinstance(text, str):
        return None, None
    shape = json.loads(canon(rest))
    shape["choices"][0]["delta"]["content"] = ""
    return shape, text


def fill_text(shape, text):
    chunk = json.loads(canon(shape))
    chunk["choices"][0]["delta"]["content"] = text
    return chunk


def rebuild(head, rest):
    """Put the shared fields back into a chunk. "-" lists shared fields this chunk lacks."""
    chunk = dict(head, **rest)
    for key in chunk.pop("-", []):
        chunk.pop(key, None)
    return chunk
