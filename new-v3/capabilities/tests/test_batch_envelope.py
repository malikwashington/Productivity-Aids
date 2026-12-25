"""Tests for batch_envelope.

The defining behaviours: both bounds hold at once (count-only stalls on one large row, size-only
overwhelms the consumer), the size is measured on the serialized envelope rather than estimated, a
row that cannot fit alone is its own error, and a row's id comes from its identity so repacking is
invisible downstream.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import batch_envelope as be  # noqa: E402


def serialize(envelope):
    return json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode()


def rows(count, filler=""):
    return [{"id": index, "data": filler} for index in range(count)]


class TestBothBoundsHold(unittest.TestCase):
    def test_the_row_count_bound_holds(self):
        batches = be.pack(rows(10), max_rows=3, max_bytes=100_000, serialize=serialize)
        self.assertEqual([batch.count for batch in batches], [3, 3, 3, 1])

    def test_the_byte_bound_holds_even_with_a_generous_row_count(self):
        """Count-only batching stalls forever when one row is large."""
        big = [{"id": 0, "data": "x" * 400}, {"id": 1, "data": "x" * 400}]
        batches = be.pack(big, max_rows=500, max_bytes=600, serialize=serialize)
        self.assertEqual(len(batches), 2)
        for batch in batches:
            self.assertLessEqual(batch.bytes, 600)

    def test_no_batch_ever_exceeds_the_byte_limit(self):
        mixed = [{"id": i, "data": "x" * (i * 37 % 300)} for i in range(60)]
        for batch in be.pack(mixed, max_rows=50, max_bytes=800, serialize=serialize):
            self.assertLessEqual(batch.bytes, 800)

    def test_no_batch_ever_exceeds_the_row_limit(self):
        for batch in be.pack(rows(40), max_rows=7, max_bytes=100_000, serialize=serialize):
            self.assertLessEqual(batch.count, 7)

    def test_a_single_batch_when_everything_fits(self):
        batches = be.pack(rows(5), max_rows=100, max_bytes=100_000, serialize=serialize)
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0].index, 0)


class TestSizeIsMeasuredNotEstimated(unittest.TestCase):
    def test_the_header_counts_towards_the_limit(self):
        """The shared header ships with every message and is what makes a batch not fit."""
        header = {"load_id": "L" * 200, "graph": "g" * 200}
        without = be.pack(rows(4), max_rows=10, max_bytes=500, serialize=serialize)
        with_header = be.pack(
            rows(4), max_rows=10, max_bytes=500, serialize=serialize, header=header
        )
        self.assertGreater(len(with_header), len(without))

    def test_the_reported_size_is_the_real_serialized_size(self):
        batches = be.pack(rows(3), max_rows=10, max_bytes=100_000, serialize=serialize)
        envelope = {"rows": batches[0].rows}
        self.assertEqual(batches[0].bytes, len(serialize(envelope)))

    def test_the_header_is_included_in_the_measurement(self):
        header = {"graph": "g"}
        batches = be.pack(rows(2), max_rows=10, max_bytes=100_000, serialize=serialize, header=header)
        self.assertEqual(batches[0].bytes, len(serialize({**header, "rows": batches[0].rows})))


class TestRowTooLargeAlone(unittest.TestCase):
    def test_a_row_that_cannot_fit_alone_raises(self):
        """No repacking helps; retrying stalls the stream; dropping loses data."""
        with self.assertRaises(be.TooLargeAlone) as caught:
            be.pack([{"id": 0, "data": "x" * 1000}], max_rows=10, max_bytes=200, serialize=serialize)
        self.assertEqual(caught.exception.index, 0)
        self.assertGreater(caught.exception.size, 200)

    def test_it_is_detected_mid_stream_too(self):
        payload = [{"id": 0, "data": "x"}, {"id": 1, "data": "x" * 1000}]
        with self.assertRaises(be.TooLargeAlone) as caught:
            be.pack(payload, max_rows=10, max_bytes=200, serialize=serialize)
        self.assertEqual(caught.exception.index, 1)

    def test_the_error_says_what_to_do(self):
        with self.assertRaises(be.TooLargeAlone) as caught:
            be.pack([{"d": "x" * 1000}], max_rows=10, max_bytes=200, serialize=serialize)
        self.assertIn("split, truncated or routed separately", str(caught.exception))


class TestRowIdentity(unittest.TestCase):
    def test_the_id_comes_from_the_identity_not_the_position(self):
        """A producer retry that groups rows differently must yield the same ids."""
        self.assertEqual(
            be.row_id("batch-1", ("graph-a", "subject-1")),
            be.row_id("batch-1", ("graph-a", "subject-1")),
        )

    def test_different_identities_differ(self):
        self.assertNotEqual(
            be.row_id("batch-1", ("graph-a", "subject-1")),
            be.row_id("batch-1", ("graph-a", "subject-2")),
        )

    def test_the_separator_prevents_a_collision_between_different_tuples(self):
        self.assertNotEqual(
            be.row_id("b", ("ab", "c")),
            be.row_id("b", ("a", "bc")),
        )

    def test_none_is_distinguishable_from_empty(self):
        self.assertNotEqual(be.row_id("b", (None, "x")), be.row_id("b", ("None", "x")))

    def test_an_empty_identity_is_refused(self):
        """Otherwise every row of a batch collides."""
        with self.assertRaises(ValueError):
            be.row_id("batch-1", ())


class TestUnpack(unittest.TestCase):
    def test_the_header_is_merged_back_into_every_row(self):
        envelope = {"load_id": "L1", "graph": "g", "rows": [{"subject": "a"}, {"subject": "b"}]}
        got = be.unpack(envelope, header_keys=["load_id", "graph"])
        self.assertEqual(
            got,
            [
                {"load_id": "L1", "graph": "g", "subject": "a"},
                {"load_id": "L1", "graph": "g", "subject": "b"},
            ],
        )

    def test_a_row_keeps_its_own_value_over_the_header(self):
        """The header is a default that was factored out, not an override."""
        envelope = {"graph": "shared", "rows": [{"graph": "own"}]}
        self.assertEqual(be.unpack(envelope, header_keys=["graph"]), [{"graph": "own"}])

    def test_a_missing_declared_header_key_raises(self):
        """A row silently missing an inherited field is only noticed downstream."""
        with self.assertRaises(ValueError) as caught:
            be.unpack({"rows": [{"a": 1}]}, header_keys=["load_id"])
        self.assertIn("load_id", str(caught.exception))

    def test_an_envelope_without_rows_raises(self):
        with self.assertRaises(ValueError):
            be.unpack({"load_id": "L1"})

    def test_an_empty_batch_unpacks_to_nothing(self):
        self.assertEqual(be.unpack({"rows": []}), [])


class TestRoundTrip(unittest.TestCase):
    def test_packing_then_unpacking_yields_every_row_once(self):
        source = rows(37, filler="y" * 40)
        header = {"load_id": "L1"}
        batches = be.pack(source, max_rows=5, max_bytes=900, serialize=serialize, header=header)
        recovered = []
        for batch in batches:
            recovered += be.unpack({**header, "rows": batch.rows}, header_keys=["load_id"])
        self.assertEqual(len(recovered), 37)
        self.assertEqual([row["id"] for row in recovered], [row["id"] for row in source])

    def test_batch_indices_are_sequential(self):
        batches = be.pack(rows(20), max_rows=3, max_bytes=100_000, serialize=serialize)
        self.assertEqual([batch.index for batch in batches], list(range(len(batches))))


class TestArgumentGuards(unittest.TestCase):
    def test_limits_below_one_are_refused(self):
        with self.assertRaises(ValueError):
            be.pack(rows(1), max_rows=0, max_bytes=100, serialize=serialize)
        with self.assertRaises(ValueError):
            be.pack(rows(1), max_rows=1, max_bytes=0, serialize=serialize)

    def test_no_rows_gives_no_batches(self):
        self.assertEqual(be.pack([], max_rows=5, max_bytes=100, serialize=serialize), [])


if __name__ == "__main__":
    unittest.main()
