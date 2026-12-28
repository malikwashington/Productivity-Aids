import json
import unittest
from fractions import Fraction

from llmkit import retrieval as rt
from llmkit.dedupe import shingles


class CutPassagesTest(unittest.TestCase):
    def test_covers_text_and_respects_max(self):
        text = "One two three. Four five six. " * 40
        cuts = rt.cut_passages(text, 100)
        self.assertEqual(cuts[0][0], 0)
        self.assertEqual(cuts[-1][1], len(text))
        for (s1, e1), (s2, _) in zip(cuts, cuts[1:]):
            self.assertEqual(e1, s2)
        self.assertTrue(all(0 < e - s <= 100 for s, e in cuts))

    def test_prefers_sentence_end_in_last_fifth(self):
        text = "a" * 85 + ". " + "b" * 50
        self.assertEqual(rt.cut_passages(text, 100)[0], (0, 86))

    def test_hard_cut_without_sentence_end(self):
        self.assertEqual(rt.cut_passages("x" * 250, 100), [(0, 100), (100, 200), (200, 250)])

    def test_empty_and_bad_max(self):
        self.assertEqual(rt.cut_passages("", 10), [])
        with self.assertRaises(ValueError):
            rt.cut_passages("abc", 0)


class RRFTest(unittest.TestCase):
    def test_items_in_both_lists_win(self):
        fused = rt.rrf_fuse(["a", "b", "c"], ["c", "d", "a"], k=10)
        self.assertEqual(fused[:2], ["a", "c"])
        self.assertEqual(set(fused), {"a", "b", "c", "d"})

    def test_ties_follow_list_order_not_hashing(self):
        # x and y each appear once at rank 1: equal scores, first list wins.
        self.assertEqual(rt.rrf_fuse(["x"], ["y"]), ["x", "y"])
        self.assertEqual(rt.rrf_fuse(["y"], ["x"]), ["y", "x"])

    def test_three_lists_and_key(self):
        a = [{"id": 1, "src": "kw"}, {"id": 2, "src": "kw"}]
        b = [{"id": 2, "src": "vec"}, {"id": 3, "src": "vec"}]
        c = [{"id": 2, "src": "x"}]
        fused = rt.rrf_fuse(a, b, c, key=lambda r: r["id"])
        self.assertEqual([r["id"] for r in fused], [2, 1, 3])
        self.assertEqual(fused[0]["src"], "kw")   # object from the earliest list

    def test_single_list_and_duplicates(self):
        self.assertEqual(rt.rrf_fuse(["a", "b", "a", "c"]), ["a", "b", "c"])
        self.assertEqual(rt.rrf_fuse([], ["q"]), ["q"])
        self.assertEqual(rt.rrf_fuse(), [])

    def test_rrf_scores_order_and_values(self):
        out = rt.rrf_scores(["a", "b", "c"], ["c", "a", "d"])
        self.assertEqual([i for i, _ in out], ["a", "c", "b", "d"])
        self.assertEqual(out[0][1], Fraction(1, 61) + Fraction(1, 62))
        self.assertEqual(out[2][1], Fraction(1, 62))

    def test_rrf_fuse_is_the_projection_of_rrf_scores(self):
        lists = (["a", "b", "c"], ["c", "a", "d"], ["d", "a"])
        self.assertEqual(rt.rrf_fuse(*lists, k=10),
                         [i for i, _ in rt.rrf_scores(*lists, k=10)])

    def test_rrf_scores_with_key_keeps_the_earliest_object(self):
        out = rt.rrf_scores([("a", 9), ("b", 8)], [("b", 1.0), ("c", 0.5)],
                            key=lambda p: p[0])
        self.assertEqual(out, [(("b", 8), Fraction(1, 62) + Fraction(1, 61)),
                               (("a", 9), Fraction(1, 61)),
                               (("c", 0.5), Fraction(1, 62))])


SENT = "the board approved a new share buyback program worth two billion dollars"


class CollapseTest(unittest.TestCase):
    def rows(self):
        return [
            {"id": 1, "g": "A", "t": SENT + " in march"},
            {"id": 2, "g": "A", "t": "  THE board approved a new share buyback program "
                                     "worth two billion dollars IN march"},
            {"id": 3, "g": "B", "t": SENT + " in march"},
            {"id": 4, "g": "A", "t": SENT + " in june after review"},
            {"id": 5, "g": "A", "t": "an unrelated passage about supply chain risk"},
            {"id": 6, "g": "A", "t": ""},
        ]

    def test_exact_then_near_within_group(self):
        out = rt.collapse(self.rows(), lambda r: r["t"], lambda r: r["g"])
        self.assertEqual([c.item["id"] for c in out], [1, 3, 5, 6])
        self.assertEqual([r["id"] for r in out[0].exact], [2])
        self.assertEqual([r["id"] for r in out[0].near], [4])

    def test_near_absorbs_exact_copies_of_folded_result(self):
        rows = [{"t": SENT + " in march", "id": 1},
                {"t": SENT + " in june after review", "id": 2},
                {"t": SENT + " in june after review", "id": 3}]
        out = rt.collapse(rows, lambda r: r["t"])
        self.assertEqual(len(out), 1)
        self.assertEqual([r["id"] for r in out[0].near], [2, 3])

    def test_switches(self):
        rows = self.rows()
        no_near = rt.collapse(rows, lambda r: r["t"], lambda r: r["g"], near_share=None)
        self.assertEqual([c.item["id"] for c in no_near], [1, 3, 4, 5, 6])
        no_exact = rt.collapse(rows, lambda r: r["t"], lambda r: r["g"], exact=False,
                               near_share=None)
        self.assertEqual(len(no_exact), len(rows))
        with self.assertRaises(ValueError):
            rt.collapse(rows, lambda r: r["t"], near_share=0)

    def test_overlap_is_containment(self):
        short = shingles(SENT)
        longer = shingles(SENT + " and much more text that goes on for a while")
        self.assertEqual(rt.overlap(short, longer), 1.0)
        self.assertEqual(rt.overlap(set(), longer), 0.0)


class ScoringTest(unittest.TestCase):
    def test_hit_at_k(self):
        self.assertEqual(rt.hit_at_k(["a", "b", "c"], {"c"}, ks=(1, 3)), {1: False, 3: True})
        self.assertEqual(rt.hit_at_k([], {"c"}, ks=(5,)), {5: False})
        self.assertEqual(rt.hit_at_k([{"id": 2}], [2], ks=(1,), key=lambda r: r["id"]),
                         {1: True})

    def test_chance(self):
        self.assertAlmostEqual(rt.chance_at_k(0.2, 10), 1 - 0.8 ** 10)
        self.assertEqual(rt.chance_at_k(0, 5), 0)
        self.assertEqual(rt.chance_at_k(1, 1), 1)
        with self.assertRaises(ValueError):
            rt.chance_at_k(1.5, 1)

    def test_summarise_reports_chance_next_to_rate(self):
        rows = [{"hit": {5: True}, "chance": {5: 0.9}},
                {"hit": {5: True}, "chance": {5: 0.7}},
                {"hit": {5: False}, "chance": None}]
        out = rt.summarise(rows, ks=(5,))
        self.assertEqual(out[5]["hits"], 2)
        self.assertEqual(out[5]["of"], 3)
        self.assertAlmostEqual(out[5]["rate"], 2 / 3)
        self.assertAlmostEqual(out[5]["chance"], 0.8)

    def test_summarise_json_rows_and_empty(self):
        rows = json.loads(json.dumps([{"hit": {5: True}, "chance": {5: 0.5}}]))
        self.assertEqual(rt.summarise(rows, ks=(5,))[5]["chance"], 0.5)
        self.assertEqual(rt.summarise([], ks=(5,))[5],
                         {"hits": 0, "of": 0, "rate": None, "chance": None})


if __name__ == "__main__":
    unittest.main()
