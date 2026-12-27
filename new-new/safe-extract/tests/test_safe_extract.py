"""Offline tests for safe_extract.py. Fake data only."""
import contextlib
import csv
import hashlib
import io
import json
import os
import shlex
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import safe_extract as se  # noqa: E402
from _kitpath import resolve  # noqa: E402

sys.path.insert(0, str(resolve("column-actions", start=HERE)))
sys.path.insert(0, str(resolve("data-classes", start=HERE)))
from data_classes.policy import parse_policy  # noqa: E402

KEY_ENV = "SAFE_EXTRACT_TEST_KEY"
KEY = "0123456789abcdef0123456789abcdef"  # test-only key, the one the column-actions goldens use
DECISION = {"by": "privacy-officer", "justification": "safe-extract test fixture policy", "covers": ["tests"]}
RULES = {
    "person_identifier": {"dev_copy": "null", "release": "hmac"},
    "person_attribute": {"dev_copy": "null"},               # no release rule: a gap for an extract
    "member_number": {"release": {"action": "mask", "keep_last": 2}},
}
CSV_FIELDS = ["object", "column", "data_classes", "extends", "overrides", "severity", "matched_on",
              "gated", "gate", "finding", "definition", "policy_version", "policy_sha256"]


def policy_doc(rules, version="se.1"):
    return {"version": version, "classes": {
        name: {"severity": "high", "decision": DECISION, "rules": r} for name, r in rules.items()}}


def write_classes(path, rows, policy):
    """column_classes.csv as column-classify writes it, under `policy` (a policy document).
    rows: (object, column, classes, overrides or None)."""
    p = parse_policy(policy)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        for obj, col, cls, overrides in rows:
            w.writerow({"object": obj, "column": col, "data_classes": cls, "extends": "",
                        "overrides": json.dumps(overrides) if overrides else "",
                        "severity": "high" if cls else "", "matched_on": f"name:{col}" if cls else "",
                        "gated": "false", "gate": "",
                        "finding": ("superseded" if overrides else "unmasked") if cls else "",
                        "definition": "", "policy_version": p.version, "policy_sha256": p.sha256})

ROWS = [
    # region, category, member_count, avg_amount, contact_email, member_ref
    ["East", "A", "3", "10.5", "a@example.com", "M-000101"],
    ["East", "B", "40", "11.0", "b@example.com", "M-000102"],
    ["East", "C", "50", "12.0", "c@example.com", "M-000103"],
    ["East", "Total", "93", "11.6", "", ""],
    ["West", "A", "20", "9.0", "d@example.com", "M-000104"],
    ["West", "B", "30", "9.5", "e@example.com", "M-000105"],
    ["West", "C", "25", "8.0", "f@example.com", "M-000106"],
    ["West", "Total", "75", "8.8", "", ""],
    ["Total", "A", "23", "9.2", "", ""],
    ["Total", "B", "70", "10.1", "", ""],
    ["Total", "C", "75", "10.2", "", ""],
    ["Total", "Total", "168", "10.3", "", ""],
]
HEADER = ["region", "category", "member_count", "avg_amount", "contact_email", "member_ref"]


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = se.main(argv)
    return code, out.getvalue() + err.getvalue()


def read(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def hidden_once(rows, k_marker="<11"):
    """Every total relationship must hide 0 or >= 2 cells, else subtraction recovers one."""
    bad = []
    grid = {(r["region"], r["category"]): r["member_count"] for r in rows}
    regions = sorted({r for r, _ in grid})
    cats = sorted({c for _, c in grid})
    for reg in regions:
        cells = [grid[(reg, c)] for c in cats if (reg, c) in grid]
        if sum(v == k_marker for v in cells) == 1:
            bad.append(("row", reg))
    for cat in cats:
        cells = [grid[(r, cat)] for r in regions if (r, cat) in grid]
        if sum(v == k_marker for v in cells) == 1:
            bad.append(("col", cat))
    return bad


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.input = self.d / "result.csv"
        self.write_input(ROWS)
        self.cfg = json.loads((HERE / "safe-extract.example.json").read_text(encoding="utf-8"))
        self.cfg["key_env"] = KEY_ENV
        self.cfg.pop("classes_object")
        self.cfg_path = self.d / "safe-extract.json"
        self.save()
        self.out = self.d / "share.csv"
        self.rules = json.loads(json.dumps(RULES))
        self.policy_path = self.d / "policy.json"
        self.save_policy()
        self.classes = self.d / "column_classes.csv"
        os.environ[KEY_ENV] = KEY

    def tearDown(self):
        os.environ.pop(KEY_ENV, None)
        self.tmp.cleanup()

    def write_input(self, rows, header=HEADER):
        with open(self.input, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)

    def save(self):
        self.cfg_path.write_text(json.dumps(self.cfg), encoding="utf-8")

    def save_policy(self):
        self.policy_path.write_text(json.dumps(policy_doc(self.rules)), encoding="utf-8")

    def write_classes(self, rows, classified_under=None):
        write_classes(self.classes, rows, classified_under or policy_doc(self.rules))
        return ["--classes", str(self.classes)]

    def args(self, *extra):
        return ["--config", str(self.cfg_path), "--input", str(self.input), "--out", str(self.out),
                "--policy", str(self.policy_path), "--by", "data-owner",
                "--source-env", "prod", "--target-env", "partner", *extra]

    def manifest(self):
        return json.loads((self.d / "share.csv.manifest.json").read_text(encoding="utf-8"))


class PassTests(Base):
    def test_clean_run_writes_masked_suppressed_extract_and_manifest(self):
        q = self.d / "q.sql"
        q.write_text("SELECT region, category, member_count FROM v WHERE x = 1", encoding="utf-8")
        code, text = run(self.args("--query", str(q)))
        self.assertEqual(code, 0, text)
        rows = read(self.out)
        east_a = rows[0]
        self.assertEqual(east_a["member_count"], "<11")
        self.assertTrue(east_a["contact_email"].startswith("PERSON_IDENTIFIER_"))
        self.assertEqual(east_a["member_ref"], "****0101")
        self.assertEqual(east_a["avg_amount"], "", "group of 3 < min_group_size 5")
        self.assertEqual(rows[1]["avg_amount"], "11.0")
        self.assertEqual(hidden_once(rows), [])
        m = self.manifest()
        self.assertEqual(m["outputs"][0]["sha256"], hashlib.sha256(self.out.read_bytes()).hexdigest())
        self.assertEqual(m["query_sha256"], hashlib.sha256(q.read_bytes()).hexdigest())
        self.assertEqual(m["row_count"], 12)
        self.assertEqual(m["who"], "data-owner")
        self.assertEqual(m["classes"], {"contact_email": ["person_identifier"]})
        self.assertGreaterEqual(m["counts"]["suppressed_complementary"], 1)
        self.assertNotIn(os.environ[KEY_ENV], json.dumps(m))
        self.assertNotIn("a@example.com", self.out.read_text(encoding="utf-8"))

    def test_trim_pass(self):
        rows = [list(r) for r in ROWS]
        rows[1][0] = "  East\u200b "
        rows[1][1] = "B\x07"
        self.write_input(rows)
        code, text = run(self.args())
        self.assertEqual(code, 0, text)
        out = read(self.out)
        self.assertEqual((out[1]["region"], out[1]["category"]), ("East", "B"))

    def test_drop_column_need_not_be_allowlisted(self):
        self.write_input([r + ["internal"] for r in ROWS], HEADER + ["internal_note"])
        code, text = run(self.args())
        self.assertEqual(code, 0, text)
        self.assertNotIn("internal_note", read(self.out)[0])

    def test_sqlite_query(self):
        db = self.d / "data.sqlite"
        con = sqlite3.connect(db)
        con.execute(f"CREATE TABLE v ({', '.join(HEADER)})")
        con.executemany(f"INSERT INTO v VALUES ({', '.join('?' * len(HEADER))})", ROWS)
        con.commit()
        con.close()
        q = self.d / "q.sql"
        q.write_text(f"SELECT {', '.join(HEADER)} FROM v", encoding="utf-8")
        code, text = run(["--config", str(self.cfg_path), "--db", str(db), "--query", str(q),
                          "--out", str(self.out), "--policy", str(self.policy_path),
                          "--source-env", "prod", "--target-env", "partner"])
        self.assertEqual(code, 0, text)
        self.assertEqual(len(read(self.out)), 12)


class SuppressionTests(unittest.TestCase):
    def test_complementary_one_dimension(self):
        header = ["g", "label", "n"]
        rows = [["X", "a", "3"], ["X", "b", "40"], ["X", "c", "50"], ["X", "Total", "93"]]
        hidden, _ = se.suppress(header, rows, {"k": 11, "count_columns": ["n"],
                                               "group_totals": {"group_by": ["g"], "label_column": "label"}})
        self.assertEqual(hidden[(0, "n")], "primary")
        self.assertEqual(hidden[(1, "n")], "complementary", "smallest shown detail is hidden too")
        self.assertNotIn((3, "n"), hidden)

    def test_single_detail_hides_total(self):
        header = ["g", "label", "n"]
        rows = [["X", "a", "4"], ["X", "Total", "4"]]
        hidden, _ = se.suppress(header, rows, {"k": 11, "count_columns": ["n"],
                                               "group_totals": {"group_by": ["g"], "label_column": "label"}})
        self.assertIn((1, "n"), hidden)

    def test_row_totals(self):
        header = ["n_a", "n_b", "n_c", "n_total"]
        rows = [["5", "30", "40", "75"], ["20", "30", "40", "90"]]
        hidden, _ = se.suppress(header, rows, {"k": 11, "count_columns": header,
                                               "row_totals": {"total_column": "n_total",
                                                              "parts": ["n_a", "n_b", "n_c"]}})
        self.assertEqual(set(hidden), {(0, "n_a"), (0, "n_b")})

    def test_zero_not_suppressed_by_default(self):
        hidden, _ = se.suppress(["n"], [["0"], ["2"]], {"k": 5, "count_columns": ["n"]})
        self.assertEqual(set(hidden), {(1, "n")})
        hidden, _ = se.suppress(["n"], [["0"]], {"k": 5, "count_columns": ["n"], "suppress_zero": True})
        self.assertEqual(set(hidden), {(0, "n")})

    def test_non_numeric_count_is_bad_input(self):
        with self.assertRaises(se.ConfigError):
            se.suppress(["n"], [["many"]], {"k": 5, "count_columns": ["n"]})


class RefusalTests(Base):
    def assertRefused(self, code, text, phrase):
        self.assertEqual(code, 1, text)
        self.assertIn(phrase, text)
        self.assertFalse(self.out.exists())
        self.assertFalse((self.d / "share.csv.manifest.json").exists())

    def test_column_outside_allowlist(self):
        self.write_input([r + ["x"] for r in ROWS], HEADER + ["secret_col"])
        code, text = run(self.args())
        self.assertRefused(code, text, "column secret_col is not allowed")

    def test_classified_without_release_rule(self):
        classes = self.write_classes([("c.s.v", "contact_email", "person_identifier", None),
                                      ("c.s.v", "region", "person_attribute", None)])
        code, text = run(self.args(*classes))
        self.assertRefused(code, text, "column region (person_attribute) has no release rule for class "
                                       "person_attribute")

    def test_row_cap(self):
        self.cfg["max_rows"] = 5
        self.save()
        code, text = run(self.args())
        self.assertRefused(code, text, "exceeds max_rows 5")

    def test_min_group_size_fail_mode(self):
        self.cfg["min_group_size"]["action"] = "fail"
        self.save()
        code, text = run(self.args())
        self.assertRefused(code, text, "group(s) smaller than 5")

    def test_failure_leaves_previous_output_untouched(self):
        self.out.write_text("previous", encoding="utf-8")
        self.cfg["max_rows"] = 1
        self.save()
        code, _ = run(self.args())
        self.assertEqual(code, 1)
        self.assertEqual(self.out.read_text(encoding="utf-8"), "previous")

    def test_missing_key_fails_closed(self):
        os.environ.pop(KEY_ENV)
        code, text = run(self.args())
        self.assertEqual(code, 2)
        self.assertIn(KEY_ENV, text)
        self.assertFalse(self.out.exists())

    def test_no_allowlist_is_bad_config(self):
        del self.cfg["allowed_columns"]
        self.save()
        self.assertEqual(run(self.args())[0], 2)

    def test_unknown_action_is_bad_config(self):
        self.cfg["column_actions"]["member_ref"] = "scramble"
        self.save()
        self.assertEqual(run(self.args())[0], 2)


class PolicyTests(Base):
    """Classes resolve through the client policy for destination `release`."""

    def test_release_rules_apply(self):
        classes = self.write_classes([("c.s.v", "contact_email", "person_identifier", None),
                                      ("c.s.v", "member_ref", "member_number", None),
                                      ("c.s.v", "region", "", None)])
        self.cfg["column_actions"].pop("member_ref")
        self.save()
        code, text = run(self.args(*classes))
        self.assertEqual(code, 0, text)
        rows = read(self.out)
        self.assertRegex(rows[0]["contact_email"], r"^PERSON_IDENTIFIER_[0-9a-f]{12}$")  # release hmac, not dev_copy null
        self.assertEqual(rows[0]["member_ref"], "******01")
        self.assertEqual(rows[0]["region"], "East", "a column nothing classified is kept")
        m = self.manifest()
        self.assertEqual(m["actions"]["member_ref"], {"action": "mask", "keep_last": 2})
        self.assertEqual(m["sources"]["contact_email"], "class:person_identifier")

    def test_classes_match_columns_whatever_the_case(self):
        # C1: the classes file and config `classified` name the columns in another case than the input
        self.cfg["classified"] = {}
        self.save()
        classes = self.write_classes([("c.s.v", "CONTACT_EMAIL", "person_identifier", None)])
        code, text = run(self.args(*classes))
        self.assertEqual(code, 0, text)
        self.assertNotIn("a@example.com", self.out.read_text(encoding="utf-8"))
        self.cfg["classified"] = {"Contact_Email": ["person_identifier"]}
        self.save()
        code, text = run(self.args())
        self.assertEqual(code, 0, text)
        self.assertNotIn("a@example.com", self.out.read_text(encoding="utf-8"))

    def test_superseded_row_applies_its_override(self):
        keep = {"destination": "release", "action": "keep", "reason": "a shared mailbox, not a person",
                "decision": DECISION}
        classes = self.write_classes([("c.s.v", "contact_email", "person_identifier", [keep])])
        code, text = run(self.args(*classes))
        self.assertEqual(code, 0, text)
        self.assertEqual(read(self.out)[0]["contact_email"], "a@example.com")
        self.assertEqual(self.manifest()["sources"]["contact_email"], "override:privacy-officer")
        # an override for another destination leaves the release rule in force
        classes = self.write_classes([("c.s.v", "contact_email", "person_identifier",
                                       [dict(keep, destination="dev_copy")])])
        code, text = run(self.args(*classes))
        self.assertEqual(code, 0, text)
        self.assertTrue(read(self.out)[0]["contact_email"].startswith("PERSON_IDENTIFIER_"))

    def test_fake_and_date_shift_refused(self):
        for action in ({"action": "fake", "kind": "email"}, {"action": "date_shift", "key_column": "region"}):
            with self.subTest(action=action["action"]):
                self.rules["person_identifier"]["release"] = action
                self.save_policy()
                code, text = run(self.args())
                self.assertEqual(code, 2, text)
                self.assertIn("column contact_email", text)
                self.assertIn("person_identifier", text)
                self.assertIn(f"safe-extract does not support action {action['action']}", text)
                self.assertFalse(self.out.exists())
        self.rules = json.loads(json.dumps(RULES))
        self.save_policy()
        self.cfg["column_actions"]["member_ref"] = {"action": "fake"}
        self.save()
        code, text = run(self.args())
        self.assertEqual(code, 2, text)
        self.assertIn("safe-extract does not support action fake", text)

    def unclassified_plan(self, rule, member_ref=None):
        doc = dict(policy_doc(self.rules), unclassified={"release": rule})
        cfg = dict(self.cfg, column_actions={"member_ref": member_ref} if member_ref else {})
        plan, _, _, _ = se.plan_columns(HEADER, cfg, None, parse_policy(doc))
        return plan

    def test_unclassified_rule_applies_to_columns_nothing_classified(self):
        plan = self.unclassified_plan("drop")
        self.assertEqual((plan["region"].action, plan["region"].source), ({"action": "drop"}, "unclassified"))
        self.assertEqual(plan["contact_email"].source, "class:person_identifier")   # config `classified`
        plan = self.unclassified_plan("keep")
        self.assertEqual((plan["region"].action, plan["region"].source), ({"action": "keep"}, "unclassified"))

    def test_config_action_and_unclassified_rule_stricter_wins(self):
        plan = self.unclassified_plan("redact", member_ref={"action": "mask", "keep_last": 4})
        self.assertEqual((plan["member_ref"].action, plan["member_ref"].source), ({"action": "redact"}, "unclassified"))
        plan = self.unclassified_plan({"action": "generalize", "how": "prefix", "n": 2},
                                      member_ref={"action": "mask", "keep_last": 4})
        self.assertEqual((plan["member_ref"].action, plan["member_ref"].source),
                         ({"action": "mask", "keep_last": 4}, "config:column_actions"))
        with self.assertRaisesRegex(se.ConfigError, "equally strict"):
            self.unclassified_plan({"action": "mask", "keep_last": 2}, member_ref={"action": "mask", "keep_last": 4})

    def test_unclassified_rule_safe_extract_cannot_apply_is_exit_2(self):
        self.policy_path.write_text(json.dumps(dict(policy_doc(self.rules), unclassified={"release": "fake"})),
                                    encoding="utf-8")
        code, text = run(self.args())
        self.assertEqual(code, 2, text)
        self.assertIn("unclassified", text)
        self.assertIn("safe-extract does not support action fake", text)
        self.assertFalse(self.out.exists())

    def test_manifest_records_policy(self):
        code, text = run(self.args())
        self.assertEqual(code, 0, text)
        m = self.manifest()
        self.assertEqual(m["kind"], "redaction-manifest")
        self.assertEqual(m["tool"], "safe-extract")
        self.assertEqual(m["destination"], "release")
        self.assertEqual(m["policy"], {"version": "se.1", "sha256": parse_policy(policy_doc(self.rules)).sha256})
        self.assertEqual(m["flow"], {"source_env": "prod", "target_env": "partner"})
        self.assertEqual(len(m["outputs"]), 1)
        self.assertEqual(m["outputs"][0]["sha256"], hashlib.sha256(self.out.read_bytes()).hexdigest())
        self.assertEqual(m["inputs"][0]["sha256"], hashlib.sha256(self.input.read_bytes()).hexdigest())
        self.assertEqual(len(m["key_fingerprint"]), 12)

    def test_classified_under_other_policy_refuses(self):
        stale = policy_doc(self.rules, version="se.0")
        classes = self.write_classes([("c.s.v", "contact_email", "person_identifier", None)], classified_under=stale)
        code, text = run(self.args(*classes))
        self.assertEqual(code, 2, text)
        self.assertIn(parse_policy(stale).sha256, text)
        self.assertIn(parse_policy(policy_doc(self.rules)).sha256, text)
        self.assertFalse(self.out.exists())

    def test_unknown_class_exits_2(self):
        classes = self.write_classes([("c.s.v", "region", "unheard_of", None)])
        code, text = run(self.args(*classes))
        self.assertEqual(code, 2, text)
        self.assertIn("unknown class 'unheard_of'", text)

    def test_same_column_under_two_objects_must_agree(self):
        rows = [("c.s.v", "member_ref", "member_number", None), ("c.s.other", "member_ref", "person_identifier", None)]
        classes = self.write_classes(rows)
        self.cfg["column_actions"].pop("member_ref")
        self.save()
        code, text = run(self.args(*classes))
        self.assertEqual(code, 2, text)
        self.assertIn("c.s.v", text)
        self.assertIn("c.s.other", text)
        self.assertIn("classes_object", text)
        self.cfg["classes_object"] = "v"
        self.save()
        code, text = run(self.args(*classes))
        self.assertEqual(code, 0, text)
        self.assertEqual(read(self.out)[0]["member_ref"], "******01")

    def test_classified_column_takes_no_config_action(self):
        classes = self.write_classes([("c.s.v", "member_ref", "member_number", None)])
        code, text = run(self.args(*classes))     # the example config also gives member_ref an action
        self.assertEqual(code, 2, text)
        self.assertIn("column_actions.member_ref", text)
        self.assertIn("overrides", text)

    def test_old_string_actions_exit_2_naming_the_new_key(self):
        for old, phrase in (("mask:4", '"keep_last": 4'), ("generalize:year", '"how": "year"'),
                            ("preserve:4", '"keep_last": 4'), ("generalize:prefix:3", '"n": 3')):
            with self.subTest(old=old):
                self.cfg["column_actions"]["member_ref"] = old
                self.save()
                code, text = run(self.args())
                self.assertEqual(code, 2, text)
                self.assertIn("column_actions.member_ref", text)
                self.assertIn(phrase, text)

    def test_tokens_unchanged_from_before_the_move(self):
        # Goldens recorded from safe-extract at 8701da7 (old _tokenizer.py, config `classified`
        # listed before the column_classes.csv classes, so the token label is PERSON_IDENTIFIER).
        self.write_input([["East", "A", "40", "1.0", "a@example.com", "M-000101"]])
        self.cfg.update(min_group_size=None, suppression=None,
                        classified={"contact_email": ["person_identifier"]})
        self.cfg["column_actions"]["member_ref"] = {"action": "preserve", "keep_last": 4}
        self.save()
        self.rules["contact"] = {"release": "hmac"}
        self.save_policy()
        classes = self.write_classes([("c.s.v", "contact_email", "contact", None)])
        code, text = run(self.args(*classes))
        self.assertEqual(code, 0, text)
        row = read(self.out)[0]
        self.assertEqual(row["contact_email"], "PERSON_IDENTIFIER_a69eea7d1c22")
        self.assertEqual(row["member_ref"], "M-930101")

    def test_flow_envs_are_required(self):
        for drop in ("--source-env", "--target-env"):
            with self.subTest(missing=drop):
                argv = self.args()
                i = argv.index(drop)
                del argv[i:i + 2]
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                    se.main(argv)
                self.assertEqual(cm.exception.code, 2)
        self.assertFalse(self.out.exists())

    def test_documented_entrypoints_parse(self):
        manifest = json.loads((HERE / "module.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["entrypoints"])
        for name, line in manifest["entrypoints"].items():
            argv = shlex.split(line)
            self.assertEqual(argv[1], "safe_extract.py")
            with self.subTest(entrypoint=name), contextlib.redirect_stderr(io.StringIO()):
                se.build_parser().parse_args(argv[2:])

    def test_policy_is_required(self):
        argv = [a for a in self.args() if a not in ("--policy", str(self.policy_path))]
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            se.main(argv)
        self.assertEqual(cm.exception.code, 2)


class RegistryTests(Base):
    def registry(self, status="certified", runnable=True):
        reg = {"reports": [{"id": "RPT-900", "status": status, "runnable": runnable,
                            "blocked_reason": "awaiting sign-off",
                            "columns": [{"name": c, "type": "STRING"} for c in HEADER]}]}
        p = self.d / "reports.json"
        p.write_text(json.dumps(reg), encoding="utf-8")
        return p

    def test_registry_allowlist(self):
        del self.cfg["allowed_columns"]
        self.save()
        code, text = run(self.args("--registry", str(self.registry()), "--report", "RPT-900"))
        self.assertEqual(code, 0, text)
        m = json.loads((self.d / "share.csv.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["allowlist"]["report"], "RPT-900")

    def test_registry_rejects_unlisted_column(self):
        self.write_input([r + ["x"] for r in ROWS], HEADER + ["extra"])
        code, text = run(self.args("--registry", str(self.registry()), "--report", "RPT-900"))
        self.assertEqual(code, 1)
        self.assertIn("column extra is not allowed", text)

    def test_blocked_report_refused(self):
        code, text = run(self.args("--registry", str(self.registry("blocked", False)), "--report", "RPT-900"))
        self.assertEqual(code, 1)
        self.assertIn("awaiting sign-off", text)
        self.assertFalse(self.out.exists())

    def test_unknown_report_is_bad_input(self):
        self.assertEqual(run(self.args("--registry", str(self.registry()), "--report", "RPT-404"))[0], 2)


if __name__ == "__main__":
    unittest.main()
