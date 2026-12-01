import json
import re
import unittest

from llmkit import filtercheck as fc

ALLOWED = re.compile(r"engineer|architect", re.I)


def decide(rec):
    if not ALLOWED.search(rec["title"]):
        return False, "title"
    if rec.get("region") == "abroad":
        return False, "region"
    return True, ""


def narrower(rec):
    if not re.search(r"architect", rec["title"], re.I):
        return False, "title"
    return decide(rec)


def corpus():
    return [
        {"id": "a", "title": "Data Engineer", "region": "home"},
        {"id": "b", "title": "Solutions Architect", "region": "home"},
        {"id": "c", "title": "Barista", "region": "home"},
        {"id": "d", "title": "Data Engineer", "region": "abroad"},
    ]


class CaptureTest(unittest.TestCase):
    def test_decisions_counts_and_no_content(self):
        snap = fc.capture(corpus(), decide, id_key="id", input_keys=["title", "region"],
                          source=decide)
        self.assertEqual(snap["decisions"]["a"], {"keep": True, "reason": ""})
        self.assertEqual(snap["decisions"]["d"], {"keep": False, "reason": "region"})
        self.assertEqual(snap["counts"]["kept"], 2)
        self.assertEqual(snap["counts"]["by_reason"], {"region": 1, "title": 1})
        self.assertEqual(len(snap["source_sha256"]), 64)
        self.assertNotIn("Barista", json.dumps(snap))

    def test_order_independent(self):
        a = fc.capture(corpus(), decide, id_key="id", input_keys=["title"])
        b = fc.capture(list(reversed(corpus())), decide, id_key="id", input_keys=["title"])
        self.assertEqual(json.dumps(a), json.dumps(b))

    def test_missing_id_and_conflicting_duplicate_raise(self):
        with self.assertRaises(ValueError):
            fc.capture([{"title": "x"}], decide, id_key="id")
        clash = corpus() + [{"id": "a", "title": "Barista", "region": "home"}]
        with self.assertRaises(ValueError):
            fc.capture(clash, decide, id_key="id", input_keys=["title"])
        repeat = corpus() + [dict(corpus()[0])]
        snap = fc.capture(repeat, decide, id_key="id", input_keys=["title"])
        self.assertEqual(snap["counts"]["duplicate_ids"], 1)

    def test_bad_decide_return_is_rejected(self):
        with self.assertRaises(TypeError):
            fc.capture(corpus(), lambda r: "keep", id_key="id")

    def test_source_hash_tracks_code(self):
        self.assertNotEqual(fc.source_hash(decide), fc.source_hash(narrower))
        self.assertEqual(fc.source_hash([decide, "x"]), fc.source_hash([decide, "x"]))


class DiffTest(unittest.TestCase):
    def test_code_change_is_a_same_input_regression(self):
        before = fc.capture(corpus(), decide, id_key="id", input_keys=["title", "region"],
                            source=decide)
        after = fc.capture(corpus(), narrower, id_key="id", input_keys=["title", "region"],
                           source=narrower)
        d = fc.diff(before, after)
        self.assertTrue(d["code_changed"])
        self.assertEqual([r["id"] for r in d["newly_dropped"]], ["a"])
        self.assertIs(d["newly_dropped"][0]["input_changed"], False)
        self.assertEqual(d["counts"]["newly_dropped_same_input"], 1)
        self.assertEqual([r["id"] for r in d["reason_changed"]], ["d"])
        self.assertEqual(d["counts"]["unchanged"], 2)

    def test_data_change_with_same_code(self):
        before = fc.capture(corpus(), decide, id_key="id", input_keys=["title"], source=decide)
        moved = corpus()
        moved[0] = {"id": "a", "title": "Barista", "region": "home"}
        moved[2] = {"id": "c", "title": "Platform Engineer", "region": "home"}
        moved.append({"id": "e", "title": "Data Engineer"})
        after = fc.capture(moved, decide, id_key="id", input_keys=["title"], source=decide)
        d = fc.diff(before, after)
        self.assertIs(d["code_changed"], False)
        self.assertIs(d["newly_dropped"][0]["input_changed"], True)
        self.assertEqual(d["counts"]["newly_dropped_same_input"], 0)
        self.assertEqual([r["id"] for r in d["newly_kept"]], ["c"])
        self.assertEqual(d["only_in_after"], ["e"])

    def test_unknown_when_hashes_absent(self):
        before = fc.capture(corpus(), decide, id_key="id")
        after = fc.capture(corpus(), narrower, id_key="id")
        d = fc.diff(before, after)
        self.assertIsNone(d["code_changed"])
        self.assertIsNone(d["newly_dropped"][0]["input_changed"])

    def test_rejects_non_snapshot(self):
        with self.assertRaises(ValueError):
            fc.diff({"kind": "other"}, fc.capture([], decide, id_key="id"))


class AuditTest(unittest.TestCase):
    GOOD = ["Solutions Architect", "Solutions Engineer", "Solutions Consultant"]
    BAD = ["Warehouse Associate", "Warehouse Picker", "Warehouse Loader"]

    def test_weights_are_signed_and_finite(self):
        w = fc.token_weights(self.GOOD, self.BAD, min_support=1)
        self.assertGreater(w["solutions"], 0)
        self.assertLess(w["warehouse"], 0)
        self.assertTrue(all(abs(v) < 100 for v in w.values()))

    def test_min_support_leaves_rare_tokens_weightless(self):
        good = ["Data Warehouse Developer"] + ["Solutions Architect"] * 5
        bad = ["Retail Associate"] * 5
        self.assertNotIn("warehouse", fc.token_weights(good, bad, min_support=3))
        self.assertIn("solutions", fc.token_weights(good, bad, min_support=3))

    def test_score_thin_and_diluted(self):
        w = fc.token_weights(["Solutions Manager"], ["Warehouse Associate"], min_support=1)
        self.assertEqual(fc.score("Solutions", w), (None, []))
        tight, evidence = fc.score("Solutions Manager", w)
        diluted, _ = fc.score("Solutions Manager Zzz Qqq Xxx", w)
        self.assertGreater(tight, diluted)
        self.assertEqual({t for t, _ in evidence}, {"solutions", "manager"})

    def test_rank_dropped_orders_counts_and_dismisses(self):
        w = fc.token_weights(self.GOOD + ["Customer Engineer"] * 3,
                             self.BAD + ["Customer Service Rep"] * 3, min_support=1)
        dropped = ["Solutions Engineer II", "Solutions Engineer II", "Warehouse Associate",
                   "Customer Engineer", "Solutions"]
        out = fc.rank_dropped(dropped, w)
        self.assertEqual(out["rows"][0]["text"], "Solutions Engineer II")
        self.assertEqual(out["rows"][0]["count"], 2)
        self.assertEqual(out["rows"][-1]["text"], "Warehouse Associate")
        self.assertEqual(out["too_thin"], 1)

        out = fc.rank_dropped(dropped, w, dismissed={"re:^customer\\b"})
        self.assertEqual(out["dismissed"], 1)
        self.assertNotIn("Customer Engineer", [r["text"] for r in out["rows"]])
        shown = fc.rank_dropped(dropped, w, dismissed={"customer"}, show_dismissed=True)
        self.assertIn("customer", [r["dismissed_by"] for r in shown["rows"]])

    def test_dismissal_with_hash_is_literal(self):
        self.assertEqual(fc.dismissed_by("C# Developer", {"c# developer"}), "c# developer")
        self.assertIsNone(fc.dismissed_by("Account Executive", {"c# developer"}))


if __name__ == "__main__":
    unittest.main()
