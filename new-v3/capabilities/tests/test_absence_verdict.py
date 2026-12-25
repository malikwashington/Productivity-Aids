import unittest

from absence_verdict import (
    COULD_NOT_READ,
    PRESENT,
    PROVEN_ABSENT,
    Source,
    proven_absent,
)

NOW = 1_000_000.0
SLA = 3600.0


def sources(found=False, read_at=NOW - 60, readable=True):
    return [
        Source("catalogue", read_at, found, readable),
        Source("ledger", read_at - 30, found, True),
    ]


class ThreeAnswersNotTwo(unittest.TestCase):
    def test_found_anywhere_is_present(self):
        verdict = proven_absent(
            sources(found=True), key_resolves=lambda: True, now=NOW, sla_seconds=SLA
        )
        self.assertEqual(verdict.state, PRESENT)

    def test_absent_everywhere_with_a_witness_is_proven(self):
        verdict = proven_absent(
            sources(), key_resolves=lambda: True, now=NOW, sla_seconds=SLA
        )
        self.assertEqual(verdict.state, PROVEN_ABSENT)
        self.assertTrue(verdict.absent)

    def test_an_unreadable_source_is_neither(self):
        verdict = proven_absent(
            sources(readable=False), key_resolves=lambda: True, now=NOW, sla_seconds=SLA
        )
        self.assertEqual(verdict.state, COULD_NOT_READ)
        self.assertEqual(verdict.first_failure, "catalogue")


class FreshnessIsTheOldestSource(unittest.TestCase):
    def test_the_verdict_timestamp_is_the_minimum_over_sources(self):
        # A conclusion is only as fresh as its stalest input; taking the newest
        # lets one freshly-read source vouch for all the others.
        verdict = proven_absent(
            sources(), key_resolves=lambda: True, now=NOW, sla_seconds=SLA
        )
        self.assertEqual(verdict.oldest_read_at, NOW - 90)

    def test_a_source_past_its_window_blocks_the_verdict(self):
        stale = [
            Source("catalogue", NOW - 60, False, True),
            Source("ledger", NOW - 7200, False, True),
        ]
        verdict = proven_absent(
            stale, key_resolves=lambda: True, now=NOW, sla_seconds=SLA
        )
        self.assertEqual(verdict.state, COULD_NOT_READ)
        self.assertEqual(verdict.first_failure, "ledger")
        self.assertIn("not been read for this purpose", verdict.reason)

    def test_a_source_never_read_blocks_the_verdict(self):
        never = [Source("catalogue", None, False, True)]
        verdict = proven_absent(
            never, key_resolves=lambda: True, now=NOW, sla_seconds=SLA
        )
        self.assertEqual(verdict.state, COULD_NOT_READ)

    def test_a_future_read_time_is_a_clock_fault_not_freshness(self):
        future = [Source("catalogue", NOW + 600, False, True)]
        verdict = proven_absent(
            future, key_resolves=lambda: True, now=NOW, sla_seconds=SLA
        )
        self.assertEqual(verdict.state, COULD_NOT_READ)
        self.assertIn("clock fault", verdict.reason)

    def test_now_is_supplied_not_sampled(self):
        old = sources(read_at=NOW - 7200)
        self.assertEqual(
            proven_absent(old, key_resolves=lambda: True, now=NOW + 7200, sla_seconds=SLA).state,
            COULD_NOT_READ,
        )


class TheWitness(unittest.TestCase):
    def test_a_lookup_that_cannot_find_a_known_key_proves_nothing(self):
        # The defining property: a broken filter reads as a universe of absences.
        verdict = proven_absent(
            sources(), key_resolves=lambda: False, now=NOW, sla_seconds=SLA
        )
        self.assertEqual(verdict.state, COULD_NOT_READ)
        self.assertEqual(verdict.first_failure, "<witness>")
        self.assertIn("universe of absences", verdict.reason)

    def test_the_witness_is_not_consulted_when_the_thing_is_present(self):
        calls = []
        proven_absent(
            sources(found=True),
            key_resolves=lambda: calls.append("asked") or True,
            now=NOW,
            sla_seconds=SLA,
        )
        self.assertEqual(calls, [])


class OrderOfBlame(unittest.TestCase):
    def test_unreadable_is_reported_before_stale(self):
        mixed = [
            Source("stale", NOW - 7200, False, True),
            Source("broken", NOW, False, False),
        ]
        verdict = proven_absent(
            mixed, key_resolves=lambda: True, now=NOW, sla_seconds=SLA
        )
        self.assertEqual(verdict.first_failure, "broken")


class InputValidation(unittest.TestCase):
    def test_no_sources_is_not_proof(self):
        verdict = proven_absent([], key_resolves=lambda: True, now=NOW, sla_seconds=SLA)
        self.assertEqual(verdict.state, COULD_NOT_READ)
        self.assertIn("empty source set", verdict.reason)

    def test_a_non_positive_window_is_refused(self):
        with self.assertRaises(ValueError):
            proven_absent(sources(), key_resolves=lambda: True, now=NOW, sla_seconds=0)


if __name__ == "__main__":
    unittest.main()
