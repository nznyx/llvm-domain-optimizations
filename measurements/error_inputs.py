"""Generate labeled, independently decodable inputs for each parser."""
import gzip
import json
import random
import struct

JSON = {"boost-json", "cjson", "jansson", "json11", "parson", "picojson"}


def corrupt(data, position, replacement):
    return data[:position] + replacement + data[position + 1:]


def fix_frame(body, length_tag=b"9"):
    prefix = b"8=FIX.4.4\x01" + length_tag + b"=" + str(len(body)).encode() + b"\x01" + body
    return prefix + f"10={sum(prefix) % 256:03d}\x01".encode()


def messages(bench, rng):
    n = rng.randrange(1000, 10000)
    word = f"item{n}".encode()
    if bench in JSON:
        good = json.dumps({"item": n, "values": [n, n + 1], "ok": True}).encode()
        return good, good.replace(b"]", b",?]", 1), corrupt(good, 0, b"\xfb")
    if bench == "pugixml":
        good = b"<packet><item>" + word + b"</item></packet>"
        return good, good.replace(b"</packet>", b"</message>"), good[:-1] + b"?"
    if bench == "beast":
        good = b"GET /" + word + b" HTTP/1.1\r\nHost: example.test\r\n\r\n"
        return good, good.replace(b"Host:", b"Host "), good.replace(b"HTTP/1.1", b"HTTP/1.\xff")
    if bench == "fix":
        body = b"35=0\x0149=TEST\x0156=PEER\x0134=" + str(n).encode() + b"\x01"
        good = fix_frame(body)
        return good, fix_frame(body, b"X"), good.replace(b"49=TEST", b"49=UEST")
    if bench == "itch":
        payload = b"S" + b"\x00" * 4 + n.to_bytes(6, "big") + b"O"
        return (len(payload).to_bytes(2, "big") + payload,
                (len(payload)-1).to_bytes(2, "big") + payload[:-1],
                len(payload).to_bytes(2, "big") + corrupt(payload, 0, b"\xd3"))
    if bench == "hpack":
        frame = b"\x00\x00\x00\x01"
        # Static indexed fields require no shared dynamic table.
        return frame + bytes([rng.choice((0x82, 0x84, 0x86, 0x88))]), frame + b"\x80", frame + b"\xc2"
    if bench == "qpack":
        frame = struct.pack(">QI", 4, 3)
        return frame + b"\x00\x00\xd1", frame + b"\x00\x00\xff", frame + b"\x00\x00\x91"
    if bench == "gzip":
        good = gzip.compress((word + b": compressed payload\n") * 16, mtime=0)
        # Pin the OS byte, which gzip.compress sets differently across Python releases.
        good = corrupt(good, 9, b"\x03")
        return good, corrupt(good, 2, b"\x00"), corrupt(good, len(good)-8, bytes([good[-8] ^ 1]))
    if bench == "libcsv":
        good = b'field,"' + word + b'",last\n'
        return good, b'field,"unfinished\n', good.replace(b'",last', b'!,last')
    if bench == "libyaml":
        good = b"packet: [" + word + b", second]\n"
        return good, b"packet: [one, two\n", good.replace(b"]", b"?")
    if bench == "cmake":
        good = b'set(value "' + word + b'")\n'
        return good, b'set(value "unfinished\n', good.replace(b'")', b'x)')
    if bench == "graphviz":
        good = b"digraph { a -> " + word + b"; }\n"
        return good, b"digraph { @ -> b; }\n", good.replace(word, b"@" + word[1:])
    if bench == "jq":
        good = b"." + word + b" | length\n"
        return good, b"~\n", good.replace(b"|", b"~")
    if bench == "libconfig":
        good = b'value = "' + word + b'";\n'
        return good, b"?\n", good.replace(b"=", b"?")
    raise ValueError(f"no error fixtures for {bench}")


def stream(bench, rate, count, seed):
    rng = random.Random(seed)
    order = list(range(count))
    rng.shuffle(order)
    bad_positions = sorted(order[:count * rate // 100])
    bad = {index: 1 + (ordinal % 2) for ordinal, index in enumerate(bad_positions)}
    records = bytearray()
    for index in range(count):
        kind = bad.get(index, 0)
        payload = messages(bench, rng)[kind]
        records.extend(struct.pack("<IB", len(payload), bool(kind)))
        records.extend(payload)
    return bytes(records)


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("benchmark")
    parser.add_argument("--rate", type=int, required=True, choices=range(101), metavar="0..100")
    parser.add_argument("--messages", type=int, default=200)
    parser.add_argument("--seed", type=int, default=20261202)
    args = parser.parse_args()
    if args.messages <= 0 or args.messages % 100:
        parser.error("--messages must be a positive multiple of 100")
    sys.stdout.buffer.write(stream(args.benchmark, args.rate, args.messages, args.seed))
