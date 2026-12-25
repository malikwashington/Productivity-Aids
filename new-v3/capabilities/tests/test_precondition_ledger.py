import unittest

from precondition_ledger import (
    BLOCKED,
    HELD,
    INCONCLUSIVE,
    NOT_HELD,
    READY,
    UNKNOWN,
    Precondition,
    establish_all,
    gate,
    require_ready,
)


class VerificationIsRequired(unittest.TestCase):
    def test_a_precondition_with_no_verifier_is_unknown_not_held(self):
        # The defining property: letting it default to satisfied is how a suite
        # comes to depend on state nobody can name.
        entries = establish_all([Precondition("fixture", owner="data-owner")])
        self.assertEqual(entries[0].state, UNKNOWN)
        self.assertIn("unknown, not satisfied", entries[0].detail)

    def test_a_verifier_returning_true_holds(self):
        entries = establish_all([Precondition("fixture", verify=lambda: True)])
        self.assertEqual(entries[0].state, HELD)

    def test_a_verifier_returning_false_does_not_hold(self):
        entries = establish_all([Precondition("fixture", verify=lambda: False)])
        self.assertEqual(entries[0].state, NOT_HELD)

    def test_a_broken_verifier_is_unknown_not_false(self):
        # A verifier that crashed did not observe the world, and reading its
        # exception as "does not hold" invites an establish step never needed.
        def boom():
            raise OSError("connection refused")

        entries = establish_all([Precondition("fixture", verify=boom)])
        self.assertEqual(entries[0].state, UNKNOWN)
        self.assertIn("OSError", entries[0].detail)

    def test_an_unnamed_precondition_is_refused(self):
        with self.assertRaises(ValueError):
            establish_all([Precondition("", verify=lambda: True)])


class ReusedOrCreated(unittest.TestCase):
    def test_a_precondition_that_already_held_is_recorded_as_reused(self):
        entries = establish_all([Precondition("fixture", verify=lambda: True)])
        self.assertTrue(entries[0].reused)
        self.assertFalse(entries[0].established)

    def test_establishing_records_the_identity_it_created(self):
        state = {"ready": False}

        def establish():
            state["ready"] = True
            return "fixture-id-7"

        entries = establish_all(
            [Precondition("fixture", verify=lambda: state["ready"], establish=establish)]
        )
        self.assertEqual(entries[0].state, HELD)
        self.assertTrue(entries[0].established)
        self.assertFalse(entries[0].reused)
        self.assertEqual(entries[0].identity, "fixture-id-7")

    def test_establishing_can_be_withheld(self):
        calls = []
        entries = establish_all(
            [
                Precondition(
                    "fixture",
                    verify=lambda: False,
                    establish=lambda: calls.append("ran") or "id",
                )
            ],
            allow_establish=False,
        )
        self.assertEqual(entries[0].state, NOT_HELD)
        self.assertEqual(calls, [])

    def test_an_establish_that_does_not_satisfy_the_precondition_is_caught(self):
        entries = establish_all(
            [Precondition("fixture", verify=lambda: False, establish=lambda: "id")]
        )
        self.assertEqual(entries[0].state, NOT_HELD)
        self.assertIn("still does not hold", entries[0].detail)

    def test_an_establish_that_raises_is_unknown(self):
        def boom():
            raise RuntimeError("quota exceeded")

        entries = establish_all(
            [Precondition("fixture", verify=lambda: False, establish=boom)]
        )
        self.assertEqual(entries[0].state, UNKNOWN)
        self.assertIn("quota exceeded", entries[0].detail)


class ReversibilityAndOwner(unittest.TestCase):
    def test_reversibility_is_recorded(self):
        entries = establish_all(
            [
                Precondition("a", verify=lambda: True, reversal=lambda: None),
                Precondition("b", verify=lambda: True),
            ]
        )
        self.assertTrue(entries[0].reversible)
        self.assertFalse(entries[1].reversible)

    def test_an_irreversible_creation_is_called_out_in_the_verdict(self):
        state = {"ready": False}
        entries = establish_all(
            [
                Precondition(
                    "fixture",
                    verify=lambda: state.__setitem__("ready", state["ready"]) or state["ready"],
                    establish=lambda: (state.__setitem__("ready", True), "id")[1],
                )
            ]
        )
        verdict, reason = gate(entries)
        self.assertEqual(verdict, READY)
        self.assertIn("which accumulates", reason)

    def test_the_owner_travels_into_the_blocking_reason(self):
        entries = establish_all(
            [Precondition("fixture", verify=lambda: False, owner="platform-team")]
        )
        verdict, reason = gate(entries)
        self.assertEqual(verdict, BLOCKED)
        self.assertIn("platform-team", reason)


class Gating(unittest.TestCase):
    def test_an_empty_ledger_is_inconclusive_not_ready(self):
        verdict, reason = gate([])
        self.assertEqual(verdict, INCONCLUSIVE)
        self.assertIn("nothing was checked", reason)

    def test_all_held_is_ready(self):
        entries = establish_all(
            [Precondition("a", verify=lambda: True), Precondition("b", verify=lambda: True)]
        )
        verdict, reason = gate(entries)
        self.assertEqual(verdict, READY)
        self.assertIn("2 reused", reason)

    def test_not_held_outranks_unknown(self):
        entries = establish_all(
            [Precondition("a", verify=lambda: False), Precondition("b")]
        )
        self.assertEqual(gate(entries)[0], BLOCKED)

    def test_unknown_alone_is_inconclusive(self):
        entries = establish_all([Precondition("a", verify=lambda: True), Precondition("b")])
        self.assertEqual(gate(entries)[0], INCONCLUSIVE)


class NothingIsCleanedUp(unittest.TestCase):
    def test_the_reversal_is_recorded_and_never_called(self):
        # Reversing on the way out of a failed check destroys the state somebody
        # needs to look at.
        calls = []
        establish_all(
            [
                Precondition(
                    "fixture", verify=lambda: True, reversal=lambda: calls.append("reversed")
                )
            ]
        )
        self.assertEqual(calls, [])


class RequireReady(unittest.TestCase):
    def test_raises_on_anything_but_ready(self):
        with self.assertRaises(ValueError) as caught:
            require_ready(establish_all([Precondition("a", verify=lambda: False)]))
        self.assertIn(BLOCKED, str(caught.exception))

    def test_ready_does_not_raise(self):
        require_ready(establish_all([Precondition("a", verify=lambda: True)]))


if __name__ == "__main__":
    unittest.main()
