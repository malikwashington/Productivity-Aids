import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from llmkit.drift import cli, compare, records, sample, shadow, spread

FP = {"rubric": "sha256:r1", "model": "m1", "input": "sha256:i1", "passes": 1}


def rec(rid, grade, *, passes=None, fp=FP, dims=None):
    out = {"id": rid, "grade": grade}
    if passes is not None:
        out["passes"] = passes
    if fp is not None:
        out["fingerprint"] = dict(fp)
    if dims is not None:
        out["dimensions"] = dims
    return out


def store(n=200):
    return [rec(f"r{i:03d}", (i * 37) % 101) for i in range(n)]


class SpreadTest(unittest.TestCase):
    def test_single_pass_is_excluded_not_counted_as_zero(self):
        rows = [rec("a", 50, passes=[40, 50]), rec("b", 50, passes=[50, 70])]
        rows += [rec(f"u{i}", 50, passes=[50]) for i in range(98)]
        agg = spread.aggregate(rows)
        self.assertEqual((agg["records"], agg["measured"]), (100, 2))
        self.assertEqual(agg["max_spread"]["mean"], 15.0)

    def test_dimensions_take_the_worst_dimension(self):
        passes = [{"grade": 50, "dimensions": {"a": 40, "b": 60}},
                  {"grade": 52, "dimensions": {"a": 44, "b": 80}}]
        self.assertEqual(spread.max_spread(rec("x", 51, passes=passes)), 20)
        agg = spread.aggregate([rec("x", 51, passes=passes)])
        self.assertEqual(agg["by_dimension"]["b"]["mean"], 20.0)

    def test_malformed_passes_are_dropped_whole(self):
        self.assertIsNone(spread.pass_spread([50, "high"]))
        self.assertIsNone(spread.pass_spread([True, 50]))
        self.assertIsNone(spread.pass_spread([{"dimensions": {"a": 1}},
                                              {"dimensions": {"b": 1}}]))
        self.assertIsNone(spread.pass_spread([50, {"dimensions": {"a": 1}}]))

    def test_low_coverage_refuses_to_compare(self):
        thin = spread.aggregate([rec("a", 1, passes=[1, 9])] +
                                [rec(f"u{i}", 1) for i in range(999)])
        self.assertTrue(thin["low_coverage"])
        moved = spread.delta(thin, thin)
        self.assertFalse(moved["comparable"])
        self.assertFalse(moved["breach"])

    def test_noisier_breaches_quieter_does_not(self):
        quiet = spread.aggregate([rec(f"q{i}", 50, passes=[50, 54]) for i in range(60)],
                                 spread_warn=15)
        loud = spread.aggregate([rec(f"l{i}", 50, passes=[40, 60]) for i in range(60)],
                                spread_warn=15)
        self.assertTrue(spread.delta(quiet, loud)["breach"])
        self.assertFalse(spread.delta(loud, quiet)["breach"])

    def test_changed_spread_warn_is_not_comparable(self):
        a = spread.aggregate([rec(f"q{i}", 50, passes=[50, 54]) for i in range(60)],
                             spread_warn=15)
        b = dict(a, spread_warn=25)
        self.assertFalse(spread.delta(a, b)["comparable"])


class SampleTest(unittest.TestCase):
    def test_funnel_accounts_for_every_record(self):
        rows = store(20) + [rec("r000", 5), {"grade": 5}, rec("x", None), "junk",
                            rec("skip", 10)]
        kept, funnel = sample.eligible(rows, exclude=lambda r: r["id"] == "skip")
        self.assertEqual(funnel["duplicate_id"], 1)
        self.assertEqual(funnel["excluded"], 1)
        self.assertEqual(funnel["records"], sum(v for k, v in funnel.items() if k != "records"))
        self.assertEqual(len(kept), 20)

    def test_equal_share_per_band_and_shortfall_moves_on(self):
        doc = sample.select(store(), size=40, seed="s")
        self.assertEqual(len(doc["selected"]), 40)
        self.assertEqual(set(doc["quotas"].values()), {10})
        rows = store() + [rec(f"top{i}", 99) for i in range(3)]
        rows = [r for r in rows if r["grade"] < 75 or r["id"].startswith("top")]
        doc = sample.select(rows, size=40, seed="s")
        self.assertEqual(doc["quotas"][">=75"], 3)
        self.assertEqual(len(doc["selected"]), 40)

    def test_deterministic_seeded_and_stable_under_growth(self):
        base = store()
        ids = lambda d: [r["id"] for r in d["selected"]]
        a = sample.select(base, seed="w1")
        self.assertEqual(ids(a), ids(sample.select(list(reversed(base)), seed="w1")))
        self.assertNotEqual(set(ids(a)), set(ids(sample.select(base, seed="w2"))))
        grown = sample.select(base + [rec(f"new{i}", 60) for i in range(20)], seed="w1")
        self.assertGreaterEqual(len(set(ids(a)) & set(ids(grown))), 40)

    def test_selected_are_copies(self):
        base = store(10)
        doc = sample.select(base, size=5)
        doc["selected"][0]["grade"] = -1
        self.assertNotIn(-1, [r["grade"] for r in base])

    def test_bad_cuts_raise(self):
        with self.assertRaises(ValueError):
            sample.select(store(), cuts=(50, 50))
        self.assertEqual(records.band_labels((40, 60)), ["<40", "[40,60)", ">=60"])
        self.assertEqual(records.band_of(40, (40, 60)), "[40,60)")


class CompareTest(unittest.TestCase):
    def pair(self, delta=0.0, n=50, fp=FP, new_fp=FP):
        stored = [rec(f"r{i}", 30 + i, fp=fp) for i in range(n)]
        new = [rec(f"r{i}", 30 + i + delta, fp=new_fp) for i in range(n)]
        return stored, new

    def test_match_and_drift(self):
        self.assertEqual(compare.compare_grades(*self.pair(0.5))["verdict"], "MATCH")
        report = compare.compare_grades(*self.pair(-7.5))
        self.assertEqual(report["verdict"], "DRIFT")
        self.assertTrue(report["breach"])

    def test_band_flip_rate_is_its_own_breach(self):
        stored = [rec(f"r{i}", 74) for i in range(10)]
        new = [rec(f"r{i}", 76 if i < 3 else 74) for i in range(10)]
        report = compare.compare_grades(stored, new)
        self.assertEqual(report["verdict"], "DRIFT")
        self.assertTrue(any("band flip" in b for b in report["breaches"]))

    def test_model_change_is_drift_not_expected(self):
        report = compare.compare_grades(*self.pair(9, new_fp=dict(FP, model="m2")))
        self.assertEqual(report["verdict"], "DRIFT")
        self.assertIn("model", report["why"][0])

    def test_rubric_change_is_expected_and_names_records(self):
        report = compare.compare_grades(*self.pair(9, new_fp=dict(FP, rubric="sha256:r2")))
        self.assertEqual(report["verdict"], "EXPECTED_CHANGE")
        self.assertFalse(report["breach"])
        self.assertEqual(len(report["affected"]), 50)

    def test_pass_count_mismatch_is_inconclusive(self):
        report = compare.compare_grades(*self.pair(0, new_fp=dict(FP, passes=3)))
        self.assertEqual(report["verdict"], "INCONCLUSIVE")
        self.assertTrue(report["breach"])
        self.assertIn("baseline noise", report["incomparable"][0]["reasons"][0])

    def test_unknown_pass_count_is_not_assumed(self):
        no_passes = {k: v for k, v in FP.items() if k != "passes"}
        report = compare.compare_grades(*self.pair(0, fp=no_passes, new_fp=no_passes))
        self.assertEqual(report["verdict"], "INCONCLUSIVE")
        stored, new = self.pair(0, fp=no_passes, new_fp=no_passes)
        for s, n in zip(stored, new):
            s["passes"], n["passes"] = [s["grade"]], [n["grade"]]
        self.assertEqual(compare.compare_grades(stored, new)["verdict"], "MATCH")

    def test_null_and_missing_fingerprints_are_inconclusive(self):
        null = dict(FP, rubric=None)
        self.assertEqual(compare.compare_grades(*self.pair(0, fp=null, new_fp=null))["verdict"],
                         "INCONCLUSIVE")
        self.assertEqual(compare.compare_grades(*self.pair(0, fp=None))["verdict"], "INCONCLUSIVE")
        one_sided = dict(FP, temperature=0)
        self.assertEqual(compare.compare_grades(*self.pair(0, new_fp=one_sided))["verdict"],
                         "INCONCLUSIVE")

    def test_nothing_answered_is_inconclusive_not_match(self):
        stored, _ = self.pair()
        report = compare.compare_grades(stored, [])
        self.assertEqual(report["verdict"], "INCONCLUSIVE")
        self.assertTrue(report["breach"])

    def test_missing_rate_limit(self):
        stored, new = self.pair()
        self.assertEqual(compare.compare_grades(stored, new[:46])["verdict"], "MATCH")
        self.assertEqual(compare.compare_grades(stored, new[:44])["verdict"], "INCONCLUSIVE")

    def test_regrade_sample_collects_failures_and_cannot_mutate(self):
        stored = [rec("a", 50), rec("b", 60), rec("c", 70)]

        def regrade(record):
            record["grade"] = 0
            if record["id"] == "b":
                raise RuntimeError("timeout")
            if record["id"] == "c":
                return {"grade": "high"}
            return {"grade": 51}

        out = compare.regrade_sample(stored, regrade, fingerprint=FP)
        self.assertEqual([r["id"] for r in out["regraded"]], ["a"])
        self.assertEqual(out["regraded"][0]["fingerprint"], FP)
        self.assertEqual([f["id"] for f in out["failed"]], ["b", "c"])
        self.assertEqual([r["grade"] for r in stored], [50, 60, 70])


class ShadowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, "runs", "nested"))
        self.store_path = os.path.join(self.root, "store.json")
        with open(self.store_path, "w") as fh:
            json.dump(store(60), fh)

    def tearDown(self):
        self.tmp.cleanup()

    def test_guard_raises_on_a_file_write(self):
        with self.assertRaises(shadow.ShadowViolation):
            with shadow.guard(["store.json"], root=self.root):
                with open(self.store_path, "a") as fh:
                    fh.write(" ")

    def test_guard_sees_nested_dir_writes_and_creation(self):
        with self.assertRaises(shadow.ShadowViolation):
            with shadow.guard(["runs"], root=self.root):
                open(os.path.join(self.root, "runs", "nested", "x.json"), "w").close()
        with self.assertRaises(shadow.ShadowViolation):
            with shadow.guard(["absent.json"], root=self.root):
                open(os.path.join(self.root, "absent.json"), "w").close()

    def test_guard_allows_reads_and_needs_paths(self):
        with shadow.guard(["store.json", "runs"], root=self.root):
            records.load_records(self.store_path)
        with self.assertRaises(ValueError):
            with shadow.guard([]):
                pass

    def test_check_holds_and_catches_a_writing_regrade(self):
        doc = sample.select(records.load_records(self.store_path), size=20, seed="s")
        report = compare.check(doc["selected"], lambda r: {"grade": r["grade"]},
                               protect=["store.json"], root=self.root, fingerprint=FP)
        self.assertEqual(report["verdict"], "MATCH")
        self.assertTrue(report["shadow"]["verified_unchanged"])

        def writes_back(record):
            with open(self.store_path, "w") as fh:
                json.dump([record], fh)
            return {"grade": record["grade"]}

        with self.assertRaises(shadow.ShadowViolation):
            compare.check(doc["selected"], writes_back, protect=["store.json"],
                          root=self.root, fingerprint=FP)
        with self.assertRaises(ValueError):
            compare.check(doc["selected"], writes_back, protect=[])


class CliTest(unittest.TestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def test_sample_then_compare_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            p = lambda name: os.path.join(d, name)
            rows = [rec(f"r{i:03d}", (i * 37) % 101, passes=[(i * 37) % 101] * 2,
                        fp=dict(FP, passes=2)) for i in range(120)]
            with open(p("store.json"), "w") as fh:
                json.dump({"records": rows}, fh)
            code, text = self.run_cli("spread", "--records", p("store.json"),
                                      "--out", p("spread.json"))
            self.assertEqual(code, 0, text)
            code, text = self.run_cli("sample", "--records", p("store.json"), "--size", "40",
                                      "--cuts", "40,60,80", "--out", p("sample.json"))
            self.assertEqual(code, 0, text)
            with open(p("sample.json")) as fh:
                picked = json.load(fh)["selected"]
            regraded = [dict(r, grade=r["grade"] - 10) for r in picked]
            with open(p("regraded.json"), "w") as fh:
                json.dump(regraded, fh)
            code, text = self.run_cli("compare", "--stored", p("sample.json"), "--regraded",
                                      p("regraded.json"), "--fail-on-breach",
                                      "--out", p("report.json"))
            self.assertEqual(code, 1, text)
            self.assertIn("VERDICT: DRIFT", text)
            code, text = self.run_cli("compare", "--stored", p("sample.json"), "--regraded",
                                      p("regraded.json"), "--out", p("sample.json"))
            self.assertEqual(code, 2, text)

    def test_unreadable_input_exits_2(self):
        code, text = self.run_cli("spread", "--records", "/nonexistent/records.json")
        self.assertEqual(code, 2)
        self.assertIn("ERROR", text)


if __name__ == "__main__":
    unittest.main()
