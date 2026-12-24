import hashlib
import unittest

from chain_verify import (
    BROKEN,
    EMPTY,
    INTACT,
    ChainBroken,
    Record,
    link,
    seal,
    verify,
)


def digest_of(index, payload_digest, previous_digest):
    body = "%d|%s|%s" % (index, payload_digest, previous_digest or "")
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def build(count):
    records = []
    for index in range(count):
        records.append(link(records, "payload-%d" % index, digest_of=digest_of))
    return records


class VerificationHappensBeforeTheAppend(unittest.TestCase):
    def test_a_sound_chain_verifies(self):
        report = verify(build(4))
        self.assertEqual(report.status, INTACT)
        self.assertTrue(report.ok)
        self.assertEqual(report.verified_to, 3)

    def test_appending_over_a_broken_chain_is_refused(self):
        # The defining property: one more valid-looking record on top makes the
        # break harder to date.
        records = build(3)
        records[1] = records[1]._replace(previous_digest="tampered")
        with self.assertRaises(ChainBroken) as caught:
            link(records, "payload-3", digest_of=digest_of)
        self.assertIn("refusing to append", str(caught.exception))

    def test_an_empty_chain_accepts_a_first_record(self):
        first = link([], "payload-0", digest_of=digest_of)
        self.assertEqual(first.index, 0)
        self.assertIsNone(first.previous_digest)

    def test_an_empty_chain_verifies_as_empty(self):
        report = verify([])
        self.assertEqual(report.status, EMPTY)
        self.assertTrue(report.ok)


class ANullLinkIsPermittedOnce(unittest.TestCase):
    def test_a_null_predecessor_above_index_zero_is_a_break(self):
        # Otherwise a prefix can be removed and the new head nulled, producing a
        # chain that verifies and is missing its history.
        records = build(3)
        records[1] = records[1]._replace(previous_digest=None)
        report = verify(records)
        self.assertEqual(report.status, BROKEN)
        self.assertIn("missing its history", report.breaks[0].detail)

    def test_the_first_record_carrying_a_link_is_a_break(self):
        records = build(2)
        records[0] = records[0]._replace(previous_digest="something")
        self.assertEqual(verify(records).status, BROKEN)

    def test_a_chain_not_beginning_at_zero_is_a_break(self):
        records = build(3)[1:]
        self.assertEqual(verify(records).status, BROKEN)


class BreaksAreLocated(unittest.TestCase):
    def test_a_mismatched_link_names_both_digests(self):
        records = build(3)
        records[2] = records[2]._replace(previous_digest="wrong")
        break_ = verify(records).breaks[0]
        self.assertEqual(break_.index, 2)
        self.assertIn("wrong", break_.detail)

    def test_a_missing_record_is_detected_by_the_index_jump(self):
        records = build(4)
        del records[2]
        details = " ".join(b.detail for b in verify(records).breaks)
        self.assertIn("records are missing", details)

    def test_the_last_intact_index_is_reported(self):
        records = build(5)
        records[3] = records[3]._replace(previous_digest="wrong")
        self.assertEqual(verify(records).last_intact_index, 2)

    def test_an_intact_chain_reports_its_head_as_last_intact(self):
        self.assertEqual(verify(build(4)).last_intact_index, 3)


class AnchoredVerification(unittest.TestCase):
    def test_verification_can_start_from_a_checkpoint(self):
        # Verification from the beginning gets slow and then gets skipped.
        records = build(6)
        report = verify(records, from_checkpoint=3)
        self.assertEqual(report.status, INTACT)
        self.assertEqual(report.verified_from, 3)

    def test_an_anchored_run_still_checks_the_link_into_the_anchor(self):
        records = build(6)
        records[3] = records[3]._replace(previous_digest="wrong")
        self.assertEqual(verify(records, from_checkpoint=3).status, BROKEN)

    def test_a_negative_checkpoint_is_refused(self):
        with self.assertRaises(ValueError):
            verify(build(2), from_checkpoint=-1)


class TheSealerIsNotTheWriter(unittest.TestCase):
    def test_sealing_with_a_separate_identity_works(self):
        records = build(3)
        result = seal(records, sealer="auditor", writer="pipeline")
        self.assertEqual(result.head_index, 2)
        self.assertEqual(result.sealer, "auditor")

    def test_one_identity_cannot_both_write_and_seal(self):
        # Then the seal attests only that the sealer was willing.
        with self.assertRaises(ValueError) as caught:
            seal(build(3), sealer="pipeline", writer="pipeline")
        self.assertIn("rewrite and re-seal", str(caught.exception))

    def test_sealing_a_broken_chain_is_refused(self):
        records = build(3)
        records[1] = records[1]._replace(previous_digest="tampered")
        with self.assertRaises(ChainBroken):
            seal(records, sealer="auditor", writer="pipeline")

    def test_sealing_an_empty_chain_is_refused(self):
        with self.assertRaises(ChainBroken):
            seal([], sealer="auditor", writer="pipeline")

    def test_both_identities_must_be_named(self):
        with self.assertRaises(ValueError):
            seal(build(2), sealer="", writer="pipeline")


if __name__ == "__main__":
    unittest.main()
