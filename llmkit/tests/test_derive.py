import fractions
import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest

from llmkit import derive, fetch, fsio


class VersionAndRecordTest(unittest.TestCase):
    def test_version_includes_sorted_thresholds(self):
        self.assertEqual(derive.version("p3", min_chars=200, b=1), "p3/b=1/min_chars=200")
        self.assertNotEqual(derive.version("p3", min_chars=200),
                            derive.version("p3", min_chars=300))

    def test_is_current_needs_all_three(self):
        rec = {"status": "ok", "version": "v", "derived_from": "s"}
        self.assertTrue(derive.is_current(rec, "v", "s"))
        self.assertFalse(derive.is_current({**rec, "status": "empty"}, "v", "s"))
        self.assertFalse(derive.is_current(rec, "v2", "s"))
        self.assertFalse(derive.is_current(rec, "v", "s2"))
        self.assertFalse(derive.is_current(None, "v", "s"))
        self.assertFalse(derive.is_current({**rec, "derived_from": None}, "v", None))

    def test_unreadable_input_keeps_last_good_output(self):
        good = derive.apply(None, derive.Outcome("ok", output={"path": "a"}), "v", "s1")
        for status in derive.KEEPS_LAST:
            after = derive.apply(good, derive.Outcome(status, "why"), "v2", "s2")
            self.assertEqual(after["output"], {"path": "a"})
            self.assertEqual((after["version"], after["derived_from"]), ("v", "s1"))
            self.assertEqual(after["status"], status)

    def test_content_verdict_clears_output(self):
        good = derive.apply(None, derive.Outcome("ok", output="a"), "v", "s1")
        after = derive.apply(good, derive.Outcome("empty", "0 chars"), "v", "s2")
        self.assertIsNone(after["output"])
        self.assertIsNone(after["derived_from"])


class RebuildTest(unittest.TestCase):
    def test_bug_propagates_and_earlier_records_stay(self):
        state = {}

        def derive_fn(key, sha):
            if key == "b":
                raise KeyError("a bug")
            return derive.Outcome("ok", output=key)

        with self.assertRaises(KeyError):
            derive.rebuild({"a": "1", "b": "2", "c": "3"}, state, derive_fn, "v")
        self.assertEqual(list(state), ["a"])

    def test_item_errors_become_outcomes(self):
        state = {}

        def derive_fn(key, sha):
            raise UnicodeDecodeError("utf-8", b"", 0, 1, "bad")

        run = derive.rebuild({"a": "1"}, state, derive_fn, "v",
                             item_errors=(UnicodeDecodeError,))
        self.assertEqual(state["a"]["status"], "error")
        self.assertEqual(run.counts["by_status"], {"error": 1})

    def test_non_outcome_is_a_bug(self):
        with self.assertRaises(TypeError):
            derive.rebuild({"a": "1"}, {}, lambda k, s: "ok", "v")

    def test_snapshot_is_taken_before_work(self):
        inputs = {"a": "1"}

        def derive_fn(key, sha):
            inputs["late"] = "9"
            return derive.Outcome("ok")

        run = derive.rebuild(inputs, {}, derive_fn, "v")
        self.assertEqual(run.snapshot, {"a": "1"})
        self.assertEqual(run.counts["inputs"], 1)


class GateTest(unittest.TestCase):
    def test_counts_not_floats(self):
        # 486/600 is exactly 0.81, but 0.81 * 600 is 486.00000000000006 in floats.
        self.assertEqual(derive.gate({"g": (486, 600)}, 0.81), ("pass", 0))
        self.assertEqual(derive.gate({"g": (485, 600)}, 0.81), ("fail", 1))
        self.assertEqual(derive.gate({"g": (49, 50)}, "0.98"), ("pass", 0))
        self.assertEqual(derive.gate({"g": (1, 3)}, fractions.Fraction(1, 3)), ("pass", 0))

    def test_per_group_and_precedence(self):
        self.assertEqual(derive.gate({"a": (100, 100), "b": (0, 1)}, 0.5), ("fail", 1))
        self.assertEqual(derive.gate({"a": (1, 1), "b": (0, 0)}, 0.5), ("not_evaluated", 2))
        self.assertEqual(derive.gate({"a": (5, 0 + 5), "b": (0, 0), "c": (0, 2)}, 0.5),
                         ("fail", 1))
        self.assertEqual(derive.gate({}, 0.5), ("not_evaluated", 2))

    def test_bad_input_refused(self):
        for counts, share in (({"a": (3, 2)}, 0.5), ({"a": (1.0, 2)}, 0.5),
                              ({"a": (1, 2)}, 1.5), ({"a": (1, 2)}, True)):
            with self.assertRaises((ValueError, TypeError)):
                derive.gate(counts, share)


class RunReportedTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = os.path.join(self.dir, "reports", "r.json")

    def _read(self):
        with open(self.path) as fh:
            return json.load(fh)

    def test_pass_report_written(self):
        report, code = derive.run_reported(lambda: {"verdict": "fail", "n": 1}, self.path)
        self.assertEqual(code, 1)
        self.assertEqual(self._read(), {"verdict": "fail", "n": 1})

    def test_crash_still_writes_aborted_report(self):
        def build():
            raise RuntimeError("database locked")

        report, code = derive.run_reported(build, self.path, stream=io.StringIO(),
                                           describe=lambda: {"counts": {"ok": 3},
                                                             "verdict": "pass"})
        self.assertEqual(code, 3)
        self.assertEqual(self._read(), {"counts": {"ok": 3}, "verdict": "aborted",
                                        "error": "RuntimeError: database locked"})

    def test_failing_describe_and_bad_verdict(self):
        def describe():
            raise OSError("gone")

        stream = io.StringIO()
        _, code = derive.run_reported(lambda: {"verdict": "great"}, self.path,
                                      describe=describe, stream=stream)
        self.assertEqual(code, 3)
        self.assertIn("describe_error", self._read())
        self.assertIn("ValueError", stream.getvalue())

    def test_unwritable_aborted_report_is_printed(self):
        fsio.set_write_roots()
        stream = io.StringIO()
        outside = "/nonexistent-root/r.json"
        _, code = derive.run_reported(lambda: 1 / 0, outside, stream=stream)
        self.assertEqual(code, 3)
        self.assertIn("report not written", stream.getvalue())
        with self.assertRaises(fsio.WriteOutsideAllowlist):
            derive.run_reported(lambda: {"verdict": "pass"}, outside, stream=stream)


class IncrementalRebuildEndToEnd(unittest.TestCase):
    """Two runs over a raw store: the second redoes only what changed, and an input
    that went bad keeps its last good output."""

    MIN_CHARS = 3

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.raw = os.path.join(self.root, "raw")
        self.out = os.path.join(self.root, "out")
        self.state_path = os.path.join(self.root, "state.json")
        self.catalog = {}          # key -> {"path", "sha256"}, as a fetcher records it
        self.calls = []

    def put(self, key, data):
        stored = fetch.put_raw(self.raw, data, key=key)
        self.catalog[key] = {"path": stored.path, "sha256": stored.sha256}

    def derive_fn(self, key, sha):
        self.calls.append(key)
        got = fetch.read_raw(self.catalog[key]["path"], sha)
        if got.status != "ok":
            return derive.Outcome(got.status, got.reason)
        text = got.data.decode("utf-8").upper()
        if len(text.strip()) < self.MIN_CHARS:
            return derive.Outcome("empty", f"{len(text.strip())} characters")
        path = fsio.atomic_write_text(os.path.join(self.out, key + ".txt"), text)
        return derive.Outcome("ok", output={
            "path": path, "sha256": hashlib.sha256(text.encode()).hexdigest()})

    def run_once(self, version):
        state = derive.load_state(self.state_path)
        try:
            run = derive.rebuild({k: v["sha256"] for k, v in self.catalog.items()},
                                 state, self.derive_fn, version)
        finally:
            derive.save_state(self.state_path, state)
        for output in run.discarded.values():
            os.unlink(output["path"])
        counts = {}
        for key in run.snapshot:
            ok, total = counts.get("all", (0, 0))
            counts["all"] = (ok + derive.is_current(state[key], version, run.snapshot[key]),
                             total + 1)
        return run, state, derive.gate(counts, "0.5")

    def read_out(self, key):
        with open(os.path.join(self.out, key + ".txt")) as fh:
            return fh.read()

    def test_two_runs(self):
        v1 = derive.version("upper-1", min_chars=self.MIN_CHARS)
        for key, body in (("a", b"alpha"), ("b", b"beta"), ("c", b"gamma"), ("d", b"delta")):
            self.put(key, body)

        run, state, verdict = self.run_once(v1)
        self.assertEqual(run.counts["processed"], 4)
        self.assertEqual(verdict, ("pass", 0))
        self.assertEqual(self.read_out("a"), "ALPHA")

        # Between runs: b is re-fetched with new bytes, c is re-fetched and its raw
        # file then damaged, d is re-fetched as a stub, and e is new.
        self.put("b", b"beta two")
        self.put("c", b"gamma two")
        with open(self.catalog["c"]["path"], "wb") as fh:
            fh.write(b"garbage")
        self.put("d", b"x")
        self.put("e", b"epsilon")
        self.calls.clear()

        run, state, verdict = self.run_once(v1)
        self.assertEqual(sorted(self.calls), ["b", "c", "d", "e"])   # a skipped
        self.assertEqual(run.counts["skipped_as_current"], 1)
        self.assertEqual(run.counts["by_status"], {"corrupt": 1, "empty": 1, "ok": 2})
        self.assertEqual(self.read_out("b"), "BETA TWO")
        # c could not be read: its last good output and the record of it survive.
        self.assertEqual(self.read_out("c"), "GAMMA")
        self.assertEqual(state["c"]["status"], "corrupt")
        self.assertEqual(state["c"]["version"], v1)
        self.assertTrue(state["c"]["output"]["path"].endswith("c.txt"))
        # d's content is now a stub: a verdict on content, so its old output goes.
        self.assertIsNone(state["d"]["output"])
        self.assertFalse(os.path.exists(os.path.join(self.out, "d.txt")))
        self.assertEqual(verdict, ("pass", 0))       # 3 of 5 current >= 0.5

        # Persisted state round-trips, and a third run retries only the failures.
        self.calls.clear()
        self.run_once(v1)
        self.assertEqual(sorted(self.calls), ["c", "d"])

        # A threshold change is a new version: everything is redone.
        self.calls.clear()
        self.run_once(derive.version("upper-1", min_chars=1))
        self.assertEqual(sorted(self.calls), ["a", "b", "c", "d", "e"])


if __name__ == "__main__":
    unittest.main()
