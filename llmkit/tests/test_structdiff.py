import datetime as dt
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from llmkit import fsio, structdiff
from llmkit.structdiff import Listing, brief, differences, met, new_run_folder, run_entry, same

NOW = dt.datetime(2026, 12, 2, 9, 30, 5, tzinfo=dt.timezone.utc)


class DifferencesTest(unittest.TestCase):
    def test_equal_forms(self):
        form = {"blocks": [{"words": ["a", "b"], "n": 1}], "x": None, "f": 1.5}
        self.assertEqual(differences(form, json.loads(json.dumps(form))), [])
        self.assertTrue(same(form, json.loads(json.dumps(form))))

    def test_types_are_strict(self):
        self.assertEqual(differences(1, True), [{"path": "", "a": 1, "b": True}])
        self.assertEqual(len(differences({"v": 1}, {"v": 1.0})), 1)
        self.assertEqual(len(differences([1, 2], (1, 2))), 1)
        self.assertFalse(same([1], [True]))
        self.assertFalse(same({"a": [0]}, {"a": [False]}))

    def test_nan_equals_nan(self):
        self.assertEqual(differences({"v": float("nan")}, {"v": float("nan")}), [])
        self.assertEqual(differences([float("nan")], [float("nan")]), [])
        self.assertTrue(differences([float("nan")], [1.0]))

    def test_keys_on_one_side(self):
        self.assertEqual(differences({"a": 1, "c": 2}, {"b": 1, "c": 2}),
                         [{"path": "a", "what": "only in a", "a": 1},
                          {"path": "b", "what": "only in b", "b": 1}])

    def test_absent_is_not_a_value(self):
        # A side holding the text "(absent)" must not look like a missing key.
        self.assertEqual(differences({"a": "(absent)"}, {}),
                         [{"path": "a", "what": "only in a", "a": "(absent)"}])

    def test_nested_paths(self):
        a = {"rows": [{"cells": [{"text": "x"}, {"text": "y"}]}]}
        b = {"rows": [{"cells": [{"text": "x"}, {"text": "z"}]}]}
        self.assertEqual(differences(a, b), [{"path": "rows[0].cells[1].text", "a": "y", "b": "z"}])
        self.assertEqual(differences(a, b, path="page")[0]["path"], "page.rows[0].cells[1].text")

    def test_non_string_keys(self):
        self.assertEqual(differences({1: "a", "1": "b"}, {1: "a", "1": "c"}),
                         [{"path": "1", "a": "b", "b": "c"}])
        self.assertEqual(differences({2: "a"}, {2: "b"})[0]["path"], "[2]")

    def test_plain_list_reported_once_with_window(self):
        words = [f"w{i}" for i in range(40)]
        shifted = words[:20] + ["extra"] + words[20:]
        found = differences({"words": words}, {"words": shifted}, window=3)
        self.assertEqual(found, [{"path": "words[20]", "a_length": 40, "b_length": 41,
                                  "a": ["w17", "w18", "w19", "w20", "w21", "w22", "w23"],
                                  "b": ["w17", "w18", "w19", "extra", "w20", "w21", "w22"]}])

    def test_plain_list_prefix(self):
        found = differences(["a", "b"], ["a", "b", "c"])
        self.assertEqual(found[0]["path"], "[2]")
        self.assertEqual((found[0]["a_length"], found[0]["b_length"]), (2, 3))

    def test_list_of_containers_length_then_items(self):
        found = differences([{"v": 1}, {"v": 2}], [{"v": 1}, {"v": 3}, {"v": 4}])
        self.assertEqual(found, [{"path": "", "what": "length", "a": 2, "b": 3},
                                 {"path": "[1].v", "a": 2, "b": 3}])

    def test_limit(self):
        a = {f"k{i:02}": i for i in range(50)}
        b = {f"k{i:02}": -i - 1 for i in range(50)}
        self.assertEqual(len(differences(a, b)), structdiff.DEFAULT_LIMIT)
        self.assertEqual([d["path"] for d in differences(a, b, limit=2)], ["k00", "k01"])
        self.assertEqual(len(differences([{"x": a}], [{"x": b}], limit=5)), 5)
        for bad in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                differences(a, b, limit=bad)

    def test_long_values_are_briefed(self):
        found = differences({"t": "x" * 1000}, {"t": "y"})
        self.assertTrue(found[0]["a"].endswith("... (1000 characters)"))
        self.assertEqual(found[0]["b"], "y")


class BriefTest(unittest.TestCase):
    def test_short_values_unchanged(self):
        for value in ("abc", [1, 2], {"a": 1}, 5, None, True):
            self.assertEqual(brief(value), value)

    def test_long_values(self):
        self.assertEqual(brief("abcdef", limit=3), "abc... (6 characters)")
        self.assertEqual(brief(list(range(100)), limit=20), "(list of 100 items, 390 characters)")
        self.assertTrue(brief({"k": "v" * 50}, limit=10).startswith("(dict of 1 items"))

    def test_non_json_values_do_not_raise(self):
        self.assertTrue(brief([{1, 2}] * 100, limit=10).startswith("(list of 100 items"))


class ListingTest(unittest.TestCase):
    def listing(self, *pairs):
        listing = Listing()
        for key, raw in pairs:
            listing.add(key, raw)
        return listing

    def test_same_inputs_same_digest(self):
        a = self.listing(("a", b"1"), ("b", b"2"))
        self.assertEqual(a.hexdigest(), self.listing(("a", b"1"), ("b", b"2")).hexdigest())
        self.assertEqual(a.count, 2)

    def test_order_bytes_and_names_matter(self):
        base = self.listing(("a", b"1"), ("b", b"2")).hexdigest()
        self.assertNotEqual(base, self.listing(("b", b"2"), ("a", b"1")).hexdigest())
        self.assertNotEqual(base, self.listing(("a", b"1"), ("b", b"3")).hexdigest())
        self.assertNotEqual(base, self.listing(("a", b"1"), ("c", b"2")).hexdigest())
        self.assertNotEqual(self.listing(("a", b""), ("bc", b"")).hexdigest(),
                            self.listing(("ab", b""), ("c", b"")).hexdigest())

    def test_empty_listing_is_stable(self):
        self.assertEqual(Listing().hexdigest(), Listing().hexdigest())


class MetTest(unittest.TestCase):
    def test_rule(self):
        self.assertTrue(met(3, 3, 0))
        self.assertFalse(met(0, 0, 0))          # an empty run shows nothing
        self.assertFalse(met(3, 3, 1))          # something was left unchecked
        self.assertFalse(met(3, 2, 0))

    def test_evidence(self):
        self.assertTrue(met(2, 2, 0, evidence={"words": 10, "values": 1}))
        self.assertFalse(met(2, 2, 0, evidence={"words": 10, "values": 0}))

    def test_bad_counts(self):
        for args in ((-1, 0, 0), (1, 2, 0), (True, 1, 0), (1, 1, 0.0)):
            with self.assertRaises(ValueError):
                met(*args)
        with self.assertRaises(ValueError):
            met(1, 1, 0, evidence={"words": -1})


class RunFolderTest(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = os.path.join(self.dir, "runs")

    def test_never_reuses_a_folder(self):
        first = new_run_folder(self.root, NOW)
        second = new_run_folder(self.root, NOW)
        third = new_run_folder(self.root, NOW)
        self.assertEqual([os.path.basename(f) for f in (first, second, third)],
                         ["20261202T093005Z", "20261202T093005Z-2", "20261202T093005Z-3"])
        self.assertTrue(all(os.path.isdir(f) for f in (first, second, third)))

    def test_stamp_is_utc(self):
        local = NOW.astimezone(dt.timezone(dt.timedelta(hours=-5)))
        self.assertEqual(os.path.basename(new_run_folder(self.root, local)), "20261202T093005Z")

    def test_default_now(self):
        self.assertTrue(os.path.isdir(new_run_folder(self.root)))

    def test_naive_time_refused(self):
        with self.assertRaises(ValueError):
            new_run_folder(self.root, dt.datetime(2026, 12, 2))

    def test_outside_write_roots_refused(self):
        with mock.patch.dict(os.environ, {fsio.ROOTS_ENV: ""}):
            with self.assertRaises(fsio.WriteOutsideAllowlist):
                new_run_folder("/nonexistent-structdiff-root/runs", NOW)


class RunEntryTest(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.log = os.path.join(self.dir, "audit", "runs.jsonl")

    def lines(self):
        with open(self.log, encoding="utf-8") as fh:
            return fh.read().splitlines()

    def test_completed_run(self):
        with run_entry(self.log, run="r1") as entry:
            entry.update(status="completed", checked=3)
        self.assertEqual([json.loads(line) for line in self.lines()],
                         [{"status": "completed", "run": "r1", "checked": 3}])

    def test_crash_is_recorded_and_reraised(self):
        with self.assertRaises(KeyError):
            with run_entry(self.log, run="r2") as entry:
                entry["checked"] = 1
                raise KeyError("boom")
        logged = json.loads(self.lines()[-1])
        self.assertEqual(logged["status"], "crashed")
        self.assertEqual(logged["checked"], 1)
        self.assertEqual(logged["error"], "KeyError: 'boom'")

    def test_interrupt_is_recorded(self):
        with self.assertRaises(KeyboardInterrupt):
            with run_entry(self.log):
                raise KeyboardInterrupt
        self.assertEqual(json.loads(self.lines()[-1])["status"], "crashed")

    def test_exit_without_setting_status_reads_as_crashed(self):
        with run_entry(self.log):
            pass
        self.assertEqual(json.loads(self.lines()[-1]), {"status": "crashed"})

    def test_torn_last_line_gets_a_fresh_line(self):
        os.makedirs(os.path.dirname(self.log))
        with open(self.log, "w", encoding="utf-8") as fh:
            fh.write('{"status": "completed"}\n{"status": "compl')
        with run_entry(self.log, run="r3") as entry:
            entry["status"] = "completed"
        lines = self.lines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(json.loads(lines[2]), {"status": "completed", "run": "r3"})

    def test_non_json_values_written_as_text(self):
        with run_entry(self.log, started=NOW) as entry:
            entry["inputs"] = {"path"}
            entry["status"] = "completed"
        logged = json.loads(self.lines()[-1])
        self.assertEqual(logged["started"], str(NOW))
        self.assertEqual(logged["inputs"], "{'path'}")

    def test_refused_destination_fails_before_the_work(self):
        ran = []
        with mock.patch.dict(os.environ, {fsio.ROOTS_ENV: ""}):
            with self.assertRaises(fsio.WriteOutsideAllowlist):
                with run_entry("/nonexistent-structdiff-root/runs.jsonl"):
                    ran.append(True)
        self.assertEqual(ran, [])


if __name__ == "__main__":
    unittest.main()
