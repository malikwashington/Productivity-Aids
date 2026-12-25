import unittest

from decide_number import (
    Reservation,
    State,
    churn,
    collisions,
    land,
    reserve,
    supersede,
)

DAY = 86_400.0


class ReservationsCollideVisibly(unittest.TestCase):
    def test_a_branch_reserves_the_next_number(self):
        state, number = reserve(State(), "branch-a", now=0)
        self.assertEqual(number, 1)

    def test_reserving_twice_on_one_branch_returns_the_same_number(self):
        state, first = reserve(State(), "branch-a", now=0)
        state, second = reserve(state, "branch-a", now=10)
        self.assertEqual(first, second)
        self.assertEqual(len(state.reservations), 1)

    def test_two_branches_reserving_from_the_same_base_collide_visibly(self):
        # The defining property: both are correct at the time, and the collision
        # has to surface before a merge renumbers one of them.
        base = State()
        left, left_number = reserve(base, "branch-a", now=0)
        right, right_number = reserve(base, "branch-b", now=0)
        self.assertEqual(left_number, right_number)

        merged = State(reservations=left.reservations + right.reservations)
        collision = collisions(merged)[0]
        self.assertEqual(collision.number, 1)
        self.assertIn("breaks every reference", collision.detail)

    def test_sequential_reservations_do_not_collide(self):
        state, _ = reserve(State(), "branch-a", now=0)
        state, second = reserve(state, "branch-b", now=0)
        self.assertEqual(second, 2)
        self.assertEqual(collisions(state), ())

    def test_a_reservation_colliding_with_a_landed_record_is_reported(self):
        state, _ = reserve(State(), "branch-a", now=0)
        state, number = land(state, "branch-a", now=DAY)
        colliding = state._replace(
            reservations=(Reservation("branch-b", number, DAY),)
        )
        collision = collisions(colliding)[0]
        self.assertEqual(collision.number, number)
        self.assertIn("landed:branch-a", collision.branches)

    def test_an_unnamed_branch_is_refused(self):
        with self.assertRaises(ValueError):
            reserve(State(), "", now=0)


class AllocationHappensAtLandTime(unittest.TestCase):
    def test_a_reserved_number_is_kept_when_still_free(self):
        state, reserved = reserve(State(), "branch-a", now=0)
        state, landed = land(state, "branch-a", now=DAY)
        self.assertEqual(reserved, landed)
        self.assertEqual(state.reservations, ())

    def test_a_second_branch_lands_on_the_next_free_number(self):
        base = State()
        left, _ = reserve(base, "branch-a", now=0)
        right, _ = reserve(base, "branch-b", now=0)
        merged = State(reservations=left.reservations + right.reservations)
        merged, first = land(merged, "branch-a", now=DAY)
        merged, second = land(merged, "branch-b", now=2 * DAY)
        self.assertEqual((first, second), (1, 2))

    def test_landing_without_a_reservation_allocates(self):
        state, number = land(State(), "branch-a", now=0)
        self.assertEqual(number, 1)

    def test_nothing_is_ever_renumbered(self):
        state, _ = reserve(State(), "branch-a", now=0)
        state, first = land(state, "branch-a", now=DAY)
        state, second = land(state, "branch-b", now=2 * DAY)
        self.assertEqual(first, 1)
        self.assertEqual([r.number for r in state.landed], [1, 2])


class Supersession(unittest.TestCase):
    def test_a_decision_can_be_superseded_by_another(self):
        state, _ = land(State(), "branch-a", now=0)
        state, _ = land(state, "branch-b", now=DAY)
        state = supersede(state, 1, by=2, now=DAY)
        self.assertEqual(state.landed[0].superseded_by, 2)

    def test_a_decision_cannot_supersede_itself(self):
        state, _ = land(State(), "branch-a", now=0)
        with self.assertRaises(ValueError):
            supersede(state, 1, by=1, now=DAY)

    def test_superseding_an_unlanded_decision_is_refused(self):
        state, _ = land(State(), "branch-a", now=0)
        with self.assertRaises(ValueError):
            supersede(state, 1, by=99, now=DAY)

    def test_double_supersession_is_refused(self):
        state, _ = land(State(), "branch-a", now=0)
        state, _ = land(state, "branch-b", now=DAY)
        state, _ = land(state, "branch-c", now=2 * DAY)
        state = supersede(state, 1, by=2, now=DAY)
        with self.assertRaises(ValueError):
            supersede(state, 1, by=3, now=2 * DAY)


class Churn(unittest.TestCase):
    def test_a_decision_reversed_quickly_is_churn(self):
        state, _ = land(State(), "branch-a", now=0)
        state, _ = land(state, "branch-b", now=3 * DAY)
        state = supersede(state, 1, by=2, now=3 * DAY)
        churned = churn(state, days=14)
        self.assertEqual(churned[0].number, 1)
        self.assertIn("without the information it needed", churned[0].detail)

    def test_a_decision_reversed_much_later_is_not_churn(self):
        state, _ = land(State(), "branch-a", now=0)
        state, _ = land(state, "branch-b", now=60 * DAY)
        state = supersede(state, 1, by=2, now=60 * DAY)
        self.assertEqual(churn(state, days=14), ())

    def test_an_unsuperseded_decision_is_not_churn(self):
        state, _ = land(State(), "branch-a", now=0)
        self.assertEqual(churn(state, days=14), ())

    def test_the_window_is_configurable_and_must_be_positive(self):
        state, _ = land(State(), "branch-a", now=0)
        state, _ = land(state, "branch-b", now=30 * DAY)
        state = supersede(state, 1, by=2, now=30 * DAY)
        self.assertEqual(len(churn(state, days=60)), 1)
        with self.assertRaises(ValueError):
            churn(state, days=0)


if __name__ == "__main__":
    unittest.main()
