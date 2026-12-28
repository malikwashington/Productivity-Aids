import unittest

import _libpath  # noqa: F401
from artifacts.set_manifest import (
    ALTERED,
    COLLIDING,
    EMPTY,
    EXTRA,
    MISSING,
    TAMPERED,
    VERDICT_OF,
    Member,
    SetRecord,
    build,
    require_set,
    verify,
)
from ground_rules.errors import DuplicateName, EmptyInput, InputError, LoneString, Unsatisfied
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

MEMBERS = [
    Member("alpha.zip", "sha256:aaa", 12, "src/alpha"),
    Member("beta.zip", "sha256:bbb", 7, "src/beta"),
]


def record():
    return build(MEMBERS, set_id="release-9", built_from="tree:abcdef")


class SetLevelFailures(unittest.TestCase):
    def test_a_missing_member_is_found_though_every_present_archive_verifies(self):
        # The defining property: per-archive verification is green on a
        # half-published release.
        report = verify(record(), [MEMBERS[0]])
        self.assertEqual(report.of_kind(MISSING)[0].name, "beta.zip")
        self.assertEqual(report.verified, 1)

    def test_an_extra_member_is_found(self):
        observed = MEMBERS + [Member("stale.zip", "sha256:ccc", 3, "src/stale")]
        report = verify(record(), observed)
        defect = report.of_kind(EXTRA)[0]
        self.assertEqual(defect.name, "stale.zip")
        self.assertIn("previous publish", defect.detail)

    def test_a_complete_set_verifies(self):
        report = verify(record(), MEMBERS)
        self.assertTrue(report.ok)
        self.assertEqual(report.verified, 2)


class CollidingSourcePaths(unittest.TestCase):
    def test_two_members_claiming_one_source_path_are_refused_at_build(self):
        members = [
            Member("a.zip", "sha256:aaa", 1, "src/same"),
            Member("b.zip", "sha256:bbb", 1, "src/same"),
        ]
        with self.assertRaises(ValueError) as caught:
            build(members, set_id="r", built_from="t")
        self.assertIn("silently wins", str(caught.exception))

    def test_a_duplicated_member_name_is_refused(self):
        members = [
            Member("a.zip", "sha256:aaa", 1, "src/a"),
            Member("a.zip", "sha256:bbb", 1, "src/b"),
        ]
        with self.assertRaises(ValueError):
            build(members, set_id="r", built_from="t")


class CountsMatterNotJustDigests(unittest.TestCase):
    def test_an_empty_member_is_a_defect_even_with_a_matching_digest(self):
        # The one failure a digest cannot distinguish from success.
        members = [Member("empty.zip", "sha256:eee", 0, "src/empty")]
        built = build(members, set_id="r", built_from="t")
        report = verify(built, members)
        self.assertEqual(report.of_kind(EMPTY)[0].name, "empty.zip")
        self.assertEqual(report.verified, 0)

    def test_a_matching_digest_with_a_different_count_is_altered(self):
        observed = [Member("alpha.zip", "sha256:aaa", 11, "src/alpha"), MEMBERS[1]]
        report = verify(record(), observed)
        defect = report.of_kind(ALTERED)[0]
        self.assertIn("digest matches but the entry count does not", defect.detail)

    def test_a_changed_digest_is_altered(self):
        observed = [Member("alpha.zip", "sha256:zzz", 12, "src/alpha"), MEMBERS[1]]
        report = verify(record(), observed)
        self.assertIn("sha256:aaa", report.of_kind(ALTERED)[0].detail)


class BuildRequirements(unittest.TestCase):
    def test_an_empty_set_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            build([], set_id="r", built_from="t")
        self.assertIn("empty collection", str(caught.exception))

    def test_a_set_must_say_what_it_was_built_from(self):
        with self.assertRaises(ValueError) as caught:
            build(MEMBERS, set_id="r", built_from="")
        self.assertIn("no stated origin", str(caught.exception))

    def test_a_set_must_carry_an_id(self):
        with self.assertRaises(ValueError):
            build(MEMBERS, set_id="", built_from="t")

    def test_a_negative_entry_count_is_refused(self):
        with self.assertRaises(ValueError):
            build([Member("a.zip", "d", -1, "src/a")], set_id="r", built_from="t")


class SetDigest(unittest.TestCase):
    def test_the_digest_is_stable_under_member_ordering(self):
        self.assertEqual(
            build(MEMBERS, set_id="r", built_from="t").set_digest,
            build(list(reversed(MEMBERS)), set_id="r", built_from="t").set_digest,
        )

    def test_the_digest_changes_with_a_member_s_digest(self):
        other = [Member("alpha.zip", "sha256:zzz", 12, "src/alpha"), MEMBERS[1]]
        self.assertNotEqual(
            build(MEMBERS, set_id="r", built_from="t").set_digest,
            build(other, set_id="r", built_from="t").set_digest,
        )

    def test_the_digest_changes_with_the_set_id(self):
        self.assertNotEqual(
            build(MEMBERS, set_id="r1", built_from="t").set_digest,
            build(MEMBERS, set_id="r2", built_from="t").set_digest,
        )

    def test_members_are_stored_in_name_order(self):
        built = build(list(reversed(MEMBERS)), set_id="r", built_from="t")
        self.assertEqual([m.name for m in built.members], ["alpha.zip", "beta.zip"])

    def test_the_total_entry_count_is_available(self):
        self.assertEqual(record().total_entries, 19)


class RequireSet(unittest.TestCase):
    def test_raises_with_the_set_id_and_the_intact_count(self):
        with self.assertRaises(Unsatisfied) as caught:
            require_set(record(), [MEMBERS[0]])
        message = str(caught.exception)
        self.assertIn("release-9", message)
        self.assertIn("1 of 2", message)

    def test_a_complete_set_does_not_raise(self):
        self.assertTrue(require_set(record(), MEMBERS).ok)


class ObservedIsReadByName(unittest.TestCase):
    """b3 7: keyed into a dict, a repeated name let the last copy win and hide a bad one."""

    BAD = Member("alpha.zip", "sha256:BAD", 12, "src/alpha")
    GOOD = MEMBERS[0]

    def test_b3_7_a_duplicated_observed_name_is_refused_whichever_copy_is_first(self):
        for observed in ([self.BAD, self.GOOD, MEMBERS[1]], [self.GOOD, self.BAD, MEMBERS[1]]):
            with self.subTest(first=observed[0].digest):
                with self.assertRaises(DuplicateName) as caught:
                    verify(record(), observed)
                self.assertEqual(caught.exception.names, ("alpha.zip",))

    def test_b3_7_a_changed_source_path_is_altered(self):
        observed = [Member("alpha.zip", "sha256:aaa", 12, "src/elsewhere"), MEMBERS[1]]
        report = verify(record(), observed)
        self.assertFalse(report.ok)
        self.assertIn("source path", report.of_kind(ALTERED)[0].detail)

    def test_b3_7_a_record_edited_after_it_was_built_is_tampered(self):
        built = record()
        edited = built._replace(members=(Member("alpha.zip", "sha256:evil", 12, "src/alpha"), built.members[1]))
        observed = [Member("alpha.zip", "sha256:evil", 12, "src/alpha"), MEMBERS[1]]
        report = verify(edited, observed)
        self.assertFalse(report.ok)
        self.assertEqual(len(report.of_kind(TAMPERED)), 1)

    def test_b3_7_a_changed_digest_field_alone_is_tampered(self):
        report = verify(record()._replace(set_digest="0" * 64), MEMBERS)
        self.assertEqual(len(report.of_kind(TAMPERED)), 1)

    def test_an_untouched_record_is_not_tampered(self):
        self.assertEqual(verify(record(), MEMBERS).of_kind(TAMPERED), ())

    def test_b3_7_observed_members_sharing_a_source_path_collide(self):
        observed = MEMBERS + [Member("copy.zip", "sha256:ccc", 3, "src/alpha")]
        report = verify(record(), observed)
        self.assertEqual({d.name for d in report.of_kind(COLLIDING)}, {"alpha.zip", "copy.zip"})
        self.assertFalse(report.ok)

    def test_observed_must_hold_members(self):
        for bad in ("alpha.zip", ["alpha.zip"], [None], {"alpha.zip": 1}, None):
            with self.subTest(observed=bad):
                with self.assertRaises(InputError):
                    verify(record(), bad)

    def test_a_record_that_is_not_a_set_record_is_refused(self):
        with self.assertRaises(InputError):
            verify({"set_id": "r"}, MEMBERS)

    def test_a_record_with_no_members_is_empty_input(self):
        with self.assertRaises(EmptyInput):
            verify(SetRecord("r", "t", (), "x"), MEMBERS)


class Verdicts(unittest.TestCase):
    def test_a_complete_set_is_pass(self):
        self.assertEqual(verify(record(), MEMBERS).verdict, PASS)

    def test_missing_extra_and_altered_are_fail(self):
        self.assertEqual(verify(record(), [MEMBERS[0]]).verdict, FAIL)
        self.assertEqual(verify(record(), MEMBERS + [Member("x.zip", "d", 1, "src/x")]).verdict, FAIL)
        self.assertEqual(verify(record(), [Member("alpha.zip", "zzz", 12, "src/alpha"), MEMBERS[1]]).verdict, FAIL)

    def test_an_empty_member_alone_is_inconclusive(self):
        members = [Member("empty.zip", "sha256:eee", 0, "src/empty")]
        self.assertEqual(verify(build(members, set_id="r", built_from="t"), members).verdict, INCONCLUSIVE)

    def test_a_failure_outranks_an_empty_member(self):
        members = [Member("empty.zip", "sha256:eee", 0, "src/empty"), Member("b.zip", "d", 1, "src/b")]
        self.assertEqual(verify(build(members, set_id="r", built_from="t"), members[:1]).verdict, FAIL)

    def test_the_vocabulary_maps_every_defect_kind(self):
        self.assertEqual(set(VERDICT_OF), {MISSING, EXTRA, ALTERED, EMPTY, COLLIDING, TAMPERED})

    def test_require_set_carries_the_report_and_its_verdict(self):
        with self.assertRaises(Unsatisfied) as caught:
            require_set(record(), [MEMBERS[0]])
        self.assertEqual(caught.exception.verdict, "fail")
        self.assertEqual(caught.exception.result.verified, 1)

    def test_an_inconclusive_set_is_unsatisfied_with_that_verdict(self):
        members = [Member("empty.zip", "sha256:eee", 0, "src/empty")]
        with self.assertRaises(Unsatisfied) as caught:
            require_set(build(members, set_id="r", built_from="t"), members)
        self.assertEqual(caught.exception.verdict, "inconclusive")


class BuildInputs(unittest.TestCase):
    def test_a_duplicated_member_name_is_a_duplicate_name(self):
        with self.assertRaises(DuplicateName):
            build([Member("a.zip", "d", 1, "src/a"), Member("a.zip", "e", 1, "src/b")], set_id="r", built_from="t")

    def test_two_members_on_one_source_path_are_a_duplicate_name(self):
        with self.assertRaises(DuplicateName) as caught:
            build([Member("a.zip", "d", 1, "src/s"), Member("b.zip", "e", 1, "src/s")], set_id="r", built_from="t")
        self.assertEqual(caught.exception.names, ("src/s",))

    def test_an_empty_member_list_is_empty_input(self):
        with self.assertRaises(EmptyInput):
            build([], set_id="r", built_from="t")

    def test_a_lone_string_is_not_a_member_list(self):
        with self.assertRaises(LoneString):
            build("alpha.zip", set_id="r", built_from="t")

    def test_an_entry_count_that_is_not_a_whole_number_is_refused(self):
        for bad in (True, 1.5, float("nan"), None, "3"):
            with self.subTest(entries=bad):
                with self.assertRaises(InputError):
                    build([Member("a.zip", "d", bad, "src/a")], set_id="r", built_from="t")

    def test_a_field_that_is_not_a_string_is_refused(self):
        with self.assertRaises(InputError):
            build([Member("a.zip", None, 1, "src/a")], set_id="r", built_from="t")

    def test_a_member_that_is_not_a_member_is_refused(self):
        with self.assertRaises(InputError):
            build([("a.zip", "d", 1, "src/a")], set_id="r", built_from="t")


class GoldenFromTheOldCode(unittest.TestCase):
    def test_the_set_digest_is_byte_identical_to_the_old_one(self):
        """Recorded from new-v3 at 6d1ae48 for MEMBERS, set id release-9, built from tree:abcdef."""
        self.assertEqual(record().set_digest, "a99a93b92b2be744109a597ffb2b5e3506766f2a858044a9a5ca2ececc484ac6")


if __name__ == "__main__":
    unittest.main()
