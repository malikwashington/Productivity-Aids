"""Build small vbaProject.bin files for tests: an MS-CFB compound file (version 3,
512-byte sectors, one FAT sector, a mini stream for streams under 4096 bytes) holding a
VBA storage with a `dir` stream and one stream per module.

Only what the reader needs is written. Siblings in a storage are chained through their
right pointers (a valid, if unbalanced, red-black tree with every node black), and the
compression helper writes only literals and raw chunks, never back-references.
"""
from __future__ import annotations

import struct

SECTOR = 512
MINI_SECTOR = 64
MINI_CUTOFF = 4096
FREE, END, FAT_SECT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD
NO_STREAM = 0xFFFFFFFF
SIGNATURE = bytes.fromhex("D0CF11E0A1B11AE1")


def compress(data: bytes) -> bytes:
    """A CompressedContainer (MS-OVBA 2.4.1) that decompresses to `data`: full 4096-byte
    blocks as raw chunks, the remainder as a chunk of literal tokens only. A literal-only
    chunk holds at most 3640 bytes, so a longer remainder is refused."""
    out = bytearray(b"\x01")
    full = len(data) - len(data) % 4096
    for start in range(0, full, 4096):
        out += struct.pack("<H", 0x3000 | 4095) + data[start:start + 4096]
    rest = data[full:]
    if rest:
        body = bytearray()
        for start in range(0, len(rest), 8):
            body += b"\x00" + rest[start:start + 8]
        if len(body) + 2 > 4098:
            raise ValueError("remainder too long for a literal-only chunk")
        out += struct.pack("<H", 0x8000 | 0x3000 | (len(body) + 2 - 3)) + body
    return bytes(out)


def record(record_id: int, body: bytes, size: int | None = None) -> bytes:
    return struct.pack("<HI", record_id, len(body) if size is None else size) + body


def dir_stream(modules, codepage: int = 1252) -> bytes:
    """The decompressed `dir` stream for `modules`, a list of (name, stream name, offset)."""
    encoding = {10000: "mac_roman"}.get(codepage, f"cp{codepage}")
    out = record(0x0001, struct.pack("<I", 1))             # PROJECTSYSKIND: Win32
    out += record(0x0003, struct.pack("<H", codepage))     # PROJECTCODEPAGE
    out += record(0x0009, struct.pack("<IH", 1, 0), size=4)  # PROJECTVERSION: says 4, holds 6
    out += record(0x000F, struct.pack("<H", len(modules)))  # PROJECTMODULES
    for name, stream, offset in modules:
        out += record(0x0019, name.encode(encoding))
        out += record(0x001A, stream.encode(encoding))
        out += record(0x0032, stream.encode("utf-16-le"))
        out += record(0x0031, struct.pack("<I", offset))
        out += record(0x0021, b"")                           # MODULETYPE: procedural
        out += record(0x002B, b"")                           # module terminator
    out += record(0x0010, b"")                               # end of the module list
    return out


def vba_project(sources: dict[str, str], codepage: int = 1252, cache: bytes = b"PCODE") -> bytes:
    """A vbaProject.bin whose modules hold `sources`. Each module stream starts with
    `cache` (standing in for the compiled p-code) and the compressed source follows."""
    encoding = {10000: "mac_roman"}.get(codepage, f"cp{codepage}")
    streams = {}
    entries = []
    for i, (name, source) in enumerate(sources.items()):
        stream = f"M{i}"
        streams[f"VBA/{stream}"] = cache + compress(source.replace("\n", "\r\n").encode(encoding))
        entries.append((name, stream, len(cache)))
    streams["VBA/dir"] = compress(dir_stream(entries, codepage))
    return compound_file(streams)


def compound_file(streams: dict[str, bytes]) -> bytes:
    """A compound file holding `streams`, keyed by path ("VBA/dir", "Big"). Paths have at
    most one storage level."""
    # Directory: root first, then storages, then streams.
    storages = sorted({p.split("/")[0] for p in streams if "/" in p})
    nodes = [{"name": "Root Entry", "type": 5, "parent": None}]
    index = {}
    for s in storages:
        index[s] = len(nodes)
        nodes.append({"name": s, "type": 1, "parent": 0})
    for path, data in streams.items():
        parent, _, name = path.rpartition("/")
        nodes.append({"name": name, "type": 2, "parent": index[parent] if parent else 0, "data": data})
    for node in nodes:
        node.update(left=NO_STREAM, right=NO_STREAM, child=NO_STREAM, start=END, size=0)
    for i, node in enumerate(nodes[1:], start=1):
        parent = nodes[node["parent"]]
        if parent["child"] == NO_STREAM:
            parent["child"] = i
        else:
            last = parent["child"]
            while nodes[last]["right"] != NO_STREAM:
                last = nodes[last]["right"]
            nodes[last]["right"] = i

    # Small streams go into the mini stream, the rest into regular sectors.
    mini_stream, minifat = bytearray(), []
    big = []
    for node in nodes:
        data = node.get("data")
        if data is None:
            continue
        node["size"] = len(data)
        if len(data) < MINI_CUTOFF:
            count = -(-len(data) // MINI_SECTOR)
            first = len(minifat)
            node["start"] = first if count else END
            minifat += [first + k + 1 for k in range(count - 1)] + ([END] if count else [])
            mini_stream += data.ljust(count * MINI_SECTOR, b"\x00")
        else:
            big.append(node)

    def sectors_for(n_bytes):
        return -(-n_bytes // SECTOR)

    n_dir = sectors_for(len(nodes) * 128)
    n_minifat = sectors_for(len(minifat) * 4)
    n_mini = sectors_for(len(mini_stream))
    layout = [("fat", 1), ("dir", n_dir), ("minifat", n_minifat), ("mini", n_mini)]
    layout += [(id(node), sectors_for(node["size"])) for node in big]

    fat, starts, body = [], {}, bytearray()
    for key, count in layout:
        starts[key] = len(fat) if count else END
        if key == "fat":
            fat.append(FAT_SECT)
        else:
            fat += [len(fat) + k + 1 for k in range(count - 1)] + ([END] if count else [])
    if len(fat) > SECTOR // 4:
        raise ValueError("too big for one FAT sector")
    for node in big:
        node["start"] = starts[id(node)]
    nodes[0]["start"] = starts["mini"]
    nodes[0]["size"] = len(mini_stream)

    def padded(data, count, fill=b"\x00"):
        return bytes(data).ljust(count * SECTOR, fill)

    directory = b"".join(_entry(node) for node in nodes)
    body += padded(b"".join(struct.pack("<I", v) for v in fat), 1, b"\xff")
    body += padded(directory, n_dir)
    body += padded(b"".join(struct.pack("<I", v) for v in minifat), n_minifat, b"\xff")
    body += padded(mini_stream, n_mini)
    for node in big:
        body += padded(node["data"], sectors_for(node["size"]))

    header = SIGNATURE + bytes(16)
    header += struct.pack("<HHHHH", 0x003E, 3, 0xFFFE, 9, 6) + bytes(6)
    header += struct.pack("<IIIIIIIII", 0, 1, starts["dir"], 0, MINI_CUTOFF,
                          starts["minifat"], n_minifat, END, 0)
    header += struct.pack("<109I", 0, *([FREE] * 108))
    return header.ljust(SECTOR, b"\x00") + bytes(body)


def _entry(node) -> bytes:
    name = (node["name"] + "\x00").encode("utf-16-le")
    raw = name.ljust(64, b"\x00")
    raw += struct.pack("<HBB", len(name), node["type"], 1)
    raw += struct.pack("<III", node["left"], node["right"], node["child"])
    raw += bytes(16 + 4 + 16)
    raw += struct.pack("<IQ", node["start"], node["size"])
    assert len(raw) == 128
    return raw
