from __future__ import annotations

import struct
import unittest

from devtools.testkit import assert_matches
from xlkit.tests import cfb
from xlkit.vba import CompoundFile, decompress, read_vba_modules

MODULE = 'Attribute VB_Name = "Module1"\nFunction Double(x)\n    Double = 2 * x\nEnd Function\n'


def hex_bytes(text):
    return bytes.fromhex(text.replace(" ", ""))


class DecompressTest(unittest.TestCase):
    """The three worked examples in MS-OVBA section 3.2."""

    def test_no_compression(self):
        data = hex_bytes("01 19 B0 00 61 62 63 64 65 66 67 68 00 69 6A 6B 6C 6D 6E 6F 70 00 71 72 73 74 75 76 2E")
        assert_matches(self, decompress(data), b"abcdefghijklmnopqrstuv.")

    def test_normal_compression(self):
        data = hex_bytes(
            "01 2F B0 00 23 61 61 61 62 63 64 65 82 66 00 70 61 67 68 69 6A 01 38 08 61 6B 6C 00 20"
            " 6D 6E 6F 70 06 71 02 70 04 00 72 73 74 75 76 10 77 78 79 7A 00 2C"
        )
        assert_matches(self, decompress(data), b"#aaabcdefaaaaghijaaaaaklaaamnopqaaaaaaaaaaaarstuvwxyzaaa")

    def test_maximum_compression(self):
        assert_matches(self, decompress(hex_bytes("01 03 B0 02 61 45 00")), b"a" * 73)

    def test_bad_signature_raises(self):
        with self.assertRaises(ValueError):
            decompress(b"\x00\x19\xb0")

    def test_raw_and_literal_chunks(self):
        data = bytes(range(256)) * 20 + b"tail"
        assert_matches(self, decompress(cfb.compress(data)), data)

    def test_copy_token_reaching_before_the_chunk_raises(self):
        # Regression: a back-reference further back than the chunk's start read from the
        # previous chunk or raised IndexError. Here the token's offset is 16 after one byte.
        with self.assertRaisesRegex(ValueError, "copy token"):
            decompress(hex_bytes("01 03 B0 02 61 00 F0"))

    def test_truncated_copy_token_raises(self):
        with self.assertRaisesRegex(ValueError, "copy token"):
            decompress(hex_bytes("01 03 B0 02 61 45"))


class CompoundFileTest(unittest.TestCase):
    def test_streams_below_and_at_the_mini_stream_cutoff(self):
        small, at_cutoff, large = b"s" * 4095, bytes(range(256)) * 16, b"L" * 5000
        cf = CompoundFile(cfb.compound_file({"A/small": small, "A/at": at_cutoff, "large": large}))
        self.assertEqual(cf.mini_cutoff, 4096)
        self.assertEqual(cf.read("A/small"), small)  # mini stream
        self.assertEqual(cf.read("A/at"), at_cutoff)  # regular FAT chain
        self.assertEqual(cf.read("large"), large)
        self.assertEqual(set(cf.paths), {"A", "A/small", "A/at", "large"})

    def test_directory_cycle_raises(self):
        # Regression: a sibling pointing back at itself looped for ever.
        data = bytearray(cfb.compound_file({"A/x": b"1", "A/y": b"2"}))
        directory = 512 * (1 + 1)  # header, then the FAT sector, then the directory
        entry_y = directory + 3 * 128  # root, A, x, y
        struct.pack_into("<I", data, entry_y + 72, 3)  # y's right sibling is y
        with self.assertRaisesRegex(ValueError, "directory"):
            CompoundFile(bytes(data))

    def test_mini_chain_cycle_raises(self):
        # Regression: a mini FAT chain that loops through a sector past the end of the
        # mini stream added no bytes and never ended.
        data = bytearray(cfb.compound_file({"A/x": b"1" * 100}))
        minifat = 512 * (1 + 1 + 1)  # header, FAT, directory
        struct.pack_into("<I", data, minifat, 5)  # 0 -> 5 -> 5 -> ...; the mini stream has 2 sectors
        struct.pack_into("<I", data, minifat + 5 * 4, 5)
        cf = CompoundFile(bytes(data))
        with self.assertRaisesRegex(ValueError, "mini"):
            cf.read("A/x")


class ReadVbaModulesTest(unittest.TestCase):
    def test_not_a_compound_file_raises(self):
        with self.assertRaises(ValueError):
            read_vba_modules(b"PK\x03\x04 not an OLE file")

    def test_modules_in_project_order(self):
        project = cfb.vba_project({"Module1": MODULE, "Sheet1": 'Attribute VB_Name = "Sheet1"\n'})
        assert_matches(self, read_vba_modules(project),
                       {"Module1": MODULE, "Sheet1": 'Attribute VB_Name = "Sheet1"\n'})
        self.assertEqual(list(read_vba_modules(project)), ["Module1", "Sheet1"])

    def test_module_stream_above_the_mini_stream_cutoff(self):
        source = 'Attribute VB_Name = "Big"\n' + "".join(f"' line {i}\n" for i in range(600))
        project = cfb.vba_project({"Big": source})
        cf = CompoundFile(project)
        self.assertGreaterEqual(cf.paths["VBA/M0"]["size"], 4096)
        assert_matches(self, read_vba_modules(project), {"Big": source})

    def test_mac_roman_codepage(self):
        # Regression: the codec was f"cp{codepage}", and Python has no "cp10000".
        source = 'Attribute VB_Name = "Modulé"\n\' Größe\n'
        project = cfb.vba_project({"Modulé": source}, codepage=10000)
        assert_matches(self, read_vba_modules(project), {"Modulé": source})

    def test_codepage_without_a_python_codec_raises(self):
        project = cfb.vba_project({"Module1": MODULE}, codepage=1252)
        cf = CompoundFile(project)
        directory = decompress(cf.read("VBA/dir")).replace(struct.pack("<HIH", 3, 2, 1252),
                                                          struct.pack("<HIH", 3, 2, 870))
        patched = cfb.compound_file({"VBA/dir": cfb.compress(directory), "VBA/M0": cf.read("VBA/M0")})
        with self.assertRaisesRegex(ValueError, "codepage 870"):
            read_vba_modules(patched)

    def test_project_without_a_dir_stream_raises(self):
        with self.assertRaisesRegex(ValueError, "VBA/dir"):
            read_vba_modules(cfb.compound_file({"VBA/M0": b"x"}))


if __name__ == "__main__":
    unittest.main()
