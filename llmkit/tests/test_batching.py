import json
import os
import tempfile
import unittest

from llmkit import batching as b

T0 = 1_700_000_000.0
WEEK = 7 * 24 * 3600.0


def _worklist(n=7, **extra):
    doc = {"run_id": "run-1", "instructions": "Judge each item.",
           "schema": {"verdict": "string"},
           "requests": [{"id": f"i{k}", "text": f"item {k}"} for k in range(n)]}
    doc.update(extra)
    return doc


def _load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _touch(path, mtime=None, body="{}"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


class SplitTest(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.join(tempfile.mkdtemp(), "batches")

    def test_shared_mode(self):
        doc = _worklist(7)
        paths = b.split(doc, batch_size=3, out_dir=self.dir)
        self.assertEqual([os.path.basename(p) for p in paths],
                         ["batch_000.json", "batch_001.json", "batch_002.json"])
        self.assertEqual(_load(b.context_path(self.dir)),
                         {"run_id": "run-1", "instructions": "Judge each item.",
                          "schema": {"verdict": "string"}})
        batches = [_load(p) for p in paths]
        self.assertEqual(list(batches[0]), ["run_id", "batch_index", "count", "requests"])
        self.assertEqual([x["count"] for x in batches], [3, 3, 1])
        self.assertEqual([r for x in batches for r in x["requests"]], doc["requests"])

    def test_self_mode_inlines_context(self):
        paths = b.split(_worklist(4), batch_size=2, out_dir=self.dir, mode="self",
                        context_keys=["instructions"])
        self.assertFalse(os.path.exists(b.context_path(self.dir)))
        self.assertEqual(list(_load(paths[1])),
                         ["run_id", "batch_index", "count", "instructions", "requests"])

    def test_empty_worklist_writes_nothing(self):
        self.assertEqual(b.split(_worklist(0), batch_size=5, out_dir=self.dir), [])
        self.assertFalse(os.path.exists(self.dir))

    def test_bad_input_raises_and_writes_nothing(self):
        bad = [({"run_id": ""}, b.MissingRunIdError), ({"run_id": 5}, b.MissingRunIdError),
               ({"requests": {}}, ValueError)]
        for override, exc in bad:
            with self.assertRaises(exc):
                b.split(_worklist(**override), batch_size=2, out_dir=self.dir)
        for size in (0, 2.5, True):
            with self.assertRaises(ValueError):
                b.split(_worklist(), batch_size=size, out_dir=self.dir)
        with self.assertRaises(ValueError):
            b.split(_worklist(), batch_size=2, out_dir=self.dir, mode="inline")
        self.assertFalse(os.path.exists(self.dir))
        # Opting out of the run id is explicit.
        doc = _worklist(2)
        del doc["run_id"]
        self.assertEqual(len(b.split(doc, batch_size=2, out_dir=self.dir, id_key=None)), 1)

    def test_leftover_batches_fail_loud_then_prune(self):
        b.split(_worklist(12), batch_size=2, out_dir=self.dir)
        with self.assertRaisesRegex(FileExistsError, "batch_002.json"):
            b.split(_worklist(4), batch_size=2, out_dir=self.dir)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "batch_005.json")))
        b.split(_worklist(4), batch_size=2, out_dir=self.dir, mode="self", prune_stale=True)
        self.assertEqual(sorted(os.listdir(self.dir)), ["batch_000.json", "batch_001.json"])


class PlanTest(unittest.TestCase):
    def test_launch_wait_done(self):
        dec, got, upd = b.plan(universe=set(range(50)), done=set(), launched={}, now=T0)
        self.assertEqual((dec, got), (b.LAUNCH, list(range(20))))
        self.assertTrue(all(upd[i] == T0 for i in got))
        full = {i: T0 for i in range(30)}
        self.assertEqual(b.plan(universe=set(range(100)), done=set(), launched=full,
                                now=T0 + 1)[:2], (b.WAIT, []))
        self.assertEqual(b.plan(universe={1, 2}, done={1, 2, 9}, launched={}, now=T0)[0],
                         b.DONE)
        self.assertEqual(full, {i: T0 for i in range(30)})      # not mutated

    def test_requeue_after_grace(self):
        launched = {7: T0}
        self.assertEqual(b.plan(universe={7}, done=set(), launched=launched,
                                now=T0 + b.GRACE - 1)[0], b.WAIT)
        dec, got, upd = b.plan(universe={7}, done=set(), launched=launched, now=T0 + b.GRACE)
        self.assertEqual((dec, got, upd[7]), (b.LAUNCH, [7], T0 + b.GRACE))

    def test_stale_launches_outside_the_universe_hold_no_capacity(self):
        launched = {900 + i: T0 for i in range(30)}
        self.assertEqual(b.plan(universe={1, 2}, done=set(), launched=launched, now=T0)[1],
                         [1, 2])

    def test_refuses_empty_universe_and_bad_knobs(self):
        with self.assertRaisesRegex(ValueError, "empty universe"):
            b.plan(universe=set(), done=set(), launched={}, now=T0)
        for kw in ({"chunk": 0}, {"max_active": 0}, {"grace": -1}):
            with self.assertRaises(ValueError):
                b.plan(universe={1}, done=set(), launched={}, now=T0, **kw)


class DiskTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_split_then_plan_over_disk_with_namespaced_passes(self):
        batches, landed = os.path.join(self.dir, "b"), os.path.join(self.dir, "r")
        b.split(_worklist(10), batch_size=2, out_dir=batches)
        _touch(os.path.join(landed, "batch_000.json"))
        _touch(os.path.join(landed, "r2_batch_003.json"))
        _touch(os.path.join(landed, "batch_pids.json"))
        universe = b.universe_from_disk(batches)
        self.assertEqual(universe, {0, 1, 2, 3, 4})
        self.assertEqual(b.done_from_disk(landed), {0})
        self.assertEqual(b.done_from_disk(landed, prefix="r2_"), {3})
        self.assertEqual(b.done_from_disk(os.path.join(self.dir, "none")), set())

        state = os.path.join(self.dir, "launched.json")
        _, got, upd = b.plan(universe=universe, done=b.done_from_disk(landed),
                             launched=b.load_launched(state), now=T0, chunk=2)
        b.save_launched(state, upd)
        b.save_launched(state, {9: T0}, namespace="r2")
        self.assertEqual(b.load_launched(state), {1: T0, 2: T0})
        self.assertEqual(b.load_launched(state, namespace="r2"), {9: T0})
        self.assertEqual(b.plan(universe=universe, done=b.done_from_disk(landed),
                                launched=b.load_launched(state), now=T0 + 60, chunk=2)[1],
                         [3, 4])

    def test_universe_must_exist_and_be_non_empty(self):
        with self.assertRaises(FileNotFoundError):
            b.universe_from_disk(os.path.join(self.dir, "missing"))
        with self.assertRaises(ValueError):
            b.universe_from_disk(self.dir)

    def test_malformed_state_raises(self):
        path = os.path.join(self.dir, "s.json")
        _touch(path, body="[1, 2]")
        with self.assertRaises(ValueError):
            b.load_launched(path)


class WindowStatsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def _landed(self, indices, at, prefix=""):
        for i in indices:
            _touch(os.path.join(self.dir, f"{prefix}batch_{i:03d}.json"), mtime=at)

    def test_rate_from_completed_windows(self):
        self._landed(range(0, 40), T0 + 3600)
        self._landed(range(40, 80), T0 + WEEK + 3600)
        self._landed(range(80, 90), T0 + 2 * WEEK + 3600)
        self._landed(range(90, 95), T0 - 100)               # before the anchor
        s = b.window_stats(self.dir, T0, now=T0 + 2.5 * WEEK, window_seconds=WEEK,
                           remaining=81)
        self.assertEqual([w["landed"] for w in s["per_window"]], [40, 40, 10])
        self.assertEqual((s["landed_total"], s["landed_before_anchor"]), (95, 5))
        self.assertEqual((s["rate_per_window"], s["rate_basis"]), (40.0, "completed_windows"))
        # 20 more fit in this window's remaining half, then 61 need two more windows.
        self.assertEqual(s["windows_to_completion"], 2.5)
        self.assertAlmostEqual(s["projected_completion_epoch"], T0 + 5 * WEEK)

    def test_extrapolated_and_no_estimate(self):
        self._landed(range(10), T0 + 60)
        s = b.window_stats(self.dir, T0, now=T0 + WEEK / 4, window_seconds=WEEK, remaining=30)
        self.assertEqual((s["rate_per_window"], s["windows_to_completion"]), (40.0, 0.75))
        empty = b.window_stats(os.path.join(self.dir, "none"), T0, now=T0 + 1,
                               window_seconds=WEEK, remaining=3)
        self.assertIsNone(empty["windows_to_completion"])
        with self.assertRaises(ValueError):
            b.window_stats(self.dir, T0, now=T0 - 1, window_seconds=WEEK)

    def test_pattern_and_count_key(self):
        _touch(os.path.join(self.dir, "m", "run-a.json"), mtime=T0 + 10,
               body=json.dumps({"stages": {"judge": {"batches": 17}}}))
        s = b.window_stats(os.path.join(self.dir, "m"), T0, now=T0 + 20, window_seconds=WEEK,
                           pattern="*.json", count_key="stages.judge.batches")
        self.assertEqual(s["landed_total"], 17)


if __name__ == "__main__":
    unittest.main()
