import unittest

from set_manifest import (
    ALTERED,
    EMPTY,
    EXTRA,
    MISSING,
    Member,
    build,
    require_set,
    verify,
)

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
        with self.assertRaises(ValueError) as caught:
            require_set(record(), [MEMBERS[0]])
        message = str(caught.exception)
        self.assertIn("release-9", message)
        self.assertIn("1 of 2", message)

    def test_a_complete_set_does_not_raise(self):
        self.assertTrue(require_set(record(), MEMBERS).ok)


if __name__ == "__main__":
    unittest.main()
