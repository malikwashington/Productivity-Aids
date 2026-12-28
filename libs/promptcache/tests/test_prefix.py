import contextlib
import io
import os
import tempfile
import threading
import unittest

import _libpath  # noqa: F401  (puts the lib on sys.path)
from promptcache import outcome as pc
from promptcache import prefix as px


def usage(input_tokens, cache_read):
    return {"input_tokens": input_tokens, "cache_read": cache_read}


class PromptTest(unittest.TestCase):
    def test_marker_and_join_are_byte_identical_to_llmkit(self):
        # Recorded from llmkit's OpenAI-compatible runner before the move.
        self.assertEqual(px.PREFIX_MARKER, "\n<<<LLMKIT:END-OF-PREFIX>>>\n")
        joined = px.join_prompt("STABLE", "batch 1")
        self.assertEqual(joined, "STABLE\n<<<LLMKIT:END-OF-PREFIX>>>\nbatch 1")
        self.assertEqual(pc.prefix_hash(px.split_prompt(joined)[0]), "0436ac5f0b422251")
        self.assertEqual(pc.prefix_hash(joined), "16c3216c770af17a")

    def test_split_round_trips_and_no_marker_is_all_suffix(self):
        self.assertEqual(px.split_prompt(px.join_prompt("P", "S")), ("P", "S"))
        self.assertEqual(px.split_prompt("plain"), ("", "plain"))

    def test_prefix_changed_is_a_runtime_error(self):
        self.assertTrue(issubclass(px.PrefixChanged, RuntimeError))


class TrackerTest(unittest.TestCase):
    def setUp(self):
        self.ledger = os.path.join(tempfile.mkdtemp(), "cache.jsonl")

    def tracker(self, **kw):
        return px.PrefixTracker(ledger_path=self.ledger, run_label="run", **kw)

    def test_first_call_sets_canonical_prefix(self):
        t = self.tracker()
        out = t.observe(px.join_prompt("STABLE", "a"), usage(1300, 0))
        self.assertEqual(out, pc.MISS_EVICTED)
        self.assertEqual(t.canonical_prefix_hash, pc.prefix_hash("STABLE"))
        self.assertEqual(t.records[0]["canonical"], t.records[0]["prefix_hash"])

    def test_changed_prefix_is_miss_prefix_changed(self):
        t = self.tracker()
        t.observe(px.join_prompt("STABLE", "a"), usage(1300, 0))
        out = t.observe(px.join_prompt("STABLE but batch 2", "b"), usage(1300, 1000))
        self.assertEqual(out, pc.MISS_PREFIX_CHANGED)
        self.assertEqual(t.canonical_prefix_hash, pc.prefix_hash("STABLE"))

    def test_stop_on_prefix_change_raises(self):
        t = self.tracker(stop_on_prefix_change=True)
        t.observe(px.join_prompt("STABLE", "a"), usage(1300, 0))
        with self.assertRaises(px.PrefixChanged):
            t.observe(px.join_prompt("STABLE but batch 2", "b"), usage(1300, 0))
        # The defect is recorded before the run stops.
        self.assertEqual(pc.read(self.ledger)[-1]["outcome"], pc.MISS_PREFIX_CHANGED)

    def test_changed_prefix_does_not_raise_when_not_asked_to(self):
        t = self.tracker()
        t.observe(px.join_prompt("A", "a"), usage(10, 0))
        self.assertEqual(t.observe(px.join_prompt("B", "a"), usage(10, 0)), pc.MISS_PREFIX_CHANGED)

    def test_reads_llm_client_usage(self):
        t = self.tracker()
        t.observe(px.join_prompt("STABLE", "a"), usage(1300, 0))
        out = t.observe(px.join_prompt("STABLE", "b"), {"input_tokens": 100, "cache_read": 900})
        self.assertEqual(out, pc.HIT)
        self.assertEqual((t.records[1]["hit"], t.records[1]["miss"]), (900, 100))
        self.assertEqual(t.records[1]["prompt_tokens"], 1000)

    def test_steady_hits_are_hits_once_calibrated(self):
        # The first call's miss count includes the suffix, so calibrating from it would
        # make every later full prefix hit read as partial.
        t = self.tracker()
        seen = set()
        for i in range(4):
            prompt = px.join_prompt("STABLE", "batch %d" % i)
            hit = 1000 if "STABLE" in seen else 0
            seen.add("STABLE")
            t.observe(prompt, usage(1300 - hit, hit))
        self.assertEqual([r["outcome"] for r in t.records],
                         [pc.MISS_EVICTED, pc.HIT, pc.HIT, pc.HIT])
        self.assertEqual(t.expected_prefix_tokens, 1000)
        s = pc.summarize(pc.read(self.ledger))
        self.assertEqual((s["hit_rate"], s["wasted_prefill_tokens"]), (1.0, 0))

    def test_a_resent_prompt_does_not_calibrate(self):
        t = self.tracker()
        prompt = px.join_prompt("STABLE", "a")
        t.observe(prompt, usage(1300, 0))
        t.observe(prompt, usage(0, 1300))      # served whole, suffix included
        self.assertIsNone(t.expected_prefix_tokens)
        t.observe(px.join_prompt("STABLE", "b"), usage(300, 1000))
        self.assertEqual(t.expected_prefix_tokens, 1000)

    def test_prompt_without_marker_is_not_attributed(self):
        t = self.tracker()
        self.assertIsNone(t.observe("plain", usage(10, 0)))
        self.assertIsNone(t.records[0]["outcome"])
        self.assertIsNone(t.canonical_prefix_hash)

    def test_unreported_cache_is_none_not_eviction(self):
        t = self.tracker()
        t.observe(px.join_prompt("STABLE", "a"), usage(1300, 0))
        self.assertIsNone(t.observe(px.join_prompt("STABLE", "b"), {"input_tokens": 1300}))

    def test_one_record_per_call_with_extra_fields(self):
        t = self.tracker()
        t.observe(px.join_prompt("S", "a"), usage(10, 0), extra={"label": "x", "model": "m"})
        rows = pc.read(self.ledger)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["run"], rows[0]["call"], rows[0]["label"], rows[0]["model"]),
                         ("run", 1, "x", "m"))

    def test_extra_cannot_overwrite_the_trackers_fields(self):
        t = self.tracker()
        for key in ("run", "call", "prefix_hash", "canonical", "expected", "hit", "miss", "outcome"):
            with self.assertRaisesRegex(ValueError, key):
                t.observe(px.join_prompt("S", "a"), usage(10, 0), extra={key: "x"})
        # Rejected before anything is counted or written.
        self.assertEqual((t.calls, t.records), (0, []))
        self.assertFalse(os.path.exists(self.ledger))

    def test_extra_may_override_prompt_tokens(self):
        t = self.tracker()
        t.observe(px.join_prompt("S", "a"), usage(10, 5), extra={"prompt_tokens": 99, "label": "x"})
        self.assertEqual(t.records[0]["prompt_tokens"], 99)

    def test_negative_counts_are_not_reported(self):
        t = self.tracker()
        t.observe(px.join_prompt("S", "a"), usage(10, 0))
        self.assertIsNone(t.observe(px.join_prompt("S", "b"), usage(10, -5)))
        self.assertIsNone(t.records[1]["hit"])
        t.observe(px.join_prompt("S", "c"), usage(-1, 5))
        self.assertIsNone(t.records[2]["miss"])
        self.assertIsNone(t.records[2]["prompt_tokens"])

    def test_no_ledger_path_writes_nothing(self):
        t = px.PrefixTracker()
        t.observe(px.join_prompt("S", "a"), usage(10, 0))
        self.assertEqual(len(t.records), 1)
        self.assertFalse(os.path.exists(self.ledger))

    def test_guard_that_raises_blocks_the_write(self):
        def refuse(path):
            raise PermissionError("outside the allowlist")
        t = self.tracker(guard=refuse)
        with contextlib.redirect_stderr(io.StringIO()):
            t.observe(px.join_prompt("S", "a"), usage(10, 0))
        self.assertFalse(os.path.exists(self.ledger))
        self.assertEqual(len(t.records), 1)

    def test_guard_is_called_with_the_ledger_path(self):
        seen = []
        t = self.tracker(guard=seen.append)
        t.observe(px.join_prompt("S", "a"), usage(10, 0))
        self.assertEqual(seen, [self.ledger])
        self.assertEqual(len(pc.read(self.ledger)), 1)

    def test_no_guard_means_no_check(self):
        t = self.tracker()
        t.observe(px.join_prompt("S", "a"), usage(10, 0))
        self.assertEqual(len(pc.read(self.ledger)), 1)

    def test_concurrent_calls_are_all_counted(self):
        t = px.PrefixTracker()
        threads = [threading.Thread(target=t.observe,
                                    args=(px.join_prompt("S", str(i)), usage(10, 0)))
                   for i in range(40)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(t.calls, 40)
        self.assertEqual(sorted(r["call"] for r in t.records), list(range(1, 41)))


if __name__ == "__main__":
    unittest.main()
