"""Offline tests for column_classify.load_classes, require_policy and resolve_for."""
import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("column_classify", ROOT / "column_classify.py")
cc = importlib.util.module_from_spec(_spec)
sys.modules["column_classify"] = cc
_spec.loader.exec_module(cc)

from data_classes.policy import PolicyError, parse_policy  # noqa: E402

DECISION = {"by": "privacy-officer", "justification": "release of this field was reviewed", "covers": ["release"]}


def make_policy(version, release_rule):
    doc = {"version": version, "classes": {"person_identifier": {
        "severity": "high", "decision": DECISION,
        "rules": {"dev_copy": "drop", "release": release_rule, "message": "drop", "llm": "drop"}}}}
    return parse_policy(doc)


OVERRIDE = [{"action": {"action": "keep"}, "decision": DECISION, "destination": "release",
             "reason": "published business address"}]


def write_csv(path, policy, rows=None, fields=None):
    fields = fields or cc.CSV_FIELDS
    rows = rows if rows is not None else [
        {"object": "sales.orders", "column": "customer_email", "data_classes": "person_identifier",
         "severity": "high", "matched_on": "name:email", "finding": "unmasked"},
        {"object": "sales.orders", "column": "contact_email", "data_classes": "person_identifier",
         "overrides": json.dumps(OVERRIDE), "severity": "high", "matched_on": "name:email",
         "finding": "superseded"},
        {"object": "sales.orders", "column": "status", "data_classes": "", "severity": "",
         "matched_on": "", "finding": ""},
        {"object": "crm.contacts", "column": "email", "data_classes": "person_identifier",
         "severity": "high", "matched_on": "name:email", "finding": "gated"},
    ]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore", restval="")
        w.writeheader()
        for r in rows:
            w.writerow({"policy_version": policy.version, "policy_sha256": policy.sha256, **r})


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name) / "column_classes.csv"
        self.v1 = make_policy("v1", "drop")
        self.v2 = make_policy("v2", "keep")

    def tearDown(self):
        self.tmp.cleanup()

    def test_classified_under_other_policy_refuses(self):
        write_csv(self.p, self.v1)
        c = cc.load_classes(self.p)
        cc.require_policy(c, self.v1)
        with self.assertRaisesRegex(cc.ClassifyError, "sha256:.*sha256:") as ctx:
            cc.require_policy(c, self.v2)
        self.assertIn(self.v1.sha256, str(ctx.exception))
        self.assertIn(self.v2.sha256, str(ctx.exception))

    def test_superseded_row_is_returned_and_override_applies(self):
        write_csv(self.p, self.v1)
        row = next(r for r in cc.load_classes(self.p).rows if r.column == "contact_email")
        self.assertEqual(row.finding, "superseded")
        self.assertEqual(cc.resolve_for(row, self.v1, "release").action["action"], "keep")
        plain = next(r for r in cc.load_classes(self.p).rows if r.column == "customer_email")
        self.assertEqual(cc.resolve_for(plain, self.v1, "release").action["action"], "drop")

    def test_object_filter_matches_suffix(self):
        write_csv(self.p, self.v1)
        rows = cc.load_classes(self.p, "orders").rows
        self.assertEqual({r.object for r in rows}, {"sales.orders"})
        self.assertEqual(len(rows), 3)
        self.assertEqual({r.object for r in cc.load_classes(self.p, "sales.orders").rows}, {"sales.orders"})
        self.assertEqual(len(cc.load_classes(self.p, "ders").rows), 0)
        self.assertEqual(len(cc.load_classes(self.p).rows), 4)

    def test_old_shape_file_is_refused_naming_the_new_field(self):
        old = [f for f in cc.CSV_FIELDS if f not in ("extends", "overrides", "policy_version", "policy_sha256")]
        write_csv(self.p, self.v1, fields=old)
        with self.assertRaisesRegex(cc.ClassifyError, "old shape.*policy_sha256"):
            cc.load_classes(self.p)

    def test_thin_override_decision_in_csv_is_refused(self):
        thin = [dict(OVERRIDE[0], decision={"by": "someone"})]
        write_csv(self.p, self.v1, rows=[{"object": "t", "column": "a", "data_classes": "person_identifier",
                                          "overrides": json.dumps(thin), "severity": "high",
                                          "matched_on": "name:x", "finding": "superseded"}])
        with self.assertRaisesRegex(cc.ClassifyError, "justification"):
            cc.load_classes(self.p)

    def test_no_rows_is_refused(self):
        write_csv(self.p, self.v1, rows=[])
        with self.assertRaisesRegex(cc.ClassifyError, "no rows"):
            cc.load_classes(self.p)

    def test_unmatched_column_keeps_by_the_resolve_rule(self):
        write_csv(self.p, self.v1)
        row = next(r for r in cc.load_classes(self.p).rows if r.column == "status")
        self.assertEqual(row.classes, ())
        res = cc.resolve_for(row, self.v1, "release")
        self.assertEqual((res.action["action"], res.source), ("keep", "unclassified"))

    def test_unmatched_column_takes_the_policy_unclassified_rule(self):
        doc = {"version": "v4", "unclassified": {"release": "drop", "llm": {"action": "redact"}},
               "classes": {"person_identifier": {"severity": "high", "decision": DECISION,
                                                 "rules": {"release": "keep", "dev_copy": "drop"}}}}
        policy = parse_policy(doc)
        write_csv(self.p, policy)
        rows = {r.column: r for r in cc.load_classes(self.p).rows}
        res = cc.resolve_for(rows["status"], policy, "release")
        self.assertEqual((res.action, res.source, res.gaps), ({"action": "drop"}, "unclassified", ()))
        self.assertEqual(cc.resolve_for(rows["status"], policy, "llm").action, {"action": "redact"})
        self.assertEqual(cc.resolve_for(rows["status"], policy, "dev_copy").action, {"action": "keep"})
        # classified columns and overrides are untouched
        self.assertEqual(cc.resolve_for(rows["customer_email"], policy, "release").source, "class:person_identifier")
        self.assertEqual(cc.resolve_for(rows["contact_email"], policy, "release").source, "override:privacy-officer")
        # the shared answer for a column with no row in the file at all
        self.assertEqual(cc.resolve_unclassified(policy, "release"), res)
        self.assertEqual(cc.resolve_unclassified(self.v1, "release").action, {"action": "keep"})

    def test_blank_class_never_resolves_to_keep(self):
        # a blank entry in a list, and a blank cell on a row that has a match recorded
        write_csv(self.p, self.v2, rows=[
            {"object": "t", "column": "a", "data_classes": "person_identifier;", "severity": "high",
             "matched_on": "name:x"},
            {"object": "t", "column": "b", "data_classes": "", "severity": "high", "matched_on": "name:x"},
        ])
        for row in cc.load_classes(self.p).rows:
            self.assertIn("", row.classes)
            with self.assertRaises(PolicyError):
                cc.resolve_for(row, self.v2, "release")

    def test_class_the_policy_lacks_is_exit_2_not_keep(self):
        write_csv(self.p, self.v1, rows=[{"object": "t", "column": "a", "data_classes": "gone_class",
                                          "severity": "high", "matched_on": "name:x"}])
        row = cc.load_classes(self.p).rows[0]
        with self.assertRaisesRegex(PolicyError, "gone_class"):
            cc.resolve_for(row, self.v1, "release")

    def test_class_without_rule_for_destination_drops_with_a_gap(self):
        doc = {"version": "v3", "classes": {"person_identifier": {
            "severity": "high", "decision": DECISION, "rules": {"dev_copy": "drop"}}}}
        policy = parse_policy(doc)
        write_csv(self.p, policy)
        row = next(r for r in cc.load_classes(self.p).rows if r.column == "customer_email")
        res = cc.resolve_for(row, policy, "release")
        self.assertEqual(res.action["action"], "drop")
        self.assertEqual(res.gaps, ("person_identifier",))


class RowsFor(unittest.TestCase):
    """Classifications.rows_for: the one case-insensitive lookup every privacy tool uses."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name) / "column_classes.csv"
        self.v1 = make_policy("v1", "drop")

    def tearDown(self):
        self.tmp.cleanup()

    def test_matches_whatever_the_case_or_quoting(self):
        write_csv(self.p, self.v1)
        c = cc.load_classes(self.p)
        for name in ("customer_email", "Customer_Email", "CUSTOMER_EMAIL", ' "Customer_Email" ', "[CUSTOMER_EMAIL]",
                     "`customer_email`"):
            self.assertEqual([r.column for r in c.rows_for(name)], ["customer_email"], name)
        self.assertEqual(c.rows_for("nope"), ())

    def test_object_matches_on_its_last_part(self):
        write_csv(self.p, self.v1)
        c = cc.load_classes(self.p)
        self.assertEqual({r.object for r in c.rows_for("EMAIL")}, {"crm.contacts"})
        self.assertEqual(len(c.rows_for("Email", object="CONTACTS")), 1)
        self.assertEqual(len(c.rows_for("Email", object="other.db.Contacts")), 1)
        self.assertEqual(c.rows_for("Email", object="orders"), ())

    def test_case_collision_with_different_classes_is_refused(self):
        rows = [{"object": "s.t", "column": "email", "data_classes": "person_identifier", "severity": "high",
                 "matched_on": "name:email", "finding": "unmasked"},
                {"object": "s.T", "column": "Email", "data_classes": "", "severity": "", "matched_on": "",
                 "finding": ""}]
        write_csv(self.p, self.v1, rows=rows)
        c = cc.load_classes(self.p)
        with self.assertRaisesRegex(cc.ClassifyError, "differ only in case"):
            c.rows_for("EMAIL")
        same = [dict(rows[0]), dict(rows[0], object="S.T", column="EMAIL")]
        write_csv(self.p, self.v1, rows=same)
        self.assertEqual(len(cc.load_classes(self.p).rows_for("email")), 2)


if __name__ == "__main__":
    unittest.main()
