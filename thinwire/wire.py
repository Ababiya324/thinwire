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


def encode_request(rid, sid, path, params, messages, auth, base):
    """Encode a chat request as a difference against `base`, an earlier accepted request.

    An agent sends its whole history again on every turn. Here only the messages
    between the shared prefix and the shared suffix travel over the link.
    """
    head = {"rid": rid, "sid": sid, "path": path}
    new = messages
    if base is None:
        head["params"] = params
        head["auth"] = auth
    else:
        old = base["messages"]
        limit = min(len(old), len(messages))
        p = 0
        while p < limit and old[p] == messages[p]:
            p += 1
        s = 0
        while s < limit - p and old[-1 - s] == messages[-1 - s]:
            s += 1
        head.update(b=base["rid"], p=p, s=s)
        new = messages[p:len(messages) - s]
        if base["params"] != params:
            head["params"] = params
        if base["auth"] != auth:
            head["auth"] = auth
    head["m"] = new
    return zlib.compress(canon(head), 9)


def decode_request(payload, store):
    """Return (head, entry). entry is None when the base request is not known here."""
    head = json.loads(zlib.decompress(payload))
    if "b" not in head:
        return head, {"rid": head["rid"], "params": head["params"],
                      "messages": head["m"], "auth": head["auth"]}
    base = store.get(head["b"])
    if base is None:
        return head, None
    old, p, s = base["messages"], head["p"], head["s"]
    messages = old[:p] + head["m"] + (old[len(old) - s:] if s else [])
    return head, {"rid": head["rid"],
                  "params": head["params"] if "params" in head else base["params"],
                  "messages": messages,
                  "auth": head["auth"] if "auth" in head else base["auth"]}


def text_only(rest):
    """If a stream chunk carries only a text piece, return the text. Otherwise None."""
    if set(rest) != {"choices"} or len(rest["choices"]) != 1:
        return None
    c = rest["choices"][0]
    if not set(c) <= {"index", "delta", "finish_reason", "logprobs"}:
        return None
    if c.get("index") != 0 or c.get("finish_reason") is not None or c.get("logprobs") is not None:
        return None
    d = c.get("delta")
    if not isinstance(d, dict) or set(d) != {"content"} or not isinstance(d["content"], str):
        return None
    return d["content"]


def text_chunk(text):
    return {"choices": [{"index": 0, "delta": {"content": text},
                         "logprobs": None, "finish_reason": None}]}
