import contextlib
import io
import os
import tempfile
import unittest

import _libpath  # noqa: F401  (puts the lib on sys.path)
from promptcache import outcome as pc


class ClassifyTest(unittest.TestCase):
    def test_outcomes(self):
        self.assertEqual(pc.classify(expected=1000, hit=1000, canonical="a", observed="a"), pc.HIT)
        # Block-boundary tail inside the tolerance is still a hit.
        self.assertEqual(pc.classify(expected=1000, hit=990, canonical="a", observed="a"), pc.HIT)
        self.assertEqual(pc.classify(expected=1000, hit=400, canonical="a", observed="a"),
                         pc.MISS_PARTIAL)
        self.assertEqual(pc.classify(expected=1000, hit=0, canonical="a", observed="a"),
                         pc.MISS_EVICTED)

    def test_changed_prefix_outranks_token_counts_and_is_the_only_defect(self):
        out = pc.classify(expected=1000, hit=1000, canonical="a", observed="b")
        self.assertEqual(out, pc.MISS_PREFIX_CHANGED)
        self.assertTrue(pc.is_defect(out))
        self.assertFalse(any(pc.is_defect(o) for o in (pc.HIT, pc.MISS_EVICTED,
                                                       pc.MISS_PARTIAL, None)))

    def test_uncalibrated_and_unreported(self):
        self.assertEqual(pc.classify(expected=None, hit=0, canonical=None, observed="a"),
                         pc.MISS_EVICTED)
        self.assertEqual(pc.classify(expected=None, hit=5, canonical=None, observed="a"), pc.HIT)
        self.assertIsNone(pc.classify(expected=10, hit=None, canonical="a", observed="a"))
        self.assertEqual(pc.classify(expected=10, hit=None, canonical="a", observed="b"),
                         pc.MISS_PREFIX_CHANGED)

    def test_prefix_hash(self):
        self.assertEqual(pc.prefix_hash("abc"), pc.prefix_hash("abc"))
        self.assertNotEqual(pc.prefix_hash("abc"), pc.prefix_hash("abd"))

    def test_prefix_hash_is_byte_identical_to_llmkit(self):
        # Recorded from llmkit/promptcache.py before the move; a changed digest would
        # orphan every stored ledger's prefix_hash.
        for text, digest in (("abc", "ba7816bf8f01cfea"), ("", "e3b0c44298fc1c14"),
                             ("STABLE", "0436ac5f0b422251"),
                             ("h\u00e9llo\n\n<<<LLMKIT:END-OF-PREFIX>>>\n", "2f827496120dba31")):
            self.assertEqual(pc.prefix_hash(text), digest)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "ledger", "cache.jsonl")

    def _write(self, *entries):
        for e in entries:
            pc.append(e, path=self.path)
        return pc.summarize(pc.read(self.path))

    def test_first_call_of_each_run_is_cache_creation_not_waste(self):
        s = self._write(
            {"run": "a", "outcome": pc.MISS_EVICTED, "expected": None, "hit": 0},
            {"run": "a", "outcome": pc.HIT, "expected": 100, "hit": 100},
            {"run": "a", "outcome": pc.MISS_PARTIAL, "expected": 100, "hit": 40},
            {"run": "b", "outcome": pc.MISS_EVICTED, "expected": None, "hit": 0},
            {"run": "b", "outcome": pc.HIT, "expected": 100, "hit": 100})
        self.assertEqual((s["calls"], s["cacheable_calls"]), (5, 3))
        self.assertEqual(s["wasted_prefill_tokens"], 60)
        self.assertAlmostEqual(s["hit_rate"], 2 / 3)

    def test_a_warm_first_call_does_not_inflate_the_hit_rate(self):
        s = self._write({"run": "r", "outcome": pc.HIT, "expected": None, "hit": 100},
                        {"run": "r", "outcome": pc.HIT, "expected": 100, "hit": 100})
        self.assertEqual(s["hit_rate"], 1.0)

    def test_truncated_line_is_counted_not_fatal(self):
        pc.append({"outcome": pc.HIT}, path=self.path)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write('{"outcome": "HI')
        s = pc.summarize(pc.read(self.path))
        self.assertEqual((s["calls"], s["malformed"]), (1, 1))

    def test_guard_that_raises_blocks_the_write(self):
        def refuse(path):
            raise PermissionError("outside the allowlist: " + path)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            pc.append({"outcome": pc.HIT}, path=self.path, guard=refuse)
        self.assertFalse(os.path.exists(self.path))
        self.assertIn("cache ledger not written", err.getvalue())

    def test_guard_is_called_with_the_path_and_allows_the_write(self):
        seen = []
        pc.append({"outcome": pc.HIT}, path=self.path, guard=seen.append)
        self.assertEqual(seen, [self.path])
        self.assertEqual(len(pc.read(self.path)), 1)

    def test_no_guard_means_no_check(self):
        pc.append({"outcome": pc.HIT}, path=self.path)
        self.assertEqual(len(pc.read(self.path)), 1)

    def test_missing_ledger_is_empty(self):
        self.assertEqual(pc.read(self.path), [])

    def test_cost_is_totalled_exactly_and_gaps_are_counted(self):
        s = self._write({"run": "r", "outcome": pc.HIT, "cost_usd": "0.100000"},
                        {"run": "r", "outcome": pc.HIT, "cost_usd": "0.200000"},
                        {"run": "r", "outcome": pc.HIT, "cost_usd": None},
                        {"run": "r", "outcome": pc.HIT, "cost_usd": "garbage"},
                        {"run": "r", "outcome": pc.HIT})
        # 0.1 + 0.2 as floats would be 0.30000000000000004.
        self.assertEqual((s["cost_usd"], s["uncosted_calls"]), ("0.300000", 3))

    def test_no_cost_key_without_priced_entries(self):
        s = self._write({"run": "r", "outcome": pc.HIT})
        self.assertNotIn("cost_usd", s)
        self.assertNotIn("uncosted_calls", s)


if __name__ == "__main__":
    unittest.main()
