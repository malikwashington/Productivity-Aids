import unittest

from llmkit import dedupe

# 400 distinct words give 396 five-word shingles. Swapping two words changes at most
# ten of them (Jaccard ~0.95); a different vocabulary shares none. Both sit well away
# from the 0.9 threshold.
_BASE = [f"word{i}" for i in range(400)]


def body(*swaps):
    toks = list(_BASE)
    for i, pos in enumerate(swaps):
        toks[pos] = f"changed{i}"
    return " ".join(toks)


SAME_A, SAME_B = body(), body(10, 200)
OTHER = " ".join(f"other{i}" for i in range(400))
PLACE_WORDS = {"remote", "anywhere"}


def rec(rid, owner="Acme", name="Data Engineer", place="Springfield", text=SAME_A,
        status="open"):
    return {"id": rid, "owner": owner, "name": name, "place": place, "text": text,
            "status": status}


def key(r):
    return (dedupe.normalize(r["owner"]), dedupe.normalize(r["name"]))


def places(r):
    return set(dedupe.normalize(r["place"]).split()) - PLACE_WORDS


def conflict(a, b):
    pa, pb = places(a), places(b)
    return bool(pa and pb and not pa & pb)


READS = []


def body_of(r):
    READS.append(r["id"])
    return r["text"]


def run(records, **kw):
    kw.setdefault("key_fn", key)
    kw.setdefault("body_fn", body_of)
    kw.setdefault("conflict_fn", conflict)
    kw.setdefault("id_fn", lambda r: r["id"])
    return dedupe.fold(records, **kw)


def ids(rows):
    return [r["id"] for r in rows]


class SimilarityTest(unittest.TestCase):
    def test_fixture_sits_either_side_of_threshold(self):
        sa = dedupe.shingles(SAME_A)
        self.assertGreater(dedupe.jaccard(sa, dedupe.shingles(SAME_B)), 0.9)
        self.assertEqual(dedupe.jaccard(sa, dedupe.shingles(OTHER)), 0.0)
        self.assertEqual(dedupe.jaccard(set(), set()), 0.0)

    def test_normalize(self):
        self.assertEqual(dedupe.normalize("Forward-Deployed  Engineer!"),
                         "forward deployed engineer")


class BatchFoldTest(unittest.TestCase):
    def setUp(self):
        READS.clear()

    def test_near_identical_folds_onto_first(self):
        res = run([rec("1"), rec("2", name="data-engineer", text=SAME_B)])
        self.assertEqual(ids(res.primaries), ["1"])
        group = res.groups[0]
        self.assertEqual(group["primary"]["id"], "1")
        self.assertEqual(ids(d["record"] for d in group["duplicates"]), ["2"])
        self.assertGreater(group["duplicates"][0]["similarity"], 0.9)

    def test_different_body_or_conflict_stays_separate(self):
        res = run([rec("1"), rec("2", text=OTHER), rec("3", place="Shelbyville")])
        self.assertEqual(ids(res.primaries), ["1", "2", "3"])
        self.assertEqual(res.groups, [])

    def test_generic_place_is_not_a_conflict(self):
        res = run([rec("1", place="Remote"), rec("2")])
        self.assertEqual(ids(res.primaries), ["1"])

    def test_conflict_checked_before_any_body_read(self):
        run([rec("1"), rec("2", place="Shelbyville"), rec("3", owner="Other")])
        self.assertEqual(READS, [])

    def test_each_body_read_once(self):
        run([rec(str(i)) for i in range(5)])
        self.assertEqual(sorted(READS), ["0", "1", "2", "3", "4"])

    def test_duplicates_point_at_primaries_only(self):
        res = run([rec(str(i)) for i in range(6)])
        self.assertEqual(len(res.groups), 1)
        self.assertEqual(len(res.groups[0]["duplicates"]), 5)

    def test_empty_body_never_folds(self):
        res = run([rec("1", text=""), rec("2", text=""), rec("3"), rec("4", text="")])
        self.assertEqual(ids(res.primaries), ["1", "2", "3", "4"])

    def test_falsy_key_never_folds(self):
        res = run([rec("1"), rec("2")], key_fn=lambda r: None)
        self.assertEqual(ids(res.primaries), ["1", "2"])

    def test_protected_is_held_and_still_attracts(self):
        res = run([rec("1"), rec("2", status="edited"), rec("3")],
                  protected_fn=lambda r: r["status"] == "edited")
        self.assertEqual(ids(res.primaries), ["1", "2"])
        self.assertEqual([(h["record"]["id"], h["held_by"]) for h in res.held],
                         [("2", "protected")])
        self.assertEqual(ids(d["record"] for d in res.groups[0]["duplicates"]), ["3"])

    def test_without_id_fn_the_same_object_is_not_its_own_twin(self):
        records = [rec("1"), rec("2")]
        res = dedupe.fold(records, key_fn=key, body_fn=body_of, existing=records)
        self.assertEqual(ids(res.primaries), ["1"])


class CorpusFoldTest(unittest.TestCase):
    def test_folds_onto_an_earlier_primary(self):
        res = run([rec("2", text=SAME_B)], existing=[rec("1")])
        self.assertEqual(res.primaries, [])
        self.assertEqual(res.groups[0]["primary"]["id"], "1")

    def test_existing_keeps_primacy_and_order(self):
        res = run([rec("9")], existing=[rec("1"), rec("2")])
        self.assertEqual(res.groups[0]["primary"]["id"], "1")

    def test_non_target_is_skipped_and_reported(self):
        closed = lambda r: r["status"] != "closed"  # noqa: E731
        res = run([rec("2")], existing=[rec("1", status="closed")], target_fn=closed)
        self.assertEqual(ids(res.primaries), ["2"])
        self.assertEqual(res.held[0]["held_by"], "not a target")
        res = run([rec("3")], existing=[rec("1", status="closed"), rec("2")],
                  target_fn=closed)
        self.assertEqual(res.groups[0]["primary"]["id"], "2")
        self.assertEqual(res.held, [])

    def test_refolding_a_corpus_against_itself(self):
        corpus = [rec("1"), rec("2", text=SAME_B)]
        res = run([dict(r) for r in corpus], existing=corpus)
        self.assertEqual(ids(res.primaries), ["1"])
        self.assertEqual(ids(d["record"] for d in res.groups[0]["duplicates"]), ["2"])

    def test_cycles_accumulate_on_the_first_primary(self):
        store = []
        for i in range(1, 4):
            res = run([rec(str(i), text=SAME_B)], existing=store)
            store.extend(res.primaries)
        self.assertEqual(ids(store), ["1"])

    def test_deterministic(self):
        outs = {repr([(g["primary"]["id"], ids(d["record"] for d in g["duplicates"]))
                      for g in run([rec(f"n{i}") for i in range(4)],
                                   existing=[rec("o1"), rec("o2")]).groups])
                for _ in range(3)}
        self.assertEqual(len(outs), 1)


if __name__ == "__main__":
    unittest.main()
