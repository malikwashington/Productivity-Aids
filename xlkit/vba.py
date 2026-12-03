"""VBA source from the vbaProject.bin inside an .xlsm.

vbaProject.bin is a compound file (MS-CFB): a small FAT file system of storages and
streams. The VBA storage holds a compressed `dir` stream that lists each module's
stream name and the offset where its compressed source starts (MS-OVBA 2.3.4.2).
"""

from __future__ import annotations

import codecs
import struct

CFB_SIGNATURE = bytes.fromhex("D0CF11E0A1B11AE1")
END_OF_CHAIN = 0xFFFFFFFE
NO_STREAM = 0xFFFFFFFF

# Windows code pages that Python does not know as "cp<number>".
CODEPAGES = {
    37: "cp037", 1200: "utf-16-le", 1201: "utf-16-be", 20127: "ascii", 20866: "koi8_r",
    21866: "koi8_u", 20932: "euc_jp", 51932: "euc_jp", 51949: "euc_kr", 54936: "gb18030",
    50220: "iso2022_jp", 52936: "hz", 65001: "utf-8",
    10000: "mac_roman", 10006: "mac_greek", 10007: "mac_cyrillic", 10010: "mac_romanian",
    10029: "mac_latin2", 10079: "mac_iceland", 10081: "mac_turkish", 10082: "mac_croatian",
    28591: "latin_1", 28592: "iso8859_2", 28593: "iso8859_3", 28594: "iso8859_4",
    28595: "iso8859_5", 28596: "iso8859_6", 28597: "iso8859_7", 28598: "iso8859_8",
    28599: "iso8859_9", 28603: "iso8859_13", 28605: "iso8859_15",
}


def codec(codepage: int) -> str:
    """The Python codec for a Windows code page; ValueError if Python has none."""
    name = CODEPAGES.get(codepage, f"cp{codepage}")
    try:
        codecs.lookup(name)
    except LookupError:
        raise ValueError(f"VBA project uses codepage {codepage}, which Python has no codec for") from None
    return name


def decompress(data: bytes) -> bytes:
    """Decompress a CompressedContainer (MS-OVBA 2.4.1): a signature byte, then chunks
    of up to 4096 decompressed bytes, each either stored raw or as literals and
    back-references."""
    if not data or data[0] != 1:
        raise ValueError("not a compressed VBA container")
    out = bytearray()
    pos = 1
    while pos + 2 <= len(data):
        header = struct.unpack_from("<H", data, pos)[0]
        if (header >> 12) & 0b111 != 0b011:
            raise ValueError(f"bad chunk signature at byte {pos}")
        end = min(pos + (header & 0x0FFF) + 3, len(data))
        pos += 2
        chunk_start = len(out)
        if not header & 0x8000:
            out += data[pos:pos + 4096]
            pos = end
            continue
        while pos < end:
            flags = data[pos]
            pos += 1
            for bit in range(8):
                if pos >= end:
                    break
                if not flags >> bit & 1:
                    out.append(data[pos])
                    pos += 1
                    continue
                if pos + 2 > end:
                    raise ValueError(f"truncated copy token at byte {pos}")
                token = struct.unpack_from("<H", data, pos)[0]
                pos += 2
                # The split between offset and length bits widens as the chunk fills,
                # so short offsets early in a chunk leave more bits for the length.
                offset_bits = max((len(out) - chunk_start - 1).bit_length(), 4)
                length_mask = 0xFFFF >> offset_bits
                offset = (token >> (16 - offset_bits)) + 1
                if offset > len(out) - chunk_start:
                    raise ValueError(f"copy token at byte {pos - 2} reaches before its chunk")
                for _ in range((token & length_mask) + 3):
                    out.append(out[-offset])
    return bytes(out)


class CompoundFile:
    """Read-only access to the streams of an MS-CFB file, by path such as 'VBA/dir'."""

    def __init__(self, data: bytes):
        if data[:8] != CFB_SIGNATURE:
            raise ValueError("not a compound file")
        self.data = data
        self.sector_size = 1 << struct.unpack_from("<H", data, 0x1E)[0]
        self.mini_sector_size = 1 << struct.unpack_from("<H", data, 0x20)[0]
        (fat_sectors, first_dir, _, self.mini_cutoff, first_minifat, _,
         first_difat, difat_sectors) = struct.unpack_from("<IIIIIIII", data, 0x2C)

        difat = list(struct.unpack_from("<109I", data, 0x4C))
        sector = first_difat
        for _ in range(difat_sectors):
            entries = struct.unpack_from(f"<{self.sector_size // 4}I", self._sector(sector))
            difat += entries[:-1]
            sector = entries[-1]
        self.fat = []
        for s in difat[:fat_sectors]:
            self.fat += struct.unpack_from(f"<{self.sector_size // 4}I", self._sector(s))

        directory = self._chain(first_dir)
        self.entries = [self._entry(directory, i) for i in range(len(directory) // 128)]
        root = self.entries[0]
        self.mini_stream = self._chain(root["start"])[:root["size"]]
        minifat = self._chain(first_minifat) if first_minifat != END_OF_CHAIN else b""
        self.minifat = list(struct.unpack_from(f"<{len(minifat) // 4}I", minifat))

        self.paths = {}
        self._visited = {0}
        self._walk(root["child"], "")

    def _sector(self, n: int) -> bytes:
        start = (n + 1) * self.sector_size
        return self.data[start:start + self.sector_size]

    def _chain(self, start: int) -> bytes:
        out, seen = bytearray(), set()
        while start != END_OF_CHAIN:
            if start in seen or start >= len(self.fat):
                raise ValueError("broken sector chain")
            seen.add(start)
            out += self._sector(start)
            start = self.fat[start]
        return bytes(out)

    def _mini_chain(self, start: int, size: int) -> bytes:
        out, seen = bytearray(), set()
        while start != END_OF_CHAIN and len(out) < size:
            if start in seen or start >= len(self.minifat):
                raise ValueError("broken mini sector chain")
            seen.add(start)
            offset = start * self.mini_sector_size
            out += self.mini_stream[offset:offset + self.mini_sector_size]
            start = self.minifat[start]
        return bytes(out[:size])

    @staticmethod
    def _entry(directory: bytes, i: int) -> dict:
        raw = directory[i * 128:(i + 1) * 128]
        name_length = struct.unpack_from("<H", raw, 64)[0]
        left, right, child = struct.unpack_from("<III", raw, 68)
        start, size = struct.unpack_from("<IQ", raw, 116)
        return {
            "name": raw[:max(name_length - 2, 0)].decode("utf-16-le"),
            "type": raw[66],
            "left": left, "right": right, "child": child,
            "start": start, "size": size,
        }

    def _walk(self, index: int, prefix: str) -> None:
        """Siblings are stored as a red-black tree, so every node of the tree is a
        member of the same storage."""
        stack = [index]
        while stack:
            i = stack.pop()
            if i == NO_STREAM:
                continue
            if i in self._visited or i >= len(self.entries):
                raise ValueError(f"broken directory tree at entry {i}")
            self._visited.add(i)
            entry = self.entries[i]
            path = prefix + entry["name"]
            self.paths[path] = entry
            stack += [entry["left"], entry["right"]]
            if entry["type"] == 1:
                self._walk(entry["child"], path + "/")

    def read(self, path: str) -> bytes:
        entry = self.paths[path]
        if entry["size"] < self.mini_cutoff:
            return self._mini_chain(entry["start"], entry["size"])
        return self._chain(entry["start"])[:entry["size"]]


def _dir_records(data: bytes):
    pos = 0
    while pos + 6 <= len(data):
        record_id, size = struct.unpack_from("<HI", data, pos)
        # PROJECTVERSION declares a size of 4 but carries 6 bytes.
        if record_id == 0x0009:
            size = 6
        yield record_id, data[pos + 6:pos + 6 + size]
        pos += 6 + size


def read_vba_modules(vba_project: bytes) -> dict[str, str]:
    """Module name to source text, in the order the project lists them. The source
    includes the `Attribute` lines the VBA editor hides."""
    cfb = CompoundFile(vba_project)
    prefix = next((p[:-len("VBA/dir")] for p in cfb.paths if p == "VBA/dir" or p.endswith("/VBA/dir")), None)
    if prefix is None:
        raise ValueError("no VBA/dir stream in the project")
    codepage = 1252
    modules, name, stream, offset = {}, None, None, 0
    for record_id, body in _dir_records(decompress(cfb.read(prefix + "VBA/dir"))):
        if record_id == 0x0003:
            codepage = struct.unpack_from("<H", body)[0]
        elif record_id == 0x0019:
            name = body
        elif record_id == 0x001A:
            stream = body
        elif record_id == 0x0031:
            offset = struct.unpack_from("<I", body)[0]
        elif record_id == 0x002B:
            encoding = codec(codepage)
            source = decompress(cfb.read(prefix + "VBA/" + stream.decode(encoding))[offset:])
            modules[name.decode(encoding)] = source.decode(encoding).replace("\r\n", "\n")
            name, stream, offset = None, None, 0
    return modules
