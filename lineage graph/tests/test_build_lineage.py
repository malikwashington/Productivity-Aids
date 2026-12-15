"""Tests for build_lineage.py: several input folders, and that one folder still builds as before."""
import contextlib
import csv
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

_spec = importlib.util.spec_from_file_location("build_lineage_under_test", os.path.join(ROOT, "build_lineage.py"))
bl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bl)


def write_csv(folder, name, header, rows):
    with open(os.path.join(folder, name), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(rows)


def folder(base, name, nodes=(), edges=(), columns=()):
    d = os.path.join(base, name)
    os.makedirs(d)
    write_csv(d, "nodes.csv", ["id", "type", "label", "owner"], nodes)
    write_csv(d, "edges.csv", ["source", "target", "type", "certainty", "evidence"], edges)
    if columns:
        write_csv(d, "columns.csv", ["table_id", "name", "type", "comment", "known_from"], columns)
    return d


def load(*dirs):
    G = bl.Graph()
    with contextlib.redirect_stderr(io.StringIO()):
        for d in dirs:
            bl.load_csv_inputs(d, G)
    return G


def mask_dates(b):
    return re.sub(rb"\d{4}-\d{2}-\d{2}", b"DATE", b)


class TmpCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name


class MergeTest(TmpCase):
    def test_nodes_and_edges_from_both_folders_are_kept(self):
        a = folder(self.tmp, "a", nodes=[["acme.orders", "table", "", ""]], edges=[["acme.orders", "rpt/sales", "report_uses", "fact", "ev1"]])
        b = folder(self.tmp, "b", nodes=[["rpt/sales", "report", "", ""]], edges=[["acme.orders", "rpt/sales", "report_uses", "fact", "ev2"]])
        G = load(a, b)
        self.assertEqual(sorted(G.nodes), ["acme.orders", "rpt/sales"])
        self.assertEqual(G.edges[("acme.orders", "rpt/sales", "report_uses")]["evidence"], ["ev1", "ev2"])

    def test_first_folder_wins_on_type_and_attributes_later_fills_gaps(self):
        a = folder(self.tmp, "a", nodes=[["acme.orders", "table", "", "alice"], ["x", "table", "", ""]])
        b = folder(self.tmp, "b", nodes=[["acme.orders", "view", "", "bob"], ["x", "table", "", "carol"]])
        G = load(a, b)
        self.assertEqual(G.nodes["acme.orders"]["type"], "table")
        self.assertEqual(G.nodes["acme.orders"]["owner"], "alice")
        self.assertEqual(G.nodes["x"]["owner"], "carol")

    def test_type_conflict_across_folders_logs_a_warning_with_both_types(self):
        a = folder(self.tmp, "a", nodes=[["acme.orders", "table", "", ""]])
        b = folder(self.tmp, "b", nodes=[["acme.orders", "view", "", ""]])
        warns = [m for m in load(a, b).log if m.startswith("[warn]")]
        self.assertEqual(len(warns), 1)
        self.assertIn("1 node(s)", warns[0])
        self.assertIn("acme.orders (table kept, view ignored)", warns[0])

    def test_no_warning_when_types_agree_or_conflict_is_inside_one_folder(self):
        a = folder(self.tmp, "a", nodes=[["n1", "table", "", ""], ["n2", "table", "", ""], ["n2", "view", "", ""]])
        b = folder(self.tmp, "b", nodes=[["n1", "table", "", ""]])
        self.assertEqual([m for m in load(a, b).log if m.startswith("[warn]")], [])

    def test_warning_lists_only_the_first_few_ids(self):
        ids = [f"t{i}" for i in range(8)]
        a = folder(self.tmp, "a", nodes=[[i, "table", "", ""] for i in ids])
        b = folder(self.tmp, "b", nodes=[[i, "view", "", ""] for i in ids])
        warn = [m for m in load(a, b).log if m.startswith("[warn]")][0]
        self.assertIn("8 node(s)", warn)
        self.assertIn("t4 (", warn)
        self.assertNotIn("t5 (", warn)

    def test_edge_certainty_first_folder_wins(self):
        def e(c):
            return [["a", "b", "reads", c, "ev"]]
        G = load(folder(self.tmp, "a", edges=e("exact")), folder(self.tmp, "b", edges=e("guess")))
        self.assertEqual(G.edges[("a", "b", "reads")]["certainty"], "exact")


class IdWhitespaceTest(unittest.TestCase):
    def test_ids_are_trimmed_wherever_they_are_used(self):
        G = bl.Graph()
        G.node("pkg:Sales ", "report_package")
        G.node(" acme.orders", "table")
        G.edge("acme.orders ", "pkg:Sales ", "package_uses", "tab")
        G.edge("acme.orders", "pkg:Sales", "package_uses", "tab 2")
        G.column("pkg:Sales ", "Amt", "acme.orders.amt; acme.orders.tax ", "", "x", "")
        G.inventory("acme.orders ", [dict(name="amt")])
        G.merge_inventory(" acme.orders", [dict(name="tax")])
        self.assertEqual(set(G.nodes), {"pkg:Sales", "acme.orders"})
        self.assertEqual(list(G.edges), [("acme.orders", "pkg:Sales", "package_uses")])
        edge = G.edges[("acme.orders", "pkg:Sales", "package_uses")]
        self.assertEqual((edge["source"], edge["target"], edge["evidence"]), ("acme.orders", "pkg:Sales", ["tab", "tab 2"]))
        row = G.column_lineage[0]
        self.assertEqual((row["target_table"], row["source_refs"]), ("pkg:Sales", "acme.orders.amt;acme.orders.tax"))
        self.assertEqual([c["name"] for c in G.columns["acme.orders"]], ["amt", "tax"])


class InventoryTest(TmpCase):
    def test_columns_merge_by_name_ignoring_case(self):
        a = folder(self.tmp, "a", columns=[["acme.orders", "Order_ID", "int", "", "job1"], ["acme.orders", "amount", "", "", ""]])
        b = folder(self.tmp, "b", columns=[["acme.orders", "ORDER_ID", "bigint", "primary key", "job2;job1"],
                                           ["acme.orders", "AMOUNT", "decimal", "", ""],
                                           ["acme.orders", "region", "text", "", ""]])
        cols = load(a, b).columns["acme.orders"]
        self.assertEqual([c["name"] for c in cols], ["Order_ID", "amount", "region"])
        self.assertEqual(cols[0], {"name": "Order_ID", "type": "int", "comment": "primary key", "known_from": ["job1", "job2"]})
        self.assertEqual(cols[1]["type"], "decimal")

    def test_tables_only_in_one_folder_pass_through(self):
        a = folder(self.tmp, "a", columns=[["t1", "c", "", "", ""]])
        b = folder(self.tmp, "b", columns=[["t2", "d", "", "", ""]])
        self.assertEqual(sorted(load(a, b).columns), ["t1", "t2"])

    def test_duplicate_rows_in_one_folder_are_kept_as_before(self):
        a = folder(self.tmp, "a", columns=[["t1", "c", "", "", ""], ["t1", "c", "int", "", ""]])
        self.assertEqual(len(load(a).columns["t1"]), 2)


class CliTest(TmpCase):
    def build(self, ins, out, config=None):
        argv = ["build"] + (["--config", config] if config else [])
        for d in ins:
            argv += ["--in", d]
        with contextlib.redirect_stderr(io.StringIO()):
            bl.main(argv + ["--out", out])

    def test_in_repeats_and_is_required(self):
        a = folder(self.tmp, "a", nodes=[["n1", "table", "", ""]])
        b = folder(self.tmp, "b", nodes=[["n2", "table", "", ""]])
        out = os.path.join(self.tmp, "out")
        self.build([a, b], out)
        with open(os.path.join(out, "lineage_nodes.csv"), encoding="utf-8-sig") as f:
            self.assertEqual(sorted(r["id"] for r in csv.DictReader(f)), ["n1", "n2"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            bl.main(["build", "--out", self.tmp])

    def test_help_says_to_pass_the_authoritative_folder_first(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            bl.main(["build", "--help"])
        self.assertIn("authoritative folder first", " ".join(out.getvalue().split()))

    def test_single_folder_output_equals_the_bundled_example(self):
        example = os.path.join(ROOT, "example", "out")
        self.build([os.path.join(ROOT, "example")], self.tmp, os.path.join(ROOT, "lineage.json"))

        def rows(base, name):
            with open(os.path.join(base, name), encoding="utf-8-sig", newline="") as f:
                return [{k: v for k, v in r.items() if k != "date_observed"} for r in csv.DictReader(f)]
        for name in ("lineage_nodes.csv", "lineage_edges.csv", "column_lineage.csv"):
            self.assertEqual(rows(self.tmp, name), rows(example, name), name)
        # Not the JSON or the HTML: their log lines hold the input path and the build time.
        # If these two differ, example/out is behind lineage.json or the builder: rebuild it.
        for rel in ("graph/index.json", "graph/GRAPH.md"):
            with open(os.path.join(example, rel), "rb") as f:
                want = f.read()
            with open(os.path.join(self.tmp, rel), "rb") as f:
                got = f.read()
            self.assertEqual(mask_dates(got.replace(b"\r\n", b"\n")), mask_dates(want.replace(b"\r\n", b"\n")), rel)
        checked = 0
        for dirpath, _, files in os.walk(os.path.join(example, "graph", "nodes")):
            for name in files:
                rel = os.path.relpath(os.path.join(dirpath, name), example)
                with open(os.path.join(example, rel), "rb") as f:
                    want = f.read()
                with open(os.path.join(self.tmp, rel), "rb") as f:
                    got = f.read()
                self.assertEqual(mask_dates(got.replace(b"\r\n", b"\n")), mask_dates(want.replace(b"\r\n", b"\n")), rel)
                checked += 1
        self.assertEqual(checked, 16)

    def test_html_escapes_every_less_than(self):
        a = folder(self.tmp, "a", nodes=[["n1", "table", "a<!--<script>b", ""]])
        out = os.path.join(self.tmp, "out")
        self.build([a], out)
        with open(os.path.join(out, "lineage_graph.html"), encoding="utf-8") as f:
            html = f.read()
        data = html[html.index("const DATA = "):]
        self.assertNotIn("a<!--", data)
        self.assertIn("a\\u003c!--\\u003cscript>b", data)

    def test_html_config_carries_the_certainty_classes_only_when_configured(self):
        a = folder(self.tmp, "a", nodes=[["n1", "table", "", ""]])
        cfg = os.path.join(self.tmp, "c.json")
        with open(cfg, "w") as f:
            json.dump({"certainty_classes": {"mapping": [], "fact": ["x"], "lead": ["maybe"]}}, f)
        out = os.path.join(self.tmp, "out")
        self.build([a], out, cfg)
        with open(os.path.join(out, "lineage_graph.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["config"]["certainty_classes"]["lead"], ["maybe"])

    def test_known_from_survives_only_if_every_folder_with_the_node_carries_it(self):
        def nodes_with(name, rows):
            d = os.path.join(self.tmp, name); os.makedirs(d)
            write_csv(d, "nodes.csv", ["id", "type", "known_from"], rows)
            return d
        wb = "mapping workbook (not verified)"
        cat = nodes_with("cat", [["a", "table", ""], ["b", "table", ""]])
        w1 = nodes_with("w1", [["a", "table", wb], ["c", "table", wb], ["b", "table", wb]])
        w2 = nodes_with("w2", [["c", "table", wb], ["b", "table", ""]])
        G = load(cat, w1, w2)
        self.assertNotIn("known_from", G.nodes["a"])   # catalog first, no label: a later folder cannot add one
        self.assertEqual(G.nodes["c"]["known_from"], wb)  # both folders carry it
        self.assertNotIn("known_from", G.nodes["b"])
        G = load(w1, w2, cat)
        self.assertNotIn("known_from", G.nodes["a"])   # a later folder without the label removes it
        self.assertEqual(G.nodes["c"]["known_from"], wb)

    def test_missing_or_empty_in_folder_is_an_error_naming_it(self):
        empty = os.path.join(self.tmp, "empty"); os.makedirs(empty)
        for d in (os.path.join(self.tmp, "nope"), empty):
            with self.assertRaises(SystemExit) as cm:
                self.build([d], os.path.join(self.tmp, "out"))
            self.assertIn(d, str(cm.exception))

    def test_long_evidence_does_not_crash_and_the_cut_is_logged(self):
        a = folder(self.tmp, "a", nodes=[["n1", "table", "", ""], ["n2", "table", "", ""]],
                   edges=[["n1", "n2", "reads", "c", "x" * 200000]])
        out = os.path.join(self.tmp, "out")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            bl.main(["build", "--in", a, "--out", out])
        self.assertIn("[warn] 1 edge(s) have more than 2,000 characters of evidence", err.getvalue())
        with open(os.path.join(out, "lineage_edges.csv"), encoding="utf-8-sig") as f:
            self.assertEqual(len(next(csv.DictReader(f))["evidence"]), 2000)

    def test_column_rows_differing_only_in_expression_are_kept_and_exact_duplicates_collapse(self):
        a = folder(self.tmp, "a", nodes=[["n1", "table", "", ""]])
        write_csv(a, "column_lineage.csv", ["target_table", "target_column", "source_refs", "expression", "via", "evidence"],
                  [["r", "c", "t.a", "a + 1", "report SQL", "e"], ["r", "c", "t.a", "a * 2", "report SQL", "e"],
                   ["r", "c", "t.a", "a * 2", "report SQL", "e"]])
        out = os.path.join(self.tmp, "out")
        self.build([a], out)
        with open(os.path.join(out, "column_lineage.csv"), encoding="utf-8-sig") as f:
            self.assertEqual([r["expression"] for r in csv.DictReader(f)], ["a + 1", "a * 2"])


NODE = shutil.which("node")
TEMPLATE = os.path.join(ROOT, "lineage_template.html")


def template_line(prefix):
    with open(TEMPLATE, encoding="utf-8") as f:
        return next(line for line in f if line.startswith(prefix))


class ViewerTest(unittest.TestCase):
    def test_template_declares_the_lead_rules_and_escapes_quotes(self):
        with open(TEMPLATE, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("isLead(e.certainty||'')", text)
        self.assertIn("edgeDashed(e)?' dashed'", text)
        self.assertIn("'\"':'&quot;'", text)
        self.assertIn("leads (certainty marked not verified)", text)
        self.assertIn("if(!hasLeads()) document.getElementById('leadnote')?.remove();", text)
        self.assertIn('<span id="leadnote">', text)

    @unittest.skipUnless(NODE, "needs node")
    def test_lead_edges_are_dashed_and_feeds_text_counts_leads_apart(self):
        code = "\n".join([
            "const CFG = {certainty_classes: {lead: ['maybe']}};",
            template_line("const isLead"), template_line("const edgeDashed"), template_line("const feedsText"),
            "const out = [edgeDashed({type:'reads', certainty:'maybe'}), edgeDashed({type:'reads', certainty:'script'}),",
            "  edgeDashed({type:'candidate', certainty:'script'}), edgeDashed({type:'reads'}),",
            "  feedsText([{via:'a'},{via:'b'},{via:'maybe'}]), feedsText([{via:'maybe'}]), feedsText([{via:'a'}])];",
            "CFG.certainty_classes = undefined; out.push(edgeDashed({type:'reads', certainty:'maybe'}));",
            "console.log(JSON.stringify(out));"])
        res = subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(res.stdout), [True, False, True, False, "feeds 2 downstream column(s), 1 not verified",
                                                  "feeds 1 downstream column(s), not verified", "feeds 1 downstream column(s)", False])

    def test_tooltips_and_chips_escape_every_text_value(self):
        def placeholders(line):  # every ${...} in a template literal, nested braces included
            out, i = [], line.find("${")
            while i >= 0:
                depth, j = 1, i + 2
                while depth:
                    depth += {"{": 1, "}": -1}.get(line[j], 0); j += 1
                out.append(line[i + 2:j - 1]); i = line.find("${", j)
            return out
        with open(TEMPLATE, encoding="utf-8") as f:
            lines = [ln for ln in f if "=>tip(ev," in ln or "el.className='chip'" in ln]
        self.assertEqual(len(lines), 3)  # the type chips, the edge tooltip, the node tooltip
        numbers = {"e.evidence.length", "n.degree||0", "n"}
        raw = [p for ln in lines for p in placeholders(ln) if p not in numbers and "esc(" not in p]
        self.assertEqual(raw, [])

    @unittest.skipUnless(NODE, "needs node")
    def test_table_view_says_when_it_shows_only_the_first_rows(self):
        with open(TEMPLATE, encoding="utf-8") as f:
            text = f.read()
        start = text.index("function tableView")
        body = text[start:text.index("\n", text.index("getElementById('tableview').innerHTML", start))]
        code = "\n".join([
            template_line("function esc"),
            "const box = {}; const document = {getElementById: () => box};",
            "const es = Array.from({length: 3005}, (_, i) => ({source: 's'+i, target: 't', type: 'reads', evidence: []}));",
            "const visible = () => [{id: 't'}].concat(es.map(e => ({id: e.source}))); const visEdges = () => es;",
            body, "tableView();",
            "const h = box.innerHTML; console.log(JSON.stringify([h.split('<tr><td>s').length - 1, h.includes('first 3000 of 3005'), h.includes('5 more')]));"])
        res = subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(res.stdout), [3000, True, True])


class LayoutAndFileNameTest(TmpCase):
    def test_a_layer_that_is_not_a_lane_moves_to_the_nearest_lane_with_a_warning(self):
        G = bl.Graph()
        G.node("a", "table", layer="2.7"); G.node("b", "table", layer="4")
        with contextlib.redirect_stderr(io.StringIO()):
            bl.finalize(G, bl.load_config(None))
        self.assertEqual((G.nodes["a"]["layer"], G.nodes["b"]["layer"]), (2.5, 4.0))
        warns = [m for m in G.log if m.startswith("[warn]")]
        self.assertEqual(len(warns), 1)
        self.assertIn("a (2.7)", warns[0])

    def test_ids_that_differ_only_in_case_get_different_file_names(self):
        a = folder(self.tmp, "a", nodes=[["warehouse.Dim_Account", "table", "", ""], ["warehouse.dim_account", "table", "", ""]])
        out = os.path.join(self.tmp, "out")
        with contextlib.redirect_stderr(io.StringIO()):
            bl.main(["build", "--in", a, "--out", out])
        with open(os.path.join(out, "graph", "paths.json"), encoding="utf-8") as f:
            paths = json.load(f)
        self.assertEqual(len({p.lower() for p in paths.values()}), 2, paths)
        self.assertEqual(paths["warehouse.dim_account"], "nodes/table/warehouse.dim_account.json")


if __name__ == "__main__":
    unittest.main()
