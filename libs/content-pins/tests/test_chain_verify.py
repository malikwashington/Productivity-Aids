import hashlib
import unittest

import _libpath  # noqa: F401
from ground_rules.errors import InputError, Unsatisfied
from content_pins.chain_verify import (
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
        report = verify(build(4), digest_of=digest_of)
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
        """R62: empty is not intact, so it is not ok."""
        report = verify([], digest_of=digest_of)
        self.assertEqual(report.status, EMPTY)
        self.assertFalse(report.ok)
        self.assertEqual(report.verdict, "inconclusive")

    def test_r62_appending_to_an_empty_chain_still_works(self):
        first = link([], "payload-0", digest_of=digest_of)
        self.assertEqual(verify([first], digest_of=digest_of).status, INTACT)


class ANullLinkIsPermittedOnce(unittest.TestCase):
    def test_a_null_predecessor_above_index_zero_is_a_break(self):
        # Otherwise a prefix can be removed and the new head nulled, producing a
        # chain that verifies and is missing its history.
        records = build(3)
        records[1] = records[1]._replace(previous_digest=None)
        report = verify(records, digest_of=digest_of)
        self.assertEqual(report.status, BROKEN)
        self.assertIn("missing its history", report.breaks[0].detail)

    def test_the_first_record_carrying_a_link_is_a_break(self):
        records = build(2)
        records[0] = records[0]._replace(previous_digest="something")
        self.assertEqual(verify(records, digest_of=digest_of).status, BROKEN)

    def test_a_chain_not_beginning_at_zero_is_a_break(self):
        records = build(3)[1:]
        self.assertEqual(verify(records, digest_of=digest_of).status, BROKEN)


class BreaksAreLocated(unittest.TestCase):
    def test_a_mismatched_link_names_both_digests(self):
        records = build(3)
        records[2] = records[2]._replace(previous_digest="wrong")
        break_ = verify(records, digest_of=digest_of).breaks[0]
        self.assertEqual(break_.index, 2)
        self.assertIn("wrong", break_.detail)

    def test_a_missing_record_is_detected_by_the_index_jump(self):
        records = build(4)
        del records[2]
        details = " ".join(b.detail for b in verify(records, digest_of=digest_of).breaks)
        self.assertIn("records are missing", details)

    def test_the_last_intact_index_is_reported(self):
        records = build(5)
        records[3] = records[3]._replace(previous_digest="wrong")
        self.assertEqual(verify(records, digest_of=digest_of).last_intact_index, 2)

    def test_an_intact_chain_reports_its_head_as_last_intact(self):
        self.assertEqual(verify(build(4), digest_of=digest_of).last_intact_index, 3)


class AnchoredVerification(unittest.TestCase):
    def test_verification_can_start_from_a_checkpoint(self):
        # Verification from the beginning gets slow and then gets skipped.
        records = build(6)
        report = verify(records, digest_of=digest_of, from_checkpoint=3)
        self.assertEqual(report.status, INTACT)
        self.assertEqual(report.verified_from, 3)

    def test_an_anchored_run_still_checks_the_link_into_the_anchor(self):
        records = build(6)
        records[3] = records[3]._replace(previous_digest="wrong")
        self.assertEqual(verify(records, digest_of=digest_of, from_checkpoint=3).status, BROKEN)

    def test_a_negative_checkpoint_is_refused(self):
        with self.assertRaises(InputError):
            verify(build(2), digest_of=digest_of, from_checkpoint=-1)


class TheSealerIsNotTheWriter(unittest.TestCase):
    def test_sealing_with_a_separate_identity_works(self):
        records = build(3)
        result = seal(records, sealer="auditor", writer="pipeline", digest_of=digest_of)
        self.assertEqual(result.head_index, 2)
        self.assertEqual(result.sealer, "auditor")

    def test_one_identity_cannot_both_write_and_seal(self):
        # Then the seal attests only that the sealer was willing.
        with self.assertRaises(InputError) as caught:
            seal(build(3), sealer="pipeline", writer="pipeline", digest_of=digest_of)
        self.assertIn("rewrite and re-seal", str(caught.exception))

    def test_sealing_a_broken_chain_is_refused(self):
        records = build(3)
        records[1] = records[1]._replace(previous_digest="tampered")
        with self.assertRaises(ChainBroken):
            seal(records, sealer="auditor", writer="pipeline", digest_of=digest_of)

    def test_sealing_an_empty_chain_is_refused(self):
        with self.assertRaises(ChainBroken):
            seal([], sealer="auditor", writer="pipeline", digest_of=digest_of)

    def test_both_identities_must_be_named(self):
        with self.assertRaises(InputError):
            seal(build(2), sealer="", writer="pipeline", digest_of=digest_of)


class Defects(unittest.TestCase):
    def test_b1_D1_a_changed_payload_is_a_break(self):
        """The links still agree, so only recomputing the digest can see it."""
        records = build(3)
        records[1] = records[1]._replace(payload_digest="EVIL")
        report = verify(records, digest_of=digest_of)
        self.assertEqual(report.status, BROKEN)
        self.assertEqual(report.breaks[0].index, 1)
        self.assertIn("recomputing", report.breaks[0].detail)

    def test_b1_D1_a_changed_digest_with_a_fixed_up_successor_is_still_a_break(self):
        records = build(3)
        records[1] = records[1]._replace(digest="forged")
        records[2] = records[2]._replace(previous_digest="forged")
        self.assertEqual(verify(records, digest_of=digest_of).status, BROKEN)

    def test_b1_D1_a_checkpoint_past_the_end_raises(self):
        with self.assertRaises(InputError):
            verify(build(3), digest_of=digest_of, from_checkpoint=50)

    def test_b1_D1_the_last_index_is_a_valid_checkpoint(self):
        report = verify(build(3), digest_of=digest_of, from_checkpoint=2)
        self.assertEqual((report.status, report.verified_from), (INTACT, 2))

    def test_b1_D1_an_anchored_run_recomputes_from_the_anchor(self):
        records = build(5)
        records[4] = records[4]._replace(payload_digest="EVIL")
        self.assertEqual(verify(records, digest_of=digest_of, from_checkpoint=3).status, BROKEN)

    def test_b1_D1_link_refuses_to_append_over_a_changed_payload(self):
        records = build(3)
        records[2] = records[2]._replace(payload_digest="EVIL")
        with self.assertRaises(ChainBroken):
            link(records, "payload-3", digest_of=digest_of)

    def test_b1_D1_seal_refuses_a_changed_payload(self):
        records = build(3)
        records[0] = records[0]._replace(payload_digest="EVIL")
        with self.assertRaises(ChainBroken):
            seal(records, sealer="auditor", writer="pipeline", digest_of=digest_of)

    def test_an_empty_chain_reads_inconclusive(self):
        self.assertEqual(verify([], digest_of=digest_of).verdict, "inconclusive")

    def test_the_verdicts(self):
        broken = build(3)
        broken[1] = broken[1]._replace(previous_digest="x")
        self.assertEqual((verify(build(3), digest_of=digest_of).verdict,
                          verify(broken, digest_of=digest_of).verdict), ("pass", "fail"))

    def test_chain_broken_is_a_verdict_not_bad_input(self):
        self.assertTrue(issubclass(ChainBroken, Unsatisfied))
        self.assertFalse(issubclass(ChainBroken, ValueError))

    def test_a_caller_digest_may_ignore_index_and_link(self):
        """The shape the kit modules use: the stored entry hash is the payload digest."""
        records = [Record(0, "h0", None, "h0"), Record(1, "h1", "h0", "h1")]
        report = verify(records, digest_of=lambda index, payload, previous: payload)
        self.assertEqual(report.status, INTACT)

    def test_a_record_that_is_not_a_record_is_an_input_error(self):
        with self.assertRaises(InputError):
            verify([("0", "p", None, "d")], digest_of=digest_of)

    def test_a_negative_or_boolean_checkpoint_is_refused(self):
        for bad in (-1, True, 1.5):
            with self.assertRaises(InputError):
                verify(build(2), digest_of=digest_of, from_checkpoint=bad)


if __name__ == "__main__":
    unittest.main()
