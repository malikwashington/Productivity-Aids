"""Retrieval tests for {{name}}: redact -> index -> query, offline, in a temp folder.

Run: python -m unittest discover -s tests -v   (or: python ci.py --stage test)
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(*argv):
    p = subprocess.run([sys.executable, *map(str, argv)], cwd=str(ROOT), capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


class Rag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name)
        rc, out, err = run("scripts/build_index.py", "--out", cls.out)
        assert rc == 0, out + err
        cls.index = cls.out / "rag.sqlite"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def query(self, q):
        rc, out, err = run("tools/rag-lite/rag_lite.py", "query", "--index", self.index, "--q", q, "-k", "3", "--json")
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def test_contact_details_never_reach_the_index(self):
        with closing(sqlite3.connect(str(self.index))) as con:
            text = " ".join(str(v) for row in con.execute("SELECT * FROM chunks") for v in row)
        self.assertNotIn("records-desk@example.com", text)
        self.assertNotIn("555 0100", text)

    def test_retention_question_finds_the_retention_document(self):
        hits = self.query("how long are request records retained")
        top = hits["results"][0] if isinstance(hits, dict) else hits[0]
        self.assertIn("retention", json.dumps(top))

    def test_index_integrity(self):
        rc, out, err = run("tools/rag-lite/rag_lite.py", "verify", "--index", self.index)
        self.assertEqual(rc, 0, out + err)


class Rebuild(unittest.TestCase):
    """Rebuilds run against a private copy of the project, so the shared fixture above stays intact."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = Path(self.tmp.name) / "proj"
        shutil.copytree(ROOT, self.proj, ignore=shutil.ignore_patterns("out", ".git", "__pycache__"))
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def build(self):
        p = subprocess.run([sys.executable, "scripts/build_index.py", "--out", str(self.out)],
                           cwd=str(self.proj), capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def test_withdrawn_document_not_retrievable(self):
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertTrue((self.out / "corpus" / "retention.md").exists())
        (self.proj / "docs/source/retention.md").rename(Path(self.tmp.name) / "retention.md")
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("2 document(s)", out)
        self.assertFalse((self.out / "corpus" / "retention.md").exists())
        p = subprocess.run([sys.executable, "tools/rag-lite/rag_lite.py", "query", "--index", str(self.out / "rag.sqlite"),
                            "--q", "how long are request records retained", "-k", "3", "--json"],
                           cwd=str(self.proj), capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("retention.md", p.stdout)

    def test_failed_rebuild_keeps_old_index(self):
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        idx = self.out / "rag.sqlite"
        before = hashlib.sha256(idx.read_bytes()).hexdigest()
        corpus_before = sorted(p.name for p in (self.out / "corpus").iterdir())
        (self.proj / "tools/redact/redact.json").write_text("{not json")
        rc, out, err = self.build()
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(hashlib.sha256(idx.read_bytes()).hexdigest(), before)
        self.assertEqual(sorted(p.name for p in (self.out / "corpus").iterdir()), corpus_before)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])

    def test_source_inside_out_is_refused_and_untouched(self):
        keep = self.out / ".corpus-old"
        keep.mkdir(parents=True)
        (keep / "a.md").write_text("original\n")
        p = subprocess.run([sys.executable, "scripts/build_index.py", "--source", str(keep), "--out", str(self.out)],
                           cwd=str(self.proj), capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertEqual((keep / "a.md").read_text(), "original\n")

    def test_unrelated_dotdir_in_out_survives_a_rebuild(self):
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        other = self.out / ".corpus-old"
        other.mkdir()
        (other / "x.md").write_text("mine\n")
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual((other / "x.md").read_text(), "mine\n")

    def test_failed_publish_rolls_back_both_outputs(self):
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        idx, corpus = self.out / "rag.sqlite", self.out.resolve() / "corpus"
        sha = hashlib.sha256(idx.read_bytes()).hexdigest()
        names = sorted(p.name for p in corpus.iterdir())
        bi = self._load_script()
        real = bi.os.rename

        def flaky(a, b):
            if Path(b) == corpus and Path(a).name.startswith(".corpus-") and "old" not in Path(a).name:
                raise PermissionError("cannot install staged corpus")
            return real(a, b)

        with mock.patch.object(bi.os, "rename", flaky):
            rc = bi.main(["--out", str(self.out)])
        self.assertEqual(rc, 1)
        self.assertEqual(hashlib.sha256(idx.read_bytes()).hexdigest(), sha)
        self.assertEqual(sorted(p.name for p in corpus.iterdir()), names)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])

    def test_published_corpus_is_not_private(self):
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        self.assertTrue((self.out / "corpus").stat().st_mode & 0o055 == 0o055)

    # --- publish failure handling -------------------------------------------------------------
    def _load_script(self):
        """A fresh copy of this test's own build_index.py, so ROOT is the temp project and not a stale one."""
        spec = importlib.util.spec_from_file_location("build_index_under_test", str(self.proj / "scripts/build_index.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _publish_env(self):
        rc, out, err = self.build()
        self.assertEqual(rc, 0, out + err)
        idx, corpus = self.out / "rag.sqlite", self.out.resolve() / "corpus"
        bi = self._load_script()
        state = (hashlib.sha256(idx.read_bytes()).hexdigest(), sorted(p.name for p in corpus.iterdir()))
        return bi, idx, corpus, state

    @staticmethod
    def _kind(path):
        n = Path(path).name
        if n == "corpus":
            return "corpus"
        if n.startswith(".corpus-old-"):
            return "old"
        if n.startswith(".corpus-"):
            return "stage"
        return "other"

    def _run_failing(self, bi, fail_rename=(), fail_replace=None):
        """fail_rename: (source kind, target kind) pairs whose os.rename raises; fail_replace: exception."""
        real_rename = bi.os.rename

        def rename(a, b):
            if (self._kind(a), self._kind(b)) in fail_rename:
                raise PermissionError(f"injected: {self._kind(a)} -> {self._kind(b)}")
            return real_rename(a, b)

        def replace(a, b):
            if fail_replace is not None:
                raise fail_replace
            return os.replace(a, b)

        err = io.StringIO()
        with mock.patch.object(bi.os, "rename", rename), mock.patch.object(bi.os, "replace", replace), \
                contextlib.redirect_stderr(err):
            rc = bi.main(["--out", str(self.out)])
        return rc, err.getvalue()

    def _assert_unchanged(self, idx, corpus, state, err):
        self.assertIn("previous outputs are unchanged", err)
        self.assertEqual(hashlib.sha256(idx.read_bytes()).hexdigest(), state[0])
        self.assertEqual(sorted(p.name for p in corpus.iterdir()), state[1])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])

    def test_failed_index_replace_rolls_back_the_corpus_swap(self):
        bi, idx, corpus, state = self._publish_env()
        rc, err = self._run_failing(bi, fail_replace=PermissionError("injected index replace"))
        self.assertEqual(rc, 1)
        self._assert_unchanged(idx, corpus, state, err)

    def test_interrupt_during_publish_rolls_back(self):
        bi, idx, corpus, state = self._publish_env()
        with self.assertRaises(KeyboardInterrupt):
            self._run_failing(bi, fail_replace=KeyboardInterrupt())
        self.assertEqual(hashlib.sha256(idx.read_bytes()).hexdigest(), state[0])
        self.assertEqual(sorted(p.name for p in corpus.iterdir()), state[1])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["corpus", "rag.sqlite"])

    def test_restore_of_old_corpus_failing_keeps_everything(self):
        bi, idx, corpus, state = self._publish_env()
        rc, err = self._run_failing(bi, fail_rename=[("stage", "corpus"), ("old", "corpus")])
        self.assertEqual(rc, 1)
        self.assertIn("could not be rolled back", err)
        self.assertNotIn("previous outputs are unchanged", err)
        olds = [p for p in self.out.iterdir() if p.name.startswith(".corpus-old-")]
        stages = [p for p in self.out.iterdir() if p.name.startswith(".corpus-") and p not in olds]
        self.assertEqual(len(olds), 1)
        self.assertEqual(len(stages), 1)
        self.assertEqual(sorted(p.name for p in olds[0].iterdir()), state[1])
        self.assertIn(str(olds[0]), err)
        self.assertIn(str(stages[0]), err)
        self.assertIn("index is old", err)
        self.assertEqual(hashlib.sha256(idx.read_bytes()).hexdigest(), state[0])

    def test_undoing_the_corpus_swap_failing_keeps_everything(self):
        bi, idx, corpus, state = self._publish_env()
        rc, err = self._run_failing(bi, fail_rename=[("corpus", "stage")], fail_replace=PermissionError("injected"))
        self.assertEqual(rc, 1)
        self.assertIn("could not be rolled back", err)
        self.assertNotIn("previous outputs are unchanged", err)
        olds = [p for p in self.out.iterdir() if p.name.startswith(".corpus-old-")]
        self.assertEqual(len(olds), 1)
        self.assertEqual(sorted(p.name for p in olds[0].iterdir()), state[1])
        self.assertTrue(corpus.is_dir())  # the new build, named as such in the message
        self.assertIn(str(olds[0]), err)
        self.assertIn("index is old", err)
        self.assertTrue((self.out / ".rag.sqlite.tmp").exists())

    def test_build_phase_oserror_is_not_reported_as_publishing(self):
        bi, idx, corpus, state = self._publish_env()
        err = io.StringIO()
        with mock.patch.object(bi, "build", side_effect=PermissionError("injected build")), \
                contextlib.redirect_stderr(err):
            rc = bi.main(["--out", str(self.out)])
        self.assertEqual(rc, 1)
        self.assertIn("build failed", err.getvalue())
        self.assertNotIn("publishing failed", err.getvalue())


if __name__ == "__main__":
    unittest.main()
