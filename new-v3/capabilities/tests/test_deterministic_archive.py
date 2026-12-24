"""Tests for deterministic_archive.

The defining behaviour: identical contents give identical bytes regardless of insertion order, and
regardless of when the build ran. Every assertion here corresponds to one source of nondeterminism
that is invisible in the extracted output -- which is why two builds disagree and nobody can say why.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import io
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import deterministic_archive as da  # noqa: E402

ENTRIES = {"application.py": b"print('hi')\n", "Procfile": b"web: run\n"}


def read(data):
    return zipfile.ZipFile(io.BytesIO(data))


class TestByteIdentity(unittest.TestCase):
    def test_the_same_contents_give_the_same_bytes(self):
        """The defining behaviour."""
        self.assertEqual(da.build(ENTRIES), da.build(dict(ENTRIES)))

    def test_insertion_order_does_not_change_the_bytes(self):
        """Directory iteration order is filesystem- and platform-dependent."""
        forward = da.build({"a.py": b"x", "b.py": b"y"})
        reverse = da.build({"b.py": b"y", "a.py": b"x"})
        self.assertEqual(forward, reverse)

    def test_entries_are_written_in_sorted_order(self):
        names = read(da.build({"z.py": b"1", "a.py": b"2"})).namelist()
        self.assertEqual(names, ["a.py", "z.py"])

    def test_different_contents_give_different_bytes(self):
        self.assertNotEqual(da.build({"a.py": b"x"}), da.build({"a.py": b"y"}))

    def test_the_digest_is_stable(self):
        self.assertEqual(da.digest(da.build(ENTRIES)), da.digest(da.build(ENTRIES)))


class TestTimestampsArePinned(unittest.TestCase):
    def test_every_entry_carries_the_fixed_epoch(self):
        """A fresh checkout stamps every file with today, so the digest would change daily."""
        for info in read(da.build(ENTRIES)).infolist():
            self.assertEqual(info.date_time, da.ZIP_EPOCH)

    def test_the_epoch_is_representable(self):
        """Zip's epoch starts at 1980; a common attempt at 'zero' is out of range."""
        self.assertEqual(da.ZIP_EPOCH[0], 1980)


class TestStoredNotCompressed(unittest.TestCase):
    def test_entries_are_stored(self):
        """The same compression level can emit different bytes from a different zlib build."""
        for info in read(da.build(ENTRIES)).infolist():
            self.assertEqual(info.compress_type, zipfile.ZIP_STORED)


class TestPermissionsAndSystem(unittest.TestCase):
    def test_files_default_to_0644(self):
        for info in read(da.build(ENTRIES)).infolist():
            self.assertEqual(info.external_attr, da.MODE_FILE)

    def test_named_entries_become_executable(self):
        archive = read(da.build({"run.sh": b"#!/bin/sh\n"}, executable=["run.sh"]))
        self.assertEqual(archive.infolist()[0].external_attr, da.MODE_EXECUTABLE)

    def test_the_creating_system_is_pinned(self):
        """So a build on another platform produces the same header."""
        for info in read(da.build(ENTRIES)).infolist():
            self.assertEqual(info.create_system, da.UNIX_SYSTEM)

    def test_naming_an_executable_that_is_not_an_entry_raises(self):
        with self.assertRaises(ValueError) as caught:
            da.build(ENTRIES, executable=["missing.sh"])
        self.assertIn("missing.sh", str(caught.exception))


class TestLineEndings(unittest.TestCase):
    def test_crlf_sources_give_the_same_bytes_as_lf(self):
        """A checkout with CRLF translation would otherwise change the digest."""
        self.assertEqual(
            da.build({"a.py": b"one\ntwo\n"}), da.build({"a.py": b"one\r\ntwo\r\n"})
        )

    def test_lone_cr_is_normalised_too(self):
        self.assertEqual(da.build({"a.py": b"one\ntwo"}), da.build({"a.py": b"one\rtwo"}))

    def test_normalisation_can_be_disabled_for_binary_entries(self):
        """Rewriting bytes inside an image or a nested archive corrupts it."""
        binary = bytes([0x89, 0x50, 0x0D, 0x0A, 0x1A, 0x0A])
        archive = read(da.build({"logo.png": binary}, normalise_newlines=False))
        self.assertEqual(archive.read("logo.png"), binary)

    def test_with_normalisation_on_binary_content_is_altered(self):
        """Documented consequence, asserted so the flag's purpose is not forgotten."""
        binary = bytes([0x89, 0x50, 0x0D, 0x0A])
        archive = read(da.build({"logo.png": binary}))
        self.assertNotEqual(archive.read("logo.png"), binary)


class TestEntryNames(unittest.TestCase):
    def test_a_backslash_is_refused(self):
        """It is part of the name, not a separator: it unpacks as a file with a backslash in it."""
        with self.assertRaises(ValueError) as caught:
            da.build({"deploy\\app.py": b"x"})
        self.assertIn("forward slashes", str(caught.exception))

    def test_an_absolute_name_is_refused(self):
        with self.assertRaises(ValueError):
            da.build({"/etc/passwd": b"x"})

    def test_a_traversal_segment_is_refused(self):
        with self.assertRaises(ValueError):
            da.build({"../outside.py": b"x"})

    def test_an_empty_name_is_refused(self):
        with self.assertRaises(ValueError):
            da.build({"": b"x"})

    def test_a_nested_forward_slash_path_is_allowed(self):
        self.assertEqual(read(da.build({"pkg/mod.py": b"x"})).namelist(), ["pkg/mod.py"])


class TestTypeDiscipline(unittest.TestCase):
    def test_text_content_is_refused(self):
        with self.assertRaises(TypeError) as caught:
            da.build({"a.py": "text"})
        self.assertIn("a.py", str(caught.exception))

    def test_bytearray_is_accepted(self):
        self.assertEqual(da.build({"a.py": bytearray(b"x")}), da.build({"a.py": b"x"}))

    def test_an_empty_archive_is_valid(self):
        self.assertEqual(read(da.build({})).namelist(), [])


class TestRoundTrip(unittest.TestCase):
    def test_contents_survive(self):
        archive = read(da.build(ENTRIES))
        self.assertEqual(archive.read("application.py"), b"print('hi')\n")
        self.assertEqual(archive.read("Procfile"), b"web: run\n")


if __name__ == "__main__":
    unittest.main()
