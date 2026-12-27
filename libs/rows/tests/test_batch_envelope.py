"""Tests for batch_envelope.

The defining behaviours: both bounds hold at once (count-only stalls on one large row, size-only
overwhelms the consumer), the size is measured on the serialized envelope rather than estimated, a
row that cannot fit alone is its own error, and a row's id comes from its identity so repacking is
invisible downstream.

    python3 -B -m unittest discover -s libs/rows/tests -t libs/rows
"""
from __future__ import annotations

import json
import unittest

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput, InputError, Unsatisfied
from rows import batch_envelope as be

GOLDEN_ROW_ID = "sha256:680d4a02866c70317f61b0fdc7ad236fb8873dbe8c7a84d6992c937296d5d09b"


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
        with self.assertRaises(EmptyInput):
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


class TestDefects(unittest.TestCase):
    def test_b1_D6_ids_cannot_collide_through_the_old_separators(self):
        """The old join used \\x1f between identity parts and \\x1e after the batch id."""
        self.assertNotEqual(be.row_id("b", ("a\x1fb", "c")), be.row_id("b", ("a", "b\x1fc")))
        self.assertNotEqual(be.row_id("b\x1ea", ("c",)), be.row_id("b", ("a\x1ec",)))
        self.assertNotEqual(be.row_id("b", ("a|b", "c")), be.row_id("b", ("a", "b|c")))

    def test_b1_D6_none_one_and_true_are_all_different_identities(self):
        ids = {be.row_id("b", (part,)) for part in (None, "", 1, "1", True, 0, False)}
        self.assertEqual(len(ids), 7)

    def test_b1_D6_an_id_is_an_algorithm_prefixed_digest_with_a_golden(self):
        self.assertEqual(be.row_id("batch-1", ("graph-a", "subject-1")), GOLDEN_ROW_ID)

    def test_b1_D6_packing_serialises_each_row_a_bounded_number_of_times(self):
        """Measured in rows handed to serialize, so a quadratic packer cannot hide."""
        handed = []

        def counting(envelope):
            handed.append(len(envelope["rows"]))
            return serialize(envelope)

        count = 400
        be.pack(rows(count, "x" * 10), max_rows=count, max_bytes=10_000_000, serialize=counting)
        self.assertLessEqual(sum(handed), 3 * count + 10, "rows serialised grows faster than the row count")

    def test_b1_D6_the_running_total_matches_the_real_size_across_many_batches(self):
        mixed = [{"id": i, "data": "y" * (i * 53 % 211)} for i in range(500)]
        batches = be.pack(mixed, max_rows=40, max_bytes=2500, serialize=serialize, header={"graph": "g"})
        self.assertEqual(sum(batch.count for batch in batches), 500)
        for batch in batches:
            self.assertEqual(batch.bytes, len(serialize({"graph": "g", "rows": batch.rows})))
            self.assertLessEqual(batch.bytes, 2500)

    def test_b1_D6_a_serializer_that_undercounts_never_lets_a_batch_over_the_limit(self):
        """The running total is an estimate; each closed batch is checked against the real size."""
        def lumpy(envelope):
            body = serialize(envelope)
            return body + b" " * (len(envelope["rows"]) // 3) * 7  # padding that grows faster than linearly

        for batch in be.pack(rows(60, "z" * 20), max_rows=50, max_bytes=900, serialize=lumpy):
            self.assertLessEqual(batch.bytes, 900)

    def test_b2_D28_too_large_alone_is_an_input_error(self):
        self.assertTrue(issubclass(be.TooLargeAlone, InputError))
        self.assertFalse(issubclass(be.TooLargeAlone, Unsatisfied))


class TestBadInput(unittest.TestCase):
    def test_a_lone_string_is_not_the_rows(self):
        with self.assertRaises(InputError):
            be.pack("abc", max_rows=2, max_bytes=100, serialize=serialize)

    def test_limits_that_are_not_counts_are_refused(self):
        for bad in (float("nan"), True, "5", 2.5, None):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    be.pack(rows(2), max_rows=bad, max_bytes=100, serialize=serialize)
                with self.assertRaises(InputError):
                    be.pack(rows(2), max_rows=2, max_bytes=bad, serialize=serialize)

    def test_a_serializer_that_fails_is_an_input_error(self):
        with self.assertRaises(InputError):
            be.pack([{"id": object()}], max_rows=2, max_bytes=100, serialize=serialize)

    def test_a_serializer_that_is_not_callable_is_refused(self):
        with self.assertRaises(InputError):
            be.pack(rows(1), max_rows=2, max_bytes=100, serialize=None)

    def test_a_float_in_an_identity_is_refused(self):
        with self.assertRaises(InputError):
            be.row_id("b", (1.5,))

    def test_a_lone_string_is_not_an_identity(self):
        with self.assertRaises(InputError):
            be.row_id("b", "abc")

    def test_a_batch_id_that_is_not_text_is_refused(self):
        for bad in ("", None, 3):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    be.row_id(bad, ("a",))

    def test_unpack_refuses_a_batch_that_is_not_a_mapping(self):
        for bad in ([], (), "abc", None, 3):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    be.unpack(bad)

    def test_unpack_refuses_a_row_that_is_not_a_mapping(self):
        with self.assertRaises(InputError):
            be.unpack({"rows": [1, 2]})

    def test_unpack_refuses_a_lone_string_of_header_keys(self):
        with self.assertRaises(InputError):
            be.unpack({"rows": [{"a": 1}], "load_id": "L"}, header_keys="load_id")


if __name__ == "__main__":
    unittest.main()
