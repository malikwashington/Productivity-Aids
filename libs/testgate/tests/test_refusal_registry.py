import unittest

import _libpath  # noqa: F401
from ground_rules.errors import InputError, Unsatisfied
from testgate.refusal_registry import (
    UnconsumedRefusals,
    assert_consumed,
    consume,
    outstanding,
    refuse_next,
    registry,
    self_test,
)


def clock():
    return 1000.0


class OneInterfaceForEveryFake(unittest.TestCase):
    def test_a_queued_refusal_is_returned_once(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"))
        reg, outcome = consume(reg, "store")
        self.assertIsInstance(outcome, RuntimeError)
        reg, second = consume(reg, "store")
        self.assertIsNone(second)

    def test_several_refusals_can_be_queued(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"), times=2)
        reg, first = consume(reg, "store")
        reg, second = consume(reg, "store")
        reg, third = consume(reg, "store")
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertIsNone(third)

    def test_a_refusal_for_one_fake_does_not_affect_another(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"))
        _, outcome = consume(reg, "queue")
        self.assertIsNone(outcome)

    def test_an_unqueued_fake_returns_none(self):
        _, outcome = consume(registry(clock), "store")
        self.assertIsNone(outcome)


class OneSharedClock(unittest.TestCase):
    def test_the_clock_is_injected_and_shared(self):
        # Every fake's notion of time is the same one, so a timeout test against
        # one means something about the others.
        reg = registry(clock)
        self.assertEqual(reg.clock(), 1000.0)

    def test_a_non_callable_clock_is_refused(self):
        with self.assertRaises(ValueError):
            registry(1000.0)


class Matching(unittest.TestCase):
    def test_a_refusal_can_be_narrowed_by_call_fields(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"), key="k-1")
        reg, miss = consume(reg, "store", key="k-2")
        self.assertIsNone(miss)
        reg, hit = consume(reg, "store", key="k-1")
        self.assertIsNotNone(hit)

    def test_an_unnarrowed_refusal_matches_any_call(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"))
        _, outcome = consume(reg, "store", key="anything")
        self.assertIsNotNone(outcome)

    def test_fields_the_caller_did_not_declare_are_not_matched_on(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"), key="k-1")
        _, outcome = consume(reg, "store", key="k-1", extra="ignored")
        self.assertIsNotNone(outcome)


class UnconsumedRefusalsFailAtTeardown(unittest.TestCase):
    def test_a_queued_and_unused_refusal_raises(self):
        # The defining property: the test asserted the caller handled a failure
        # that never happened, and it is green.
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"))
        with self.assertRaises(UnconsumedRefusals) as caught:
            assert_consumed(reg)
        message = str(caught.exception)
        self.assertIn("store", message)
        self.assertIn("proved the success path", message)

    def test_a_fully_consumed_registry_passes_teardown(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"))
        reg, _ = consume(reg, "store")
        assert_consumed(reg)

    def test_a_partially_consumed_refusal_still_raises(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"), times=3)
        reg, _ = consume(reg, "store")
        with self.assertRaises(UnconsumedRefusals) as caught:
            assert_consumed(reg)
        self.assertIn("2 of 3", str(caught.exception))

    def test_outstanding_lists_what_remains(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"), key="k-1")
        self.assertIn("key='k-1'", outstanding(reg)[0].describe())

    def test_an_empty_registry_passes_teardown(self):
        assert_consumed(registry(clock))


class Validation(unittest.TestCase):
    def test_an_unnamed_fake_is_refused(self):
        with self.assertRaises(ValueError):
            refuse_next(registry(clock), "", RuntimeError("boom"))

    def test_zero_times_is_refused(self):
        with self.assertRaises(ValueError):
            refuse_next(registry(clock), "store", RuntimeError("boom"), times=0)

    def test_a_none_outcome_is_refused(self):
        # None is what consume returns for "no refusal queued".
        with self.assertRaises(ValueError) as caught:
            refuse_next(registry(clock), "store", None)
        self.assertIn("indistinguishable", str(caught.exception))


class SelfTest(unittest.TestCase):
    def test_a_fake_that_honours_refusals_passes(self):
        def allow(reg, fake):
            _, outcome = consume(reg, fake)
            return outcome is None

        self_test(registry(clock), fakes=("store", "queue"), allow=allow)

    def test_a_fake_that_ignores_refusals_is_caught(self):
        # Every failure test against it is silently a success test.
        with self.assertRaises(Unsatisfied) as caught:
            self_test(registry(clock), fakes=("store",), allow=lambda reg, fake: True)
        self.assertIn("silently a success test", str(caught.exception))

    def test_a_fake_that_never_allows_is_caught(self):
        with self.assertRaises(Unsatisfied) as caught:
            self_test(registry(clock), fakes=("store",), allow=lambda reg, fake: False)
        self.assertIn("does not allow by default", str(caught.exception))

    def test_no_fakes_is_refused(self):
        with self.assertRaises(ValueError):
            self_test(registry(clock), fakes=(), allow=lambda reg, fake: True)


class InputsAndFailures(unittest.TestCase):
    def test_bad_input_is_an_input_error_and_nothing_else(self):
        reg = registry(clock)
        for call in (lambda: registry(None), lambda: refuse_next([], "store", RuntimeError("x")),
                     lambda: refuse_next(reg, None, RuntimeError("x")), lambda: refuse_next(reg, "  ", RuntimeError("x")),
                     lambda: refuse_next(reg, "store", RuntimeError("x"), times=True),
                     lambda: refuse_next(reg, "store", RuntimeError("x"), times=1.5),
                     lambda: consume({}, "store"), lambda: consume(reg, 7),
                     lambda: outstanding(None), lambda: assert_consumed([]),
                     lambda: self_test(reg, fakes="store", allow=lambda r, f: True),
                     lambda: self_test(reg, fakes=["store", "store"], allow=lambda r, f: True),
                     lambda: self_test(reg, fakes=["store"], allow=None)):
            with self.subTest(call=call):
                with self.assertRaises(InputError):
                    call()

    def test_an_unconsumed_refusal_is_unsatisfied_and_fails_with_the_injections(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"))
        with self.assertRaises(UnconsumedRefusals) as caught:
            assert_consumed(reg)
        self.assertIsInstance(caught.exception, Unsatisfied)
        self.assertEqual(caught.exception.verdict, "fail")
        self.assertEqual(caught.exception.result, outstanding(reg))

    def test_a_registry_is_immutable_so_consuming_leaves_the_original_queued(self):
        reg = refuse_next(registry(clock), "store", RuntimeError("boom"))
        consume(reg, "store")
        self.assertEqual(len(outstanding(reg)), 1)


if __name__ == "__main__":
    unittest.main()
