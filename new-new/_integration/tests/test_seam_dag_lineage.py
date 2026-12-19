"""Seam g: `dag_spec.py render lineage` writes nodes.csv / edges.csv that the repo's existing
`Lineage/lineage graph/build_lineage.py` builds into a graph with no loss: every node and edge
survives, and nothing is invented. The existing tool is used read-only; all output goes to a temp dir."""
import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
DAG = KIT / "dag-spec" / "dag_spec.py"
SPEC = KIT / "dag-spec" / "dag-spec.example.json"
BUILDER = KIT.parent / "Lineage" / "lineage graph" / "build_lineage.py"


def run(*argv):
    return subprocess.run([sys.executable, "-B", *map(str, argv)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)


def rows(p):
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


@unittest.skipUnless(DAG.is_file() and SPEC.is_file(), "dag-spec missing")
@unittest.skipUnless(BUILDER.is_file(), "Lineage/lineage graph/build_lineage.py not beside new-new/")
class DagSpecToLineage(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_round_trip(self):
        r = run(DAG, "render", "lineage", "--spec", SPEC, "--out", self.tmp / "in")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        nodes_in = rows(self.tmp / "in" / "nodes.csv")
        edges_in = rows(self.tmp / "in" / "edges.csv")
        self.assertTrue(nodes_in and edges_in)
        r = run(BUILDER, "build", "--in", self.tmp / "in", "--out", self.tmp / "out")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        nodes_out = rows(self.tmp / "out" / "lineage_nodes.csv")
        edges_out = rows(self.tmp / "out" / "lineage_edges.csv")
        self.assertEqual({n["id"] for n in nodes_out}, {n["id"] for n in nodes_in})
        key = lambda e: (e["source"], e["target"], e["type"])  # noqa: E731
        self.assertEqual({key(e) for e in edges_out}, {key(e) for e in edges_in})
        self.assertEqual({n["type"] for n in nodes_out} - {"workflow", "job", "table"}, set())
        graph = json.loads((self.tmp / "out" / "lineage_graph.json").read_text(encoding="utf-8"))
        self.assertEqual(len(graph["nodes"]), len(nodes_in))
        index = json.loads((self.tmp / "out" / "graph" / "index.json").read_text(encoding="utf-8"))
        self.assertIn("wf:", json.dumps(index))  # the workflow is an entry point


if __name__ == "__main__":
    unittest.main()
