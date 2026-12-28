"""Tests for deterministic_archive.

The defining behaviour: identical contents give identical bytes regardless of insertion order, and
regardless of when the build ran. Every assertion here corresponds to one source of nondeterminism
that is invisible in the extracted output -- which is why two builds disagree and nobody can say why.

    python3 -B -m unittest discover -s libs/artifacts/tests -t libs/artifacts
"""
from __future__ import annotations

import io
import unittest
import zipfile

import _libpath  # noqa: F401
from artifacts import deterministic_archive as da
from ground_rules.canonical import bytes_digest
from ground_rules.errors import InputError, LoneString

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
        self.assertEqual(bytes_digest(da.build(ENTRIES)), bytes_digest(da.build(ENTRIES)))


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
        """A checkout with CRLF translation would otherwise change the digest, for the entries named as text."""
        self.assertEqual(
            da.build({"a.py": b"one\ntwo\n"}, text=["a.py"]),
            da.build({"a.py": b"one\r\ntwo\r\n"}, text=["a.py"]),
        )

    def test_lone_cr_is_normalised_too(self):
        self.assertEqual(da.build({"a.py": b"one\ntwo"}, text=["a.py"]),
                         da.build({"a.py": b"one\rtwo"}, text=["a.py"]))

    def test_an_entry_not_named_as_text_is_stored_as_given(self):
        """Rewriting bytes inside an image or a nested archive corrupts it."""
        binary = bytes([0x89, 0x50, 0x0D, 0x0A, 0x1A, 0x0A])
        archive = read(da.build({"logo.png": binary}))
        self.assertEqual(archive.read("logo.png"), binary)

    def test_with_text_naming_the_entry_binary_content_is_altered(self):
        """Documented consequence, asserted so the parameter's purpose is not forgotten."""
        binary = bytes([0x89, 0x50, 0x0D, 0x0A])
        archive = read(da.build({"logo.png": binary}, text=["logo.png"]))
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
        with self.assertRaises(InputError) as caught:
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


class TestBinaryEntriesAreNotRewritten(unittest.TestCase):
    """b1 D12: normalisation used to be on for every entry, which corrupted a PNG header."""

    PNG = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x0D, 0x00])

    def test_b1_D12_a_binary_entry_is_stored_unchanged_by_default(self):
        self.assertEqual(read(da.build({"img.png": self.PNG})).read("img.png"), self.PNG)

    def test_b1_D12_the_default_leaves_crlf_alone_in_every_entry(self):
        self.assertNotEqual(da.build({"a.py": b"one\r\n"}), da.build({"a.py": b"one\n"}))

    def test_b1_D12_the_boolean_flag_is_gone(self):
        with self.assertRaises(TypeError):
            da.build({"a.py": b"x"}, normalise_newlines=True)

    def test_text_normalises_only_the_named_entries(self):
        archive = read(da.build({"a.py": b"one\r\n", "img.png": self.PNG}, text=["a.py"]))
        self.assertEqual(archive.read("a.py"), b"one\n")
        self.assertEqual(archive.read("img.png"), self.PNG)

    def test_a_text_name_that_is_not_an_entry_is_refused(self):
        """A typo there would silently leave a file unnormalised."""
        with self.assertRaises(InputError) as caught:
            da.build({"a.py": b"x"}, text=["b.py"])
        self.assertIn("b.py", str(caught.exception))

    def test_a_lone_string_for_text_or_executable_is_refused(self):
        with self.assertRaises(LoneString):
            da.build({"a.py": b"x"}, text="a.py")
        with self.assertRaises(LoneString):
            da.build({"a.py": b"x"}, executable="a.py")

    def test_entries_must_be_a_mapping(self):
        for bad in ([("a.py", b"x")], None, "a.py"):
            with self.subTest(entries=bad):
                with self.assertRaises(InputError):
                    da.build(bad)

    def test_an_entry_name_that_is_not_a_string_is_refused(self):
        with self.assertRaises(InputError):
            da.build({1: b"x"})

    def test_the_old_digest_function_is_replaced_by_the_shared_one(self):
        self.assertFalse(hasattr(da, "digest"))


class TestGoldenFromTheOldCode(unittest.TestCase):
    """Archive bytes recorded from new-v3 at 6d1ae48: the same sources still give the same archive."""

    def test_the_two_entry_archive_is_byte_identical(self):
        data = da.build(ENTRIES)
        self.assertEqual(len(data), 239)
        self.assertEqual(bytes_digest(data), "sha256:6f12e56ba206563de3183f0add008914272d1e6a0d879e00d7712de3474deb6e")

    def test_what_the_old_default_normalised_is_the_same_with_text_named(self):
        data = da.build({"run.sh": b"#!/bin/sh\n", "a.py": b"one\r\ntwo\rthree"},
                        executable=["run.sh"], text=["a.py", "run.sh"])
        self.assertEqual(len(data), 217)
        self.assertEqual(bytes_digest(data), "sha256:8866b5af25401db61707c4909e8be4e132b60c3714686d937cee7a2eb78fa8cb")

    def test_what_the_old_flag_off_stored_is_the_new_default(self):
        data = da.build({"logo.png": bytes([0x89, 0x50, 0x0D, 0x0A, 0x1A, 0x0A]), "a.py": b"x"})
        self.assertEqual(len(data), 205)
        self.assertEqual(bytes_digest(data), "sha256:d39194ad5a17322a40cc91fcac5542b8dab5b45d3f080e11c83f6a7c89c3d22b")


if __name__ == "__main__":
    unittest.main()
