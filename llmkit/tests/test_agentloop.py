import threading
import unittest
from decimal import Decimal

from llmkit import agentloop
from llmkit.agentloop import (Bounds, Spend, admit, admit_rows, code_verdict, estimate_cost,
                              fan_out, grade_reply, run_rounds, settle_verdict)

HANDLES = ["h1", "h2", "h3", "h4"]
PRICE = {"input": "2.00", "cached_input": "0.20", "output": "8.00",
         "source": "https://provider.example/pricing", "read": "2026-01-31"}


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


def items(*pairs, **flags):
    return {"items": [{"n": n, "grade": g} for n, g in pairs], **flags}


class GradeReplyTest(unittest.TestCase):
    def test_scored_forwards_best_grade_first_in_judge_order(self):
        out = grade_reply(items((3, "related"), (4, "answers"), (1, "answers")), HANDLES,
                          forward=3)
        self.assertEqual(out["status"], "scored")
        self.assertEqual(out["forward"], ["h4", "h1", "h3"])
        self.assertEqual([g["grade"] for g in out["grades"]],
                         ["answers", "not_relevant", "related", "answers"])

    def test_flags_must_be_present_and_boolean(self):
        ok = grade_reply(items((1, "part"), none_answer=False), HANDLES, flags=("none_answer",))
        self.assertEqual(ok["flags"], {"none_answer": False})
        for bad in (items((1, "part")), items((1, "part"), none_answer=0)):
            out = grade_reply(bad, HANDLES, flags=("none_answer",))
            self.assertEqual(out["status"], "unscored")
            self.assertEqual(out["flags"], {"none_answer": None})

    def test_one_bad_item_voids_the_reply(self):
        bad_replies = [
            items((1, "answers"), (1, "part")),          # duplicate n
            items((5, "answers")),                       # out of range
            items((0, "answers")),
            items((True, "answers")),                    # bool is not a number
            items((1.0, "answers")),
            items((1, "excellent")),                     # not an allowed grade
            {"items": [{"n": 1, "grade": "part", "why": "x"}]},   # extra key
            {"items": [], "extra": 1},
            {"items": "1"},
            None,
            [],
        ]
        for value in bad_replies:
            out = grade_reply(value, HANDLES, forward=2)
            self.assertEqual(out["status"], "unscored", value)
            self.assertEqual(out["forward"], ["h1", "h2"])
            self.assertEqual({g["grade"] for g in out["grades"]}, {"unscored"})

    def test_max_items_and_reason(self):
        out = grade_reply(items((1, "part"), (2, "part")), HANDLES, max_items=1)
        self.assertEqual((out["status"], out["reason"]), ("unscored", "invalid judge reply"))
        self.assertEqual(grade_reply(None, HANDLES, reason="timeout")["reason"], "timeout")


class AdmitTest(unittest.TestCase):
    def test_vocabulary_duplicates_and_limit(self):
        kept, dropped = admit(["red", "blue", "mauve", "red", "green", ["x"]],
                              {"red", "blue", "green"}, field="colours", limit=2)
        self.assertEqual(kept, ["red", "blue"])
        self.assertEqual([(d["value"], d["reason"]) for d in dropped],
                         [("mauve", "not_allowed"), ("red", "duplicate"),
                          ("green", "over_limit"), (["x"], "not_allowed")])
        self.assertTrue(all(d["field"] == "colours" for d in dropped))

    def test_callable_canonicalises_and_dedupes_on_canonical_form(self):
        names = {"acme corp": "ACME", "acme": "ACME", "globex": "GLBX"}
        kept, dropped = admit(["Acme Corp", "acme", "Globex", "Initech"],
                              lambda s: names.get(s.lower()), field="org")
        self.assertEqual(kept, ["ACME", "GLBX"])
        self.assertEqual([d["reason"] for d in dropped], ["duplicate", "not_allowed"])

    def test_not_a_list(self):
        self.assertEqual(admit("red", {"red"}, field="c"),
                         ([], [{"field": "c", "value": "red", "reason": "not_a_list"}]))

    def test_rows_checked_per_column(self):
        rows = [
            {"org": "acme", "metric": "revenue", "note": "kept as is"},
            {"org": "acme", "metric": None},
            {"org": "nobody", "metric": "revenue"},
            {"org": "acme", "metric": "vibes"},
            "not a row",
            {"org": "globex", "metric": "margin"},
        ]
        kept, dropped = admit_rows(rows, {"org": {"acme": "A", "globex": "G"}.get,
                                          "metric": {"revenue", "margin"}},
                                   field="needs", optional=("metric",), limit=2)
        self.assertEqual(kept, [{"org": "A", "metric": "revenue", "note": "kept as is"},
                                {"org": "A", "metric": None}])
        self.assertEqual([(d["reason"], d.get("column")) for d in dropped],
                         [("not_allowed", "org"), ("not_allowed", "metric"),
                          ("not_an_object", None), ("over_limit", None)])

    def test_missing_required_column_fails(self):
        kept, dropped = admit_rows([{"metric": "revenue"}], {"org": {"acme"}})
        self.assertEqual((kept, dropped[0]["column"]), ([], "org"))


NEEDS = [{"id": "n1", "kind": "passage"}, {"id": "n2", "kind": "value"}]


def verdict_reply(verdict, *rows):
    return {"verdict": verdict,
            "needs": [{"id": i, "state": s, "next": n} for i, s, n in rows]}


class VerdictTest(unittest.TestCase):
    def test_agreement_keeps_the_model_verdict(self):
        out = settle_verdict(verdict_reply("enough", ("n1", "met", None), ("n2", "met", None)),
                             NEEDS)
        self.assertEqual((out["status"], out["verdict"], out["overridden"]),
                         ("scored", "enough", False))

    def test_code_disagreement_overrides(self):
        def agree(need, state, suggestion):
            if need["kind"] == "passage" and state == "met":
                return "partly", {"action": "search", "value": "more"}
            return state

        out = settle_verdict(verdict_reply("enough", ("n1", "met", None), ("n2", "met", None)),
                             NEEDS, agree=agree)
        self.assertEqual((out["model_verdict"], out["verdict"], out["overridden"]),
                         ("enough", "gather_more", True))
        self.assertEqual(out["needs"][0], {"id": "n1", "state": "partly", "model_state": "met",
                                           "next": {"action": "search", "value": "more"}})

    def test_gather_more_with_everything_met_becomes_enough(self):
        out = settle_verdict(verdict_reply("gather_more", ("n1", "met", None),
                                           ("n2", "met", None)), NEEDS)
        self.assertEqual((out["verdict"], out["overridden"]), ("enough", True))

    def test_cannot_answer_stands(self):
        out = settle_verdict(verdict_reply("cannot_answer", ("n1", "met", None),
                                           ("n2", "met", None)), NEEDS)
        self.assertEqual((out["verdict"], out["overridden"]), ("cannot_answer", False))

    def test_unreported_need_is_not_met(self):
        # Regression: a need the model left out used to be ignored, so "enough" over a
        # subset of the needs was accepted unchanged.
        out = settle_verdict(verdict_reply("enough", ("n1", "met", None)), NEEDS)
        self.assertEqual((out["verdict"], out["overridden"], out["missing"]),
                         ("gather_more", True, ["n2"]))
        self.assertEqual(out["needs"][1]["state"], "not_met")

    def test_unknown_duplicate_and_rejected_suggestions_are_dropped(self):
        search = {"action": "search", "value": "q"}
        out = settle_verdict(
            verdict_reply("gather_more", ("n9", "met", None), ("n1", "met", search),
                          ("n1", "not_met", None), ("n2", "partly", {"action": "rm -rf"})),
            NEEDS, valid_next=lambda need, s: s.get("action") == "search")
        self.assertEqual([d["reason"] for d in out["dropped"]],
                         ["unknown_need", "next_rejected", "duplicate", "next_rejected"])
        self.assertEqual([r["next"] for r in out["needs"]], [None, None])

    def test_bad_shape_is_unscored(self):
        for value in (None, {"verdict": "enough"},
                      verdict_reply("probably", ("n1", "met", None)),
                      verdict_reply("enough", ("n1", "done", None)),
                      {"verdict": "enough", "needs": [{"id": "n1", "state": "met"}]}):
            out = settle_verdict(value, NEEDS)
            self.assertEqual((out["status"], out["verdict"]), ("unscored", None))

    def test_agree_must_return_a_state(self):
        with self.assertRaises(ValueError):
            settle_verdict(verdict_reply("enough", ("n1", "met", None)), NEEDS,
                           agree=lambda *a: "great")

    def test_code_verdict(self):
        out = code_verdict(NEEDS, lambda need: "met" if need["id"] == "n1"
                           else ("partly", {"action": "search", "value": "q"}))
        self.assertEqual((out["status"], out["verdict"]), ("code", "gather_more"))
        self.assertEqual(out["needs"][1]["next"], {"action": "search", "value": "q"})
        lenient = code_verdict(NEEDS, lambda need: "partly", enough_when=("met", "partly"))
        self.assertEqual(lenient["verdict"], "enough")


class SpendTest(unittest.TestCase):
    def test_bounds_validate(self):
        for bad in ({"rounds": 0}, {"calls": -1}, {"cost_usd": 1.0}, {"cost_usd": "-1"},
                    {"seconds": 0}):
            with self.assertRaises((ValueError, TypeError)):
                Bounds(**bad)

    def test_reservation_holds_the_ceiling_and_stays_stopped(self):
        spend = Spend(Bounds(cost_usd="1.00"), clock=Clock())
        first = spend.reserve("0.60")
        self.assertEqual(first, Decimal("0.60"))
        self.assertIsNone(spend.reserve("0.50"))
        self.assertEqual(spend.stopped, "cost_usd")
        spend.settle(first, "0.10")
        self.assertIsNone(spend.reserve("0.01"))     # sticky
        self.assertEqual(spend.summary()["cost_usd"], "0.100000")

    def test_unknown_cost_is_charged_at_the_estimate(self):
        spend = Spend(Bounds(), clock=Clock())
        spend.settle(spend.reserve("0.25"))
        self.assertEqual(spend.summary()["cost_usd"], "0.250000")

    def test_calls_and_seconds(self):
        clock = Clock()
        spend = Spend(Bounds(calls=1, seconds=10), clock=clock)
        self.assertIsNotNone(spend.reserve())
        self.assertIsNone(spend.reserve())
        self.assertEqual(spend.stopped, "calls")
        timed = Spend(Bounds(seconds=10), clock=clock)
        clock.t += 10
        self.assertIsNone(timed.reserve())
        self.assertEqual(timed.stopped, "seconds")

    def test_float_money_refused(self):
        spend = Spend(Bounds(), clock=Clock())
        with self.assertRaises(TypeError):
            spend.reserve(0.1)
        with self.assertRaises(ValueError):
            spend.reserve("NaN")

    def test_estimate_cost_rounds_up(self):
        # 7 chars / 3.5 = 2 tokens at $2/M = $0.000004; 1 output token at $8/M.
        self.assertEqual(estimate_cost(7, PRICE), "0.000004")
        self.assertEqual(estimate_cost(7, PRICE, max_output_tokens=1), "0.000012")
        self.assertEqual(estimate_cost(1, PRICE), "0.000001")
        with self.assertRaises(ValueError):
            estimate_cost(10, {"input": "1"})


class FanOutTest(unittest.TestCase):
    def test_results_in_job_order_with_real_costs(self):
        spend = Spend(Bounds(cost_usd="1.00"), clock=Clock())
        out = fan_out([1, 2, 3], lambda n: {"n": n, "cost": f"0.0{n}"}, spend,
                      estimate=lambda n: "0.10", cost=lambda r: r["cost"])
        self.assertEqual([r["result"]["n"] for r in out], [1, 2, 3])
        self.assertEqual(spend.summary()["cost_usd"], "0.060000")
        self.assertEqual(spend.summary()["reserved_usd"], "0.000000")

    def test_ceiling_holds_with_calls_in_flight(self):
        # Every estimate is honest, so no more calls may start than the ceiling covers,
        # even though all of them would be in flight at once.
        spend = Spend(Bounds(cost_usd="0.30"), clock=Clock())
        started, gate = [], threading.Event()

        def call(job):
            started.append(job)
            gate.wait(5)
            return "0.10"

        timer = threading.Timer(0.2, gate.set)
        timer.start()
        out = fan_out(range(6), call, spend, estimate=lambda job: "0.10", cost=lambda r: r,
                      max_workers=6)
        timer.cancel()
        self.assertEqual(len(started), 3)
        self.assertEqual([r["status"] for r in out], ["done"] * 3 + ["skipped"] * 3)
        self.assertEqual(out[3]["reason"], "cost_usd")
        self.assertEqual(spend.summary()["cost_usd"], "0.300000")

    def test_waits_for_in_flight_calls_before_giving_up(self):
        # Estimates run high: once the first calls settle cheaply, there is room again.
        spend = Spend(Bounds(cost_usd="0.25"), clock=Clock())
        out = fan_out(range(4), lambda job: "0.01", spend, estimate=lambda job: "0.10",
                      cost=lambda r: r)
        self.assertEqual([r["status"] for r in out], ["done"] * 4)
        self.assertIsNone(spend.stopped)

    def test_no_later_cheap_job_after_a_refusal(self):
        # Regression: after a large job was refused for cost, a later small one that
        # still fitted was sent anyway, past a stop already recorded as "bounds".
        spend = Spend(Bounds(cost_usd="0.10"), clock=Clock())
        sent = []
        out = fan_out(["big", "small"], lambda job: sent.append(job) or "0", spend,
                      estimate=lambda job: "0.50" if job == "big" else "0.01")
        self.assertEqual(sent, [])
        self.assertEqual([r["status"] for r in out], ["skipped", "skipped"])

    def test_errors_are_reported_and_charged(self):
        def call(job):
            if job == 2:
                raise RuntimeError("provider down")
            return None

        spend = Spend(Bounds(), clock=Clock())
        out = fan_out([1, 2], call, spend, estimate=lambda job: "0.05", cost=lambda r: r)
        self.assertEqual(out[1]["status"], "error")
        self.assertIsInstance(out[1]["error"], RuntimeError)
        self.assertEqual(spend.summary()["cost_usd"], "0.100000")


class RunRoundsTest(unittest.TestCase):
    def run_script(self, script, bounds=Bounds(rounds=3), clock=None):
        calls = []

        def round_fn(round_no, rounds_left, spend):
            calls.append((round_no, rounds_left))
            step = script[round_no - 1]
            return step(spend) if callable(step) else step

        out = run_rounds(round_fn, Spend(bounds, clock=clock or Clock()))
        return out, calls

    def test_enough_and_cannot_answer_stop(self):
        for verdict in ("enough", "cannot_answer"):
            out, calls = self.run_script([{"verdict": verdict, "found": ["a"]}])
            self.assertEqual((out["stopped"], out["bound"], len(calls)), (verdict, None, 1))

    def test_nothing_new(self):
        out, calls = self.run_script([{"verdict": "gather_more", "found": ["a", "b"]},
                                      {"verdict": "gather_more", "found": ["b", "a"]}])
        self.assertEqual((out["stopped"], calls), ("nothing_new", [(1, 2), (2, 1)]))

    def test_rounds_bound(self):
        out, calls = self.run_script([{"verdict": "gather_more", "found": [n]}
                                      for n in range(3)])
        self.assertEqual((out["stopped"], out["bound"], len(calls)), ("bounds", "rounds", 3))
        self.assertEqual(calls[-1], (3, 0))

    def test_unscored_and_own_stop(self):
        self.assertEqual(self.run_script([{"verdict": None, "found": ["a"]}])[0]["stopped"],
                         "unscored")
        out, _ = self.run_script([{"verdict": "enough", "stop": "server_stop"}])
        self.assertEqual(out["stopped"], "server_stop")

    def test_refused_reservation_beats_the_verdict(self):
        def spends_too_much(spend):
            spend.reserve("5.00")
            return {"verdict": "enough", "found": ["a"]}

        out, _ = self.run_script([spends_too_much])
        self.assertEqual((out["stopped"], out["bound"]), ("bounds", "cost_usd"))

    def test_verdict_on_the_last_affordable_call_counts(self):
        def spends_exactly(spend):
            spend.settle(spend.reserve("1.00"))
            return {"verdict": "enough", "found": ["a"]}

        out, _ = self.run_script([spends_exactly], bounds=Bounds(cost_usd="1.00"))
        self.assertEqual(out["stopped"], "enough")
        self.assertEqual(out["cost_usd"], "1.000000")

    def test_time_runs_out_between_rounds(self):
        clock = Clock()

        def slow(spend):
            clock.t += 60
            return {"verdict": "gather_more", "found": [clock.t]}

        out, calls = self.run_script([slow, slow, slow], bounds=Bounds(seconds=100),
                                     clock=clock)
        self.assertEqual((out["stopped"], out["bound"], len(calls)), ("bounds", "seconds", 2))

    def test_unhashable_found_keys(self):
        out, _ = self.run_script([{"verdict": "gather_more", "found": [{"h": 1}]},
                                  {"verdict": "gather_more", "found": [{"h": 1}]}])
        self.assertEqual(out["stopped"], "nothing_new")


class ExportsTest(unittest.TestCase):
    def test_all_names_exist(self):
        for name in agentloop.__all__:
            self.assertTrue(hasattr(agentloop, name), name)


if __name__ == "__main__":
    unittest.main()
