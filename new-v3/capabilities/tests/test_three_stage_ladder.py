import unittest

from three_stage_ladder import (
    OFF,
    ON,
    PARITY,
    RELEASE_ORDER,
    STAGES,
    UnbuiltStage,
    next_stage,
    parse_stage,
    resolve_inner,
    run,
)


def old_path():
    return "old-answer"


def new_path():
    return "new-answer"


class ParityLetsTheOldPathDecide(unittest.TestCase):
    def test_off_runs_only_the_old_path(self):
        calls = []
        result = run(
            OFF,
            old=lambda: calls.append("old") or "old",
            new=lambda: calls.append("new") or "new",
            record=lambda d: None,
        )
        self.assertEqual(result, "old")
        self.assertEqual(calls, ["old"])

    def test_parity_runs_both_and_returns_the_old_answer(self):
        # If the new one decides, parity is just "on" with extra logging, and a
        # disagreement has already shipped.
        calls = []
        recorded = []
        result = run(
            PARITY,
            old=lambda: calls.append("old") or "old-answer",
            new=lambda: calls.append("new") or "new-answer",
            record=recorded.append,
        )
        self.assertEqual(result, "old-answer")
        self.assertEqual(sorted(calls), ["new", "old"])
        self.assertEqual(len(recorded), 1)

    def test_parity_records_nothing_when_the_paths_agree(self):
        recorded = []
        run(PARITY, old=old_path, new=old_path, record=recorded.append)
        self.assertEqual(recorded, [])

    def test_a_comparer_can_be_supplied(self):
        recorded = []
        run(
            PARITY,
            old=lambda: 1.0,
            new=lambda: 1.0001,
            record=recorded.append,
            compare=lambda a, b: abs(a - b) < 0.01,
        )
        self.assertEqual(recorded, [])


class ANewSideExceptionIsADisagreement(unittest.TestCase):
    def test_an_exception_from_the_new_path_is_recorded(self):
        # Catching it and comparing nothing is how parity reports zero mismatches
        # over a path that throws on every call.
        recorded = []

        def boom():
            raise RuntimeError("new path blew up")

        result = run(PARITY, old=old_path, new=boom, record=recorded.append)
        self.assertEqual(result, "old-answer")
        self.assertEqual(len(recorded), 1)
        self.assertIn("new path blew up", recorded[0].error)
        self.assertIn("absence of one", recorded[0].detail)

    def test_the_old_answer_still_decides_after_a_new_side_exception(self):
        def boom():
            raise RuntimeError("x")

        self.assertEqual(run(PARITY, old=old_path, new=boom, record=lambda d: None), "old-answer")


class OnRaisesRatherThanFallingBack(unittest.TestCase):
    def test_on_returns_the_new_answer(self):
        self.assertEqual(
            run(ON, old=old_path, new=new_path, record=lambda d: None), "new-answer"
        )

    def test_on_does_not_fall_back_when_the_new_path_raises(self):
        # A fallback at on means the cutover never happened and nobody outside
        # can tell.
        def boom():
            raise RuntimeError("new path blew up")

        with self.assertRaises(RuntimeError):
            run(ON, old=old_path, new=boom, record=lambda d: None)

    def test_on_does_not_run_the_old_path(self):
        calls = []
        run(ON, old=lambda: calls.append("old"), new=new_path, record=lambda d: None)
        self.assertEqual(calls, [])


class AnUnbuiltStageRaisesAtParseTime(unittest.TestCase):
    def test_an_unknown_stage_raises_rather_than_resolving_to_off(self):
        # Resolving a typo to off silently disables the whole mechanism.
        with self.assertRaises(UnbuiltStage) as caught:
            parse_stage("prity")
        message = str(caught.exception)
        self.assertIn("prity", message)
        self.assertIn("off, parity, on", message)

    def test_an_empty_stage_raises(self):
        with self.assertRaises(UnbuiltStage):
            parse_stage("")

    def test_a_stage_not_built_in_this_deployment_raises(self):
        with self.assertRaises(UnbuiltStage) as caught:
            parse_stage(ON, built=(OFF, PARITY))
        self.assertIn("not built in this deployment", str(caught.exception))

    def test_a_known_stage_parses_case_insensitively(self):
        self.assertEqual(parse_stage("  PARITY "), PARITY)


class AnInnerFlagCannotOutrankItsPass(unittest.TestCase):
    def test_an_inner_on_inside_a_parity_pass_is_downgraded_with_a_reason(self):
        stage, note = resolve_inner(PARITY, ON)
        self.assertEqual(stage, PARITY)
        self.assertIn("must not out-rank", note)

    def test_an_inner_stage_at_or_below_the_outer_one_is_kept(self):
        self.assertEqual(resolve_inner(PARITY, OFF), (OFF, None))
        self.assertEqual(resolve_inner(ON, PARITY), (PARITY, None))

    def test_an_inner_parity_inside_an_off_pass_is_downgraded(self):
        stage, note = resolve_inner(OFF, PARITY)
        self.assertEqual(stage, OFF)
        self.assertIsNotNone(note)


class StageOrder(unittest.TestCase):
    def test_the_stages_are_ordered_from_least_to_most_committed(self):
        self.assertEqual(STAGES, (OFF, PARITY, ON))

    def test_the_next_stage_follows_the_order(self):
        self.assertEqual(next_stage(OFF), PARITY)
        self.assertEqual(next_stage(PARITY), ON)
        self.assertIsNone(next_stage(ON))

    def test_the_release_order_names_what_earns_each_step(self):
        self.assertEqual(len(RELEASE_ORDER), 4)
        self.assertIn("zero mismatches in production", RELEASE_ORDER[2])


if __name__ == "__main__":
    unittest.main()
