"""Retrieval tests for {{name}}: redact -> index -> query, offline, in a temp folder.

Run: python -m unittest discover -s tests -v   (or: python ci.py --stage test)
"""
import json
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


if __name__ == "__main__":
    unittest.main()
