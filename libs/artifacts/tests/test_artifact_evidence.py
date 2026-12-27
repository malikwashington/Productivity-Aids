"""Tests for artifact_evidence.

The defining behaviour: a record sealed over bytes stops verifying the moment those bytes change, and a
record that was never sealed certifies nothing. Silent success is the failure; every test below would
fail if one of the two were relaxed.

    python3 -B -m unittest discover -s libs/artifacts/tests -t libs/artifacts
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _libpath  # noqa: F401
from artifacts import artifact_evidence as ae
from ground_rules.errors import EmptyInput, InputError, LoneString, Unsatisfied


class TestArtifactEvidence(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.artifact = self.root / "out" / "result.csv"
        self.artifact.parent.mkdir(parents=True)
        self.artifact.write_text("a,b\n1,2\n", encoding="utf-8")
        self.addCleanup(self._tmp.cleanup)

    def test_seal_records_a_relative_path_not_an_absolute_one(self):
        sealed = ae.seal({"verdict": "pass"}, [self.artifact], root=self.root)
        self.assertEqual(list(sealed[ae.ARTIFACTS_KEY]), ["out/result.csv"])
        self.assertNotIn(str(self.root), repr(sealed))

    def test_seal_does_not_mutate_the_caller_record(self):
        record = {"verdict": "pass"}
        ae.seal(record, [self.artifact], root=self.root)
        self.assertNotIn(ae.ARTIFACTS_KEY, record)

    def test_seal_over_zero_artifacts_raises(self):
        with self.assertRaises(ValueError):
            ae.seal({"verdict": "pass"}, [], root=self.root)

    def test_artifact_outside_the_root_raises(self):
        with tempfile.TemporaryDirectory() as other:
            stray = Path(other) / "x.txt"
            stray.write_text("x", encoding="utf-8")
            with self.assertRaises(ValueError):
                ae.seal({}, [stray], root=self.root)

    def test_verify_is_clean_when_nothing_changed(self):
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.assertEqual(ae.verify(sealed, root=self.root), [])

    def test_a_later_mutation_is_caught(self):
        """The defining behaviour: a repair pass after sealing must not go unnoticed."""
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.artifact.write_text("a,b\n1,3\n", encoding="utf-8")
        problems = ae.verify(sealed, root=self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("result.csv", problems[0])

    def test_same_size_different_content_is_caught(self):
        """Size alone is not evidence; equal length must still fail on content."""
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.artifact.write_text("a,b\n9,8\n", encoding="utf-8")
        self.assertEqual(len(ae.verify(sealed, root=self.root)), 1)

    def test_missing_artifact_is_caught(self):
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.artifact.unlink()
        self.assertIn("missing", ae.verify(sealed, root=self.root)[0])

    def test_unsealed_record_certifies_nothing(self):
        self.assertEqual(
            ae.verify({"verdict": "pass"}, root=self.root),
            ["record carries no artifacts block, so it certifies nothing"],
        )

    def test_require_raises_with_every_problem_listed(self):
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.artifact.write_text("changed", encoding="utf-8")
        with self.assertRaises(ae.EvidenceMismatch) as ctx:
            ae.require(sealed, root=self.root)
        self.assertEqual(len(ctx.exception.mismatches), 1)

    def test_timestamp_is_injected_never_read_from_the_clock(self):
        sealed = ae.seal({}, [self.artifact], root=self.root, now="2026-12-21T00:00:00Z")
        self.assertEqual(sealed["sealed_at"], "2026-12-21T00:00:00Z")
        self.assertNotIn("sealed_at", ae.seal({}, [self.artifact], root=self.root))


class TestEscapingTheRoot(unittest.TestCase):
    """b1 D14: a record is untrusted data, and a path in it is read only if it lands under the root."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.root = base / "root"
        self.root.mkdir()
        self.outside = base / "outside.txt"
        self.outside.write_text("secret", encoding="utf-8")
        self.entry = {"sha256": ae.digest(self.outside), "bytes": self.outside.stat().st_size}

    def test_b1_D14_a_dotdot_path_is_a_problem_not_a_file_to_hash(self):
        """The record names a real file with a matching digest, and it is still refused."""
        problems = ae.verify({ae.ARTIFACTS_KEY: {"../outside.txt": self.entry}}, root=self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("outside the root", problems[0])

    def test_b1_D14_an_absolute_path_is_a_problem(self):
        problems = ae.verify({ae.ARTIFACTS_KEY: {str(self.outside): self.entry}}, root=self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("outside the root", problems[0])

    def test_b1_D14_a_symlink_out_of_the_root_is_a_problem(self):
        link = self.root / "link.txt"
        try:
            link.symlink_to(self.outside)
        except OSError:  # a platform without symlinks has nothing to refuse
            return
        problems = ae.verify({ae.ARTIFACTS_KEY: {"link.txt": self.entry}}, root=self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("outside the root", problems[0])

    def test_b1_D14_a_non_dict_entry_is_a_problem_not_an_attribute_error(self):
        problems = ae.verify({ae.ARTIFACTS_KEY: {"ok.json": "abc"}}, root=self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("ok.json", problems[0])

    def test_b1_D14_none_and_list_entries_are_problems_too(self):
        problems = ae.verify({ae.ARTIFACTS_KEY: {"a.json": None, "b.json": [1]}}, root=self.root)
        self.assertEqual(len(problems), 2)

    def test_b1_D14_a_non_string_path_is_a_problem(self):
        self.assertEqual(len(ae.verify({ae.ARTIFACTS_KEY: {7: self.entry}}, root=self.root)), 1)

    def test_a_path_inside_the_root_that_uses_dotdot_still_verifies(self):
        (self.root / "sub").mkdir()
        inside = self.root / "a.txt"
        inside.write_text("x", encoding="utf-8")
        entry = {"sha256": ae.digest(inside), "bytes": 1}
        self.assertEqual(ae.verify({ae.ARTIFACTS_KEY: {"sub/../a.txt": entry}}, root=self.root), [])


class TestBadInput(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.artifact = self.root / "a.txt"
        self.artifact.write_text("x", encoding="utf-8")

    def test_an_empty_artifact_set_is_empty_input(self):
        with self.assertRaises(EmptyInput):
            ae.seal({}, [], root=self.root)

    def test_a_lone_path_string_is_refused(self):
        with self.assertRaises(LoneString):
            ae.seal({}, str(self.artifact), root=self.root)

    def test_a_record_that_is_not_a_mapping_is_input_error_in_verify_and_seal(self):
        for bad in ([], "text", None, 3):
            with self.subTest(record=bad):
                with self.assertRaises(InputError):
                    ae.verify(bad, root=self.root)
                with self.assertRaises(InputError):
                    ae.seal(bad, [self.artifact], root=self.root)

    def test_a_path_that_is_not_a_path_is_input_error(self):
        with self.assertRaises(InputError):
            ae.seal({}, [None], root=self.root)

    def test_a_directory_is_not_an_artifact(self):
        with self.assertRaises(InputError):
            ae.seal({}, [self.root], root=self.root)

    def test_a_non_string_timestamp_is_input_error(self):
        with self.assertRaises(InputError):
            ae.seal({}, [self.artifact], root=self.root, now=1.5)

    def test_an_evidence_mismatch_is_unsatisfied_and_keeps_its_list(self):
        sealed = ae.seal({}, [self.artifact], root=self.root)
        self.artifact.write_text("y", encoding="utf-8")
        with self.assertRaises(Unsatisfied) as caught:
            ae.require(sealed, root=self.root)
        self.assertIsInstance(caught.exception, ae.EvidenceMismatch)
        self.assertEqual(caught.exception.verdict, "fail")
        self.assertEqual(caught.exception.mismatches, ae.verify(sealed, root=self.root))

    def test_digest_of_an_unreadable_file_is_input_error(self):
        with self.assertRaises(InputError):
            ae.digest(self.root / "missing.txt")


class TestGoldenFromTheOldCode(unittest.TestCase):
    """Literals recorded from new-v3 at 6d1ae48 before the move: a stored record keeps verifying."""

    def test_a_sealed_record_is_byte_identical_to_the_one_the_old_code_wrote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "out" / "result.csv"
            artifact.parent.mkdir()
            artifact.write_text("a,b\n1,2\n", encoding="utf-8")
            sealed = ae.seal({"verdict": "pass"}, [artifact], root=root, now="2026-12-21T00:00:00Z")
        self.assertEqual(
            json.dumps(sealed, sort_keys=True),
            '{"artifacts": {"out/result.csv": {"bytes": 8, "sha256": '
            '"492d5ea496056f1a6a6592241032fab764c321596317930b4fa0e1e8bc3b7470"}}, '
            '"sealed_at": "2026-12-21T00:00:00Z", "verdict": "pass"}',
        )

    def test_an_old_record_still_verifies_against_the_same_bytes(self):
        old = {"artifacts": {"out/result.csv": {"bytes": 8, "sha256":
               "492d5ea496056f1a6a6592241032fab764c321596317930b4fa0e1e8bc3b7470"}}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "out").mkdir()
            (root / "out" / "result.csv").write_text("a,b\n1,2\n", encoding="utf-8")
            self.assertEqual(ae.verify(old, root=root), [])


class TestUnsealedConstant(unittest.TestCase):
    def test_an_unsealed_record_gives_exactly_the_unsealed_problem(self):
        self.assertEqual(ae.verify({"verdict": "pass"}, root=Path(".")), [ae.UNSEALED])


if __name__ == "__main__":
    unittest.main()
