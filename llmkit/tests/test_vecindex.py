import fcntl
import os
import shutil
import tempfile
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:
    np = None

from llmkit import fsio

if np is not None:
    from llmkit import vecindex as vi
    from llmkit.embed import FakeEmbedder

WORDS = ("revenue margin buyback dividend lease debt cash risk supply chain tariff "
         "customer churn hiring pricing inventory").split()


def items(count=10, groups=("A", "B", "C")):
    return [(f"item-{i:03d}", groups[i % len(groups)],
             " ".join(WORDS[(i * 3 + j) % len(WORDS)] for j in range(6)))
            for i in range(count)]


class CountingEmbedder:
    """FakeEmbedder that counts the texts it embeds and can die after N calls."""

    def __init__(self, dims=16, die_after=None):
        self._inner = FakeEmbedder(dims)
        self.name, self.dims = self._inner.name, dims
        self.embedded, self.calls, self.die_after = 0, 0, die_after

    def embed(self, texts, kind):
        if self.die_after is not None and self.calls >= self.die_after:
            raise KeyboardInterrupt("simulated crash")
        self.calls += 1
        self.embedded += len(texts)
        return self._inner.embed(texts, kind)


@unittest.skipUnless(np, "numpy not installed")
class VecIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def path(self, name="index.bin"):
        return os.path.join(self.tmp, name)

    def read(self, path):
        with open(path, "rb") as fh:
            return fh.read()

    def clean_build(self, data, name="clean.bin", batch=4):
        path = self.path(name)
        vi.build(data, path, FakeEmbedder(16), "fp-1", batch=batch)
        return path

    def test_build_open_search(self):
        data = items(10)
        seen = []
        stats = vi.build(data, self.path(), FakeEmbedder(16), "fp-1", batch=4,
                         progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(stats["items"], 10)
        self.assertEqual(stats["groups"], 3)
        self.assertEqual(stats["embedded"], 10)
        self.assertEqual(seen, [(4, 10), (8, 10), (10, 10)])
        with vi.open_index(self.path(), "fp-1", FakeEmbedder(16)) as index:
            self.assertEqual(index.count, 10)
            self.assertEqual(index.sha256, stats["index_sha256"])
            query = FakeEmbedder(16).embed([data[7][2]], "query")[0]
            top = vi.nearest(index, query, n=3)
            self.assertEqual(top[0][0], "item-007")
            self.assertAlmostEqual(top[0][1], 1.0, places=2)
            scoped = vi.nearest(index, query, groups=["A"], n=100)
            self.assertTrue(scoped)
            self.assertTrue(all(int(i[-3:]) % 3 == 0 for i, _ in scoped))
            self.assertEqual(vi.nearest(index, query, groups=[]), [])
            self.assertEqual(vi.nearest(index, query, n=0), [])

    def test_ties_ordered_by_id(self):
        data = [("b", None, "same words"), ("a", None, "same words"),
                ("c", None, "same words")]
        vi.build(data, self.path(), FakeEmbedder(8), "fp")
        with vi.open_index(self.path()) as index:
            query = FakeEmbedder(8).embed(["same words"], "query")[0]
            self.assertEqual([i for i, _ in vi.nearest(index, query)], ["a", "b", "c"])

    def test_batch_size_does_not_change_scores(self):
        data = items(10)
        query = FakeEmbedder(16).embed(["revenue margin cash"], "query")[0]
        results = []
        for batch in (1, 3, 256):
            path = self.clean_build(data, f"b{batch}.bin", batch=batch)
            with vi.open_index(path) as index:
                results.append(vi.nearest(index, query))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])

    def test_crash_resume_after_torn_tail(self):
        data = items(10)
        clean = self.clean_build(data)
        whole = self.read(clean)
        # Cut points: mid end marker, mid payload of the last batch, mid identity line
        # of the second batch, and just after the header.
        header_len = whole.index(b"\n") + 1
        second = whole.index(b"[[", whole.index(b"\n", header_len) + 1)
        for cut in (len(whole) - 3, len(whole) - 20, second + 5, header_len, 7):
            torn = self.path(f"torn-{cut}.bin")
            with open(torn, "wb") as fh:
                fh.write(whole[:cut])
            counter = CountingEmbedder(16)
            stats = vi.build(data, torn, counter, "fp-1", batch=4)
            self.assertEqual(self.read(torn), whole, cut)
            self.assertEqual(counter.embedded, 10 - stats["resumed_from"])
            self.assertEqual(stats["items"], 10)

    def test_crash_mid_build_then_resume(self):
        data = items(10)
        whole = self.read(self.clean_build(data))
        path = self.path()
        with self.assertRaises(KeyboardInterrupt):
            vi.build(data, path, CountingEmbedder(16, die_after=2), "fp-1", batch=4)
        with self.assertRaises(vi.IndexMismatch) as cm:
            vi.open_index(path)
        self.assertEqual(cm.exception.reason, "incomplete")
        counter = CountingEmbedder(16)
        stats = vi.build(iter(data), path, counter, "fp-1", batch=4)
        self.assertEqual(stats["resumed_from"], 8)
        self.assertEqual(counter.embedded, 2)
        self.assertEqual(self.read(path), whole)

    def test_finished_index_is_verified_not_rebuilt(self):
        data = items(6)
        path = self.clean_build(data)
        before = self.read(path)
        counter = CountingEmbedder(16)
        vi.build(data, path, counter, "fp-1", batch=4)
        self.assertEqual(counter.embedded, 0)
        self.assertEqual(self.read(path), before)
        with self.assertRaises(vi.IndexMismatch) as cm:
            vi.build(items(7), path, counter, "fp-1", batch=4)
        self.assertEqual(cm.exception.reason, "items_changed")

    def test_resume_with_reordered_items_refused(self):
        data = items(10)
        path = self.path()
        with self.assertRaises(KeyboardInterrupt):
            vi.build(data, path, CountingEmbedder(16, die_after=1), "fp-1", batch=4)
        before = self.read(path)
        with self.assertRaises(vi.IndexMismatch) as cm:
            vi.build(list(reversed(data)), path, FakeEmbedder(16), "fp-1", batch=4)
        self.assertEqual(cm.exception.reason, "items_changed")
        self.assertEqual(self.read(path), before)

    def test_mismatch_refusal(self):
        path = self.clean_build(items(5))
        cases = [({"source_fingerprint": "fp-2"}, "source_changed"),
                 ({"embedder": FakeEmbedder(32)}, "embedder_changed"),
                 ({"embedder": "openai"}, "embedder_changed")]
        for kwargs, reason in cases:
            with self.assertRaises(vi.IndexMismatch) as cm:
                vi.open_index(path, **kwargs)
            self.assertEqual(cm.exception.reason, reason)

        class SameNameOtherDims:
            name, dims = "fake-16", 8
        with self.assertRaises(vi.IndexMismatch) as cm:
            vi.open_index(path, embedder=SameNameOtherDims())
        self.assertEqual(cm.exception.reason, "dims_changed")

        other = self.path("other.txt")
        with open(other, "w") as fh:
            fh.write("just some notes\n")
        with self.assertRaises(vi.IndexMismatch) as cm:
            vi.open_index(other)
        self.assertEqual(cm.exception.reason, "not_an_index")

    def test_new_fingerprint_rebuilds(self):
        data = items(5)
        path = self.clean_build(data)
        counter = CountingEmbedder(16)
        vi.build(data, path, counter, "fp-2", batch=4)
        self.assertEqual(counter.embedded, 5)
        with vi.open_index(path, "fp-2") as index:
            self.assertEqual(index.source_fingerprint, "fp-2")

    def test_build_refuses_to_overwrite_non_index(self):
        # Regression: a mis-aimed out path used to be truncated and overwritten.
        path = self.path("notes.txt")
        with open(path, "w") as fh:
            fh.write("precious notes\n")
        with self.assertRaises(vi.IndexMismatch) as cm:
            vi.build(items(3), path, FakeEmbedder(16), "fp")
        self.assertEqual(cm.exception.reason, "not_an_index")
        self.assertEqual(self.read(path), b"precious notes\n")

    def test_concurrent_build_refused(self):
        path = self.path()
        with open(path, "a+b") as holder:
            fcntl.flock(holder.fileno(), fcntl.LOCK_EX)
            with self.assertRaises(fsio.SingleWriterBusy):
                vi.build(items(3), path, FakeEmbedder(16), "fp")

    def test_write_allowlist(self):
        with mock.patch.object(fsio, "_scratch_roots", return_value=()):
            with self.assertRaises(fsio.WriteOutsideAllowlist):
                vi.build(items(3), self.path(), FakeEmbedder(16), "fp")
        self.assertFalse(os.path.exists(self.path()))

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            vi.build([(1, "g", "text")], self.path(), FakeEmbedder(16), "fp")
        with self.assertRaises(ValueError):
            vi.build(items(2), self.path("x.bin"), FakeEmbedder(16), "fp", batch=0)
        path = self.clean_build(items(3))
        with vi.open_index(path) as index:
            with self.assertRaises(ValueError):
                vi.nearest(index, np.zeros(8))
            with self.assertRaises(ValueError):
                vi.nearest(index, np.full(16, np.nan))

    def test_empty_items(self):
        vi.build([], self.path(), FakeEmbedder(16), "fp")
        with vi.open_index(self.path()) as index:
            self.assertEqual(index.count, 0)
            self.assertEqual(vi.nearest(index, np.ones(16)), [])


class WithoutNumpyTest(unittest.TestCase):
    def test_module_imports_and_use_explains(self):
        from llmkit import vecindex
        with mock.patch.dict("sys.modules", {"numpy": None}):
            with self.assertRaises(ImportError) as cm:
                vecindex.nearest(None, [0.0])
        self.assertIn("pip install numpy", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
