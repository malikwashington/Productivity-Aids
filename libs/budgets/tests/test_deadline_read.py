"""Tests for deadline_read.

The two defining behaviours pull against each other, so both need a test: a stream that drips bytes
forever must be stopped even though no individual read ever times out, and a stream that finished
late must still return its bytes rather than forcing a retry. A suite covering only the first would
pass against a capability that aborts on the clock alone -- which turns successful calls into
duplicate side effects.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from ground_rules.verdict import FAIL
from ground_rules.errors import InputError, NonFinite, Unsatisfied
from budgets import deadline_read as dr  # noqa: E402


class FakeClock:
    """A monotonic clock that only moves when the test says so."""

    def __init__(self, start=0.0, step=0.0):
        self.value = start
        self.step = step
        self.calls = 0

    def __call__(self):
        self.calls += 1
        self.value += self.step
        return self.value


def reader(blocks):
    """A read(n) over a fixed list of byte blocks; b"" ends the stream."""
    queue = list(blocks)

    def read(_n):
        return queue.pop(0) if queue else b""

    return read


class TestSlowDripIsStopped(unittest.TestCase):
    def test_endless_trickle_raises_though_no_single_read_times_out(self):
        """The defining behaviour: a per-read timeout never fires, so the total deadline must."""

        def read(_n):
            return b"x"  # never ends

        clock = FakeClock(start=0.0, step=1.0)
        with self.assertRaises(dr.ReadDeadlineExceeded) as caught:
            dr.read_within(read, deadline=3.0, now=clock, is_complete=lambda: False)
        self.assertIn("more still to come", str(caught.exception))

    def test_the_error_is_a_timeout_error(self):
        """Callers that already classify timeouts as retryable keep working unchanged."""

        def read(_n):
            return b"x"

        with self.assertRaises(TimeoutError):
            dr.read_within(read, deadline=0.0, now=FakeClock(step=1.0))

    def test_partial_bytes_are_not_returned_on_a_breach(self):
        def read(_n):
            return b"x"

        with self.assertRaises(dr.ReadDeadlineExceeded):
            dr.read_within(read, deadline=0.0, now=FakeClock(step=1.0))


class TestCompleteButLateIsKept(unittest.TestCase):
    def test_late_end_of_stream_is_forgiven(self):
        """The defining behaviour: the empty read that proves the stream ended never fails.

        The data all arrived in time; only the end-of-stream surfaced late. Discarding here would
        turn a successful call into a retry, and a retry of a non-idempotent request into a
        duplicate side effect.
        """
        # Ticks would be 0.4 and 0.8 for the two data chunks and 1.2 for the empty read, so an
        # implementation that also checked after end-of-stream would breach the 1.0 deadline there.
        clock = FakeClock(step=0.4)
        got = dr.read_within(reader([b"ab", b"cd"]), deadline=1.0, now=clock)
        self.assertEqual(got, b"abcd")
        self.assertEqual(clock.calls, 2, "the end-of-stream read must not be clock-gated")

    def test_is_complete_keeps_a_late_but_satisfied_stream(self):
        """A known content length that is satisfied means there is nothing left to wait for."""
        got = dr.read_within(
            reader([b"ab", b"cd"]),
            deadline=0.0,
            now=FakeClock(step=1.0),
            is_complete=lambda: True,
        )
        self.assertEqual(got, b"abcd")

    def test_late_data_without_a_completeness_signal_raises(self):
        """The documented cost of having no signal: the only way to know would be another read,
        and that read is exactly the one that might never return."""
        with self.assertRaises(dr.ReadDeadlineExceeded):
            dr.read_within(reader([b"ab", b"cd"]), deadline=1.0, now=FakeClock(step=10.0))


class TestLoopDiscipline(unittest.TestCase):
    def test_a_deadline_already_passed_still_gets_one_attempt(self):
        """The check happens after a read, so an expired budget does not fail without trying."""
        reads = []

        def read(n):
            reads.append(n)
            return b""

        got = dr.read_within(read, deadline=-1.0, now=FakeClock(step=1.0))
        self.assertEqual(got, b"")
        self.assertEqual(len(reads), 1, "the stream was touched before the deadline was consulted")

    def test_empty_stream_returns_empty_bytes(self):
        self.assertEqual(dr.read_within(reader([]), deadline=1.0, now=FakeClock()), b"")

    def test_chunk_size_is_passed_through(self):
        sizes = []

        def read(n):
            sizes.append(n)
            return b"" if len(sizes) > 1 else b"x"

        dr.read_within(read, deadline=10.0, now=FakeClock(), chunk=1024)
        self.assertEqual(sizes, [1024, 1024])

    def test_default_clock_is_monotonic(self):
        """A wall clock can step backwards and turn a deadline into an unbounded wait."""
        import inspect
        import time

        default = inspect.signature(dr.read_within).parameters["now"].default
        self.assertIs(default, time.monotonic)


class TestArgumentGuards(unittest.TestCase):
    def test_zero_chunk_raises(self):
        with self.assertRaises(ValueError):
            dr.read_within(reader([b"a"]), deadline=1.0, chunk=0)


class FailedRequirementsAreUnsatisfied(unittest.TestCase):
    def test_the_breach_is_an_unsatisfied_and_still_a_timeout(self):
        err = dr.ReadDeadlineExceeded("late")
        self.assertIsInstance(err, Unsatisfied)
        self.assertIsInstance(err, TimeoutError)
        self.assertNotIsInstance(err, ValueError)
        self.assertEqual(err.verdict, FAIL)

    def test_a_non_finite_deadline_is_refused_because_it_would_never_pass(self):
        for bad in (float("nan"), float("inf"), None, "9"):
            with self.subTest(deadline=bad):
                with self.assertRaises(NonFinite):
                    dr.read_within(lambda _n: b"", deadline=bad)

    def test_a_non_whole_chunk_is_refused(self):
        for bad in (float("nan"), 2.5, True):
            with self.subTest(chunk=bad):
                with self.assertRaises(InputError):
                    dr.read_within(lambda _n: b"", deadline=1.0, chunk=bad)


if __name__ == "__main__":
    unittest.main()
