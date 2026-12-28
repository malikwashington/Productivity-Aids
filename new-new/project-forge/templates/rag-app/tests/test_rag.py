"""Retrieval tests for {{name}}: redact -> index -> query, offline, in a temp folder.

Run: python -m unittest discover -s tests -v   (or: python ci.py --stage test)
"""
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
