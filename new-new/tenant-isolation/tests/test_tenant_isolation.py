"""Offline tests for tenant_isolation.py: spec validation, every vendor generator, and audit."""
from __future__ import annotations

import copy
import csv
import io
import json
import re
import shlex
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import tenant_isolation as ti  # noqa: E402

EXAMPLE = json.loads((HERE / "tenant-isolation.example.json").read_text(encoding="utf-8"))


def spec(**overrides):
    raw = copy.deepcopy(EXAMPLE)
    raw.update(overrides)
    return ti.normalize(raw)


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ti.main(argv)
    return code, out.getvalue(), err.getvalue()


def table_block(sql: str, name: str) -> str:
    """The postgres section for one table, from its header comment to the next one."""
    start = sql.index(f"-- {name}  (tenant key:")
    nxt = sql.find("\n-- app.", start + 10)
    end = sql.find("-- Verify after applying", start)
    return sql[start:(nxt if 0 < nxt < end else end)]


class SpecValidation(unittest.TestCase):
    def test_example_is_valid(self):
        s = spec()
        self.assertEqual(s["tenants"], ["tenant_a", "tenant_b"])
        self.assertEqual([t["name"] for t in s["tables"]], ["app.orders", "app.invoices"])
        self.assertEqual(s["unmask_roles"], ["app_data_owner"])

    def test_rejects_injection_in_identifiers(self):
        bad = [
            {"tenants": ["tenant_a'; DROP TABLE x; --"]},
            {"tenants": ["Tenant-A"]},
            {"tables": [{"name": "app.orders; DROP", "tenant_key": "tenant_id"}]},
            {"tables": [{"name": "app.orders", "tenant_key": "tenant id"}]},
            {"session_key": "app.tenant_id') OR true --"},
            {"app": "1app"},
        ]
        for override in bad:
            with self.subTest(override=override), self.assertRaises(ti.SpecError):
                spec(**override)

    def test_rejects_bad_models(self):
        cases = [
            {"tenants": []},
            {"tenants": ["tenant_a", "tenant_a"]},
            {"tables": []},
            {"tenant_key_type": "varchar"},
            {"tables": [{"name": "app.t", "tenant_key": "tenant_id", "columns": ["id", "tenant_id"],
                         "masks": [{"column": "tenant_id", "action": "redact"}]}]},
            {"tables": [{"name": "app.t", "tenant_key": "tenant_id",
                         "masks": [{"column": "email", "action": "redact"}]}]},
            {"tables": [{"name": "app.t", "tenant_key": "tenant_id", "columns": ["id"]}]},
            {"tables": [{"name": "app.t", "tenant_key": "tenant_id", "columns": ["id", "tenant_id", "e"],
                         "masks": [{"column": "e", "action": "scramble"}]}]},
            {"tables": [{"name": "app.t", "tenant_key": "tenant_id", "columns": ["id", "tenant_id", "e"],
                         "masks": [{"column": "e"}]}]},
            {"break_glass": {"max_minutes": 0}},
        ]
        for override in cases:
            with self.subTest(override=override), self.assertRaises(ti.SpecError):
                spec(**override)

    def test_cli_bad_spec_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.json"
            p.write_text(json.dumps({"tenants": ["x;y"], "tables": []}), encoding="utf-8")
            code, _, err = run(["generate", "--spec", str(p)])
            self.assertEqual(code, 2)
            self.assertIn("tenant id", err)
            p.write_text("{not json", encoding="utf-8")
            self.assertEqual(run(["generate", "--spec", str(p)])[0], 2)


def masked(column, action, **extra):
    return [{"name": "app.t", "tenant_key": "tenant_id", "columns": ["id", "tenant_id", column],
             "masks": [dict({"column": column, "action": action}, **extra)]}]


class MaskActions(unittest.TestCase):
    def write_spec(self, d, tables):
        raw = copy.deepcopy(EXAMPLE)
        raw["tables"] = tables
        p = Path(d) / "spec.json"
        p.write_text(json.dumps(raw), encoding="utf-8")
        return p

    def test_last4_kind_is_exit_2_with_new_shape(self):
        expected = {"last4": '{"action": "mask", "keep_last": 4}',
                    "email": '{"action": "mask", "keep_domain": true}',
                    "redact": '"action"', "null": '"action"'}
        with tempfile.TemporaryDirectory() as d:
            for kind, names in expected.items():
                with self.subTest(kind=kind):
                    p = self.write_spec(d, [{"name": "app.t", "tenant_key": "tenant_id",
                                             "columns": ["id", "tenant_id", "c"],
                                             "masks": [{"column": "c", "mask": kind}]}])
                    code, out, err = run(["generate", "--spec", str(p)])
                    self.assertEqual(code, 2)
                    self.assertEqual(out, "")
                    self.assertIn(names, err)

    def test_mask_keep_last_4_renders_like_last4(self):
        # R37: the old last4 form, made fail-closed: a value of 4 characters or fewer is all stars
        sql = ti.generate(spec(tables=masked("card_number", {"action": "mask", "keep_last": 4}, unmask_roles=[])),
                          "postgres")
        self.assertIn("  CASE WHEN length(card_number::text) > 4 THEN '****' || right(card_number::text, 4) ELSE '****' END AS card_number", sql)

    def test_every_vendor_renders_exactly_the_supported_shapes(self):
        for vendor in ti.VENDORS:
            with self.subTest(vendor=vendor):
                self.assertEqual(set(ti.load_generator(vendor).MASK), set(ti.RENDERED))

    def test_mask_expressions(self):
        cases = {"redact": ("redact", "'****'"), "null": ("null", "NULL"),
                 "last4": ({"action": "mask", "keep_last": 4}, "CASE WHEN length(c::text) > 4 THEN '****' || right(c::text, 4) ELSE '****' END"),
                 "email": ({"action": "mask", "keep_domain": True}, "CASE WHEN strpos(c::text, '@') > 0 THEN '****@' || reverse(split_part(reverse(c::text), '@', 1)) ELSE '****' END")}
        for old, (action, expr) in cases.items():
            with self.subTest(old=old):
                sql = ti.generate(spec(tables=masked("c", action, unmask_roles=[])), "postgres")
                self.assertIn(f"  {expr} AS c\n", sql)
        sqlserver = ti.generate(spec(tables=masked("c", {"action": "mask", "keep_last": 4})), "sqlserver")
        self.assertIn("ADD MASKED WITH (FUNCTION = 'partial(0,\"****\",4)')", sqlserver)

    def test_drop_renders_as_null(self):
        # R39: a column cannot be dropped from a tenant table; drop renders as NULL, the closest mask
        s = spec(tables=masked("c", "drop", unmask_roles=[]))
        self.assertEqual(s["tables"][0]["masks"][0]["action"], {"action": "null"})
        self.assertIn("  NULL AS c\n", ti.generate(s, "postgres"))

    def test_masks_fail_closed_on_short_empty_null_and_multi_at_values(self):
        # R37: the postgres expressions, run in SQLite with the postgres functions they call shimmed
        # in Python (right, strpos, split_part, reverse; `::text` dropped). Short, empty and NULL
        # values give '****'; an address keeps only what follows its LAST @.
        con = sqlite3.connect(":memory:")
        con.create_function("right", 2, lambda v, n: None if v is None else (v[-n:] if n else ""))
        con.create_function("strpos", 2, lambda v, x: None if v is None else v.find(x) + 1)
        con.create_function("split_part", 3, lambda v, d, i: None if v is None else (v.split(d) + [""] * i)[i - 1])
        con.create_function("reverse", 1, lambda v: None if v is None else v[::-1])
        pg = ti.load_generator("postgres").MASK

        def run_mask(key, value):
            expr = pg[key].format(col="c").replace("::text", "")
            return con.execute(f"SELECT {expr} FROM (SELECT ? AS c)", (value,)).fetchone()[0]

        last4, domain = ("mask", 4, None), ("mask", None, True)
        cases = [(last4, "4111111111111111", "****1111"), (last4, "abcde", "****bcde"), (last4, "abcd", "****"),
                 (last4, "abc", "****"), (last4, "", "****"), (last4, None, "****"),
                 (domain, "a.person@example.com", "****@example.com"), (domain, "a@b@example.org", "****@example.org"),
                 (domain, "no-at-sign", "****"), (domain, "", "****"), (domain, None, "****"),
                 (domain, "trailing@", "****@")]
        for key, value, want in cases:
            with self.subTest(key=key, value=value):
                self.assertEqual(run_mask(key, value), want)
        con.close()

    def test_every_sql_vendor_guards_short_values_and_masks_to_the_last_at(self):
        want = {
            "snowflake": ("CASE WHEN LENGTH(val) > 4 THEN '****' || RIGHT(val, 4) ELSE '****' END",
                          "CASE WHEN POSITION('@', val) > 0 THEN '****@' || REVERSE(SPLIT_PART(REVERSE(val), '@', 1)) "
                          "ELSE '****' END"),
            "databricks": ("CASE WHEN length(val) > 4 THEN concat('****', right(val, 4)) ELSE '****' END",
                           "CASE WHEN instr(val, '@') > 0 THEN concat('****@', substring_index(val, '@', -1)) "
                           "ELSE '****' END"),
            "redshift": ("(CASE WHEN LENGTH(val) > 4 THEN '****' || RIGHT(val, 4) ELSE '****' END)::VARCHAR(256)",
                         "(CASE WHEN STRPOS(val, '@') > 0 THEN '****@' || REVERSE(SPLIT_PART(REVERSE(val), '@', 1)) "
                         "ELSE '****' END)::VARCHAR(256)"),
        }
        for vendor, (last4, domain) in want.items():
            with self.subTest(vendor=vendor):
                mask = ti.load_generator(vendor).MASK
                self.assertEqual((mask[("mask", 4, None)], mask[("mask", None, True)]), (last4, domain))
        self.assertIn("CASE WHEN instr(c, '@') > 0 THEN concat('****@', substring_index(c, '@', -1))",
                      ti.generate(spec(tables=masked("c", {"action": "mask", "keep_domain": True})), "databricks"))

    def test_keep_is_no_mask(self):
        s = spec(tables=masked("c", "keep"))
        self.assertEqual(s["tables"][0]["masks"], [])
        self.assertNotIn("app_view_owner", ti.generate(s, "postgres"))

    def test_unsupported_or_unrenderable_action_is_exit_2(self):
        bad = [{"action": "hmac"}, {"action": "redact", "scope": "detected"},
               {"action": "redact", "text": "[gone]"}, {"action": "mask"}, {"action": "mask", "keep_last": 2},
               {"action": "mask", "keep_last": 4, "keep_domain": True}]
        with tempfile.TemporaryDirectory() as d:
            for action in bad:
                with self.subTest(action=action):
                    code, out, err = run(["generate", "--spec", str(self.write_spec(d, masked("c", action)))])
                    self.assertEqual(code, 2, err)
                    self.assertEqual(out, "")


DECISION = {"by": "privacy-officer", "justification": "fixture policy for the tenant tests", "covers": ["tests"]}


def policy_doc(version="test.1", **rules):
    return {"version": version, "classes": {
        name: {"severity": "high", "decision": DECISION, "rules": r} for name, r in rules.items()}}


POLICY = policy_doc(person_identifier={"release": {"action": "mask", "keep_domain": True}, "dev_copy": "hmac"},
                    financial={"release": {"action": "mask", "keep_last": 4}},
                    contact={"release": "keep"},
                    secret={"release": "null"},
                    internal={"dev_copy": "null"},             # no release rule: a gap
                    hashed={"release": "hmac"},
                    dropped={"release": "drop"})
CSV_FIELDS = ["object", "column", "data_classes", "extends", "overrides", "severity", "matched_on",
              "gated", "gate", "finding", "definition", "policy_version", "policy_sha256"]


def write_classes(path, rows, policy):
    """A column_classes.csv as column-classify writes it. rows: (object, column, classes)."""
    parsed = ti.parse_policy(policy)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        for obj, column, classes in rows:
            w.writerow({"object": obj, "column": column, "data_classes": ";".join(classes),
                        "extends": "", "overrides": "", "severity": "high" if classes else "",
                        "matched_on": f"name:{column}" if classes else "", "gated": "false", "gate": "",
                        "finding": "unmasked" if classes else "", "definition": "",
                        "policy_version": parsed.version, "policy_sha256": parsed.sha256})


ORDERS_CLASSES = [("app.orders", "customer_email", ["person_identifier"]),
                  ("app.orders", "card_number", ["financial"]),
                  ("app.orders", "amount", ["contact"]),
                  ("app.orders", "order_id", []),
                  ("app.currency_rates", "rate", ["secret"])]       # not a tenant table: not this tool's


class DerivedMasks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        raw = copy.deepcopy(EXAMPLE)
        for t in raw["tables"]:
            t.pop("masks", None)
        self.spec = self.d / "spec.json"
        self.spec.write_text(json.dumps(raw), encoding="utf-8")
        self.policy = self.d / "policy.json"
        self.policy.write_text(json.dumps(POLICY), encoding="utf-8")
        self.classes = self.d / "column_classes.csv"
        write_classes(self.classes, ORDERS_CLASSES, POLICY)

    def tearDown(self):
        self.tmp.cleanup()

    def generate(self, *extra, policy=True):
        return run(["generate", "--spec", str(self.spec), "--classes", str(self.classes),
                    *(["--policy", str(self.policy)] if policy else []), *extra])

    def test_generate_derives_masks_from_classes(self):
        code, sql, err = self.generate()
        self.assertEqual(code, 0, err)
        block = table_block(sql, "app.orders")
        self.assertIn("ELSE CASE WHEN strpos(customer_email::text, '@') > 0 THEN '****@' || reverse(split_part(reverse(customer_email::text), '@', 1)) ELSE '****' END END AS customer_email", block)
        self.assertIn("ELSE CASE WHEN length(card_number::text) > 4 THEN '****' || right(card_number::text, 4) ELSE '****' END END AS card_number", block)
        self.assertIn("  amount,\n", block)                       # release keep: not masked
        self.assertIn("GRANT SELECT (order_id, tenant_id, amount, created_at) ON app.orders TO", block)
        self.assertNotIn(" rate", sql)

    def test_derived_masks_match_the_hand_written_example(self):
        # the example's two masks, derived from classes instead, give the same SQL (unmask roles aside)
        raw = copy.deepcopy(EXAMPLE)
        raw["tables"][0]["masks"][1].pop("unmask_roles")
        by_hand = ti.normalize(raw)
        derived = ti.normalize({k: v for k, v in raw.items()} | {"tables": [
            {k: v for k, v in t.items() if k != "masks"} for t in raw["tables"]]})
        gaps = ti.derive_masks(derived, ti.column_classify.load_classes(self.classes), ti.load_policy(self.policy))
        self.assertEqual(gaps, [])
        for vendor in ti.VENDORS:
            with self.subTest(vendor=vendor):
                self.assertEqual(ti.generate(derived, vendor), ti.generate(by_hand, vendor))

    def test_classes_without_policy_is_exit_2(self):
        code, out, err = self.generate(policy=False)
        self.assertEqual(code, 2)
        self.assertIn("--policy", err)
        self.assertEqual(out, "")

    def test_classified_under_other_policy_is_exit_2(self):
        newer = policy_doc("test.2", **{k: v["rules"] for k, v in POLICY["classes"].items()})
        write_classes(self.classes, ORDERS_CLASSES, newer)
        code, out, err = self.generate()
        self.assertEqual(code, 2)
        self.assertIn(ti.parse_policy(newer).sha256, err)
        self.assertIn(ti.parse_policy(POLICY).sha256, err)

    def test_unknown_class_is_exit_2(self):
        write_classes(self.classes, [("app.orders", "amount", ["made_up"])], POLICY)
        code, out, err = self.generate()
        self.assertEqual(code, 2)
        self.assertIn("made_up", err)

    def test_class_without_a_release_rule_is_a_gap(self):
        write_classes(self.classes, [("app.orders", "amount", ["internal"])], POLICY)
        out_file = self.d / "out.sql"
        code, out, err = self.generate("--out", str(out_file))
        self.assertEqual(code, 1, err)
        self.assertIn("amount: drop from fail_closed:internal; gaps: internal", out)
        self.assertFalse(out_file.exists())

    def test_action_tenant_isolation_cannot_apply_is_exit_2(self):
        write_classes(self.classes, [("app.orders", "amount", ["hashed"])], POLICY)
        code, out, err = self.generate()
        self.assertEqual(code, 2)
        self.assertIn("does not support action hmac", err)

    def test_a_derived_mask_never_loosens_the_spec(self):
        raw = json.loads(self.spec.read_text(encoding="utf-8"))
        raw["tables"][0]["masks"] = [{"column": "card_number", "action": "null"},
                                     {"column": "customer_email", "action": "keep"}]
        self.spec.write_text(json.dumps(raw), encoding="utf-8")
        code, sql, err = self.generate()
        self.assertEqual(code, 0, err)
        block = table_block(sql, "app.orders")
        self.assertIn("ELSE NULL END AS card_number", block)                  # spec null beats class mask
        self.assertIn("strpos(customer_email::text, '@')", block)            # class mask beats spec keep

    def test_a_tie_between_spec_and_class_masks_is_exit_2(self):
        # R36: keep_last and keep_domain share a rank; neither may silently win (each direction leaks)
        for spec_action, cls in [({"action": "mask", "keep_last": 4}, "person_identifier"),
                                 ({"action": "mask", "keep_domain": True}, "financial")]:
            with self.subTest(spec=spec_action, cls=cls):
                raw = json.loads(self.spec.read_text(encoding="utf-8"))
                raw["tables"][0]["masks"] = [{"column": "customer_email", "action": spec_action}]
                self.spec.write_text(json.dumps(raw), encoding="utf-8")
                write_classes(self.classes, [("app.orders", "customer_email", [cls])], POLICY)
                code, out, err = self.generate()
                self.assertEqual(code, 2, err)
                self.assertEqual(out, "")
                self.assertIn('"keep_last": 4', err)
                self.assertIn('"keep_domain": true', err)

    def test_a_class_drop_rule_renders_as_null(self):
        write_classes(self.classes, [("app.orders", "amount", ["dropped"])], POLICY)
        code, sql, err = self.generate()
        self.assertEqual(code, 0, err)
        self.assertIn("ELSE NULL END AS amount", table_block(sql, "app.orders"))

    # the tenant keys carry a class that releases them: a masked tenant key is refused (exit 2)
    KEYS = [("app.orders", "tenant_id", ["contact"]), ("app.invoices", "tenant_id", ["contact"])]

    def unclassified_policy(self, rule, rows=None):
        doc = dict(POLICY, unclassified={"release": rule})
        self.policy.write_text(json.dumps(doc), encoding="utf-8")
        write_classes(self.classes, ORDERS_CLASSES + self.KEYS if rows is None else rows, doc)

    def test_unclassified_release_drop_renders_as_null(self):
        self.unclassified_policy("drop")
        code, sql, err = self.generate()
        self.assertEqual(code, 0, err)
        self.assertIn("ELSE NULL END AS order_id", table_block(sql, "app.orders"))

    def test_uncatalogued_column_takes_the_unclassified_rule(self):
        # created_at and every app.invoices column but its key have no row in the classes file
        self.unclassified_policy("drop")
        code, sql, err = self.generate()
        self.assertEqual(code, 0, err)
        self.assertIn("ELSE NULL END AS created_at", table_block(sql, "app.orders"))
        self.assertIn("ELSE NULL END AS total", table_block(sql, "app.invoices"))
        # without the field they are kept, as before
        self.policy.write_text(json.dumps(POLICY), encoding="utf-8")
        write_classes(self.classes, ORDERS_CLASSES + self.KEYS, POLICY)
        code, sql, err = self.generate()
        self.assertEqual(code, 0, err)
        self.assertIn("  created_at\n", table_block(sql, "app.orders"))
        self.assertNotIn("AS total", table_block(sql, "app.invoices"))

    def test_uncatalogued_tenant_key_under_an_unclassified_rule_is_exit_2(self):
        self.unclassified_policy("drop", rows=ORDERS_CLASSES)
        code, out, err = self.generate()
        self.assertEqual(code, 2, err)
        self.assertIn("tenant key tenant_id cannot be masked", err)
        # M8 X2: the message names the rule that masked it and how to keep it
        self.assertIn("unclassified release rule", err)
        self.assertIn("override", err)

    def test_table_without_columns_under_an_unclassified_rule_is_exit_2(self):
        raw = json.loads(self.spec.read_text(encoding="utf-8"))
        raw["tables"][1].pop("columns")
        self.spec.write_text(json.dumps(raw), encoding="utf-8")
        self.unclassified_policy("drop")
        code, out, err = self.generate()
        self.assertEqual(code, 2, err)
        self.assertIn("app.invoices", err)
        self.assertIn('{"action": "drop"}', err)

    def test_unclassified_rule_the_engines_cannot_apply_is_exit_2_naming_it(self):
        for rule, named in (("hmac", "hmac"), ({"action": "mask", "keep_last": 2}, '"keep_last": 2')):
            with self.subTest(rule=rule):
                self.unclassified_policy(rule)
                code, out, err = self.generate()
                self.assertEqual(code, 2, err)
                self.assertEqual(out, "")
                self.assertIn(named, err)
                self.assertIn("order_id", err)

    def test_classified_column_missing_from_the_columns_list_is_exit_2(self):
        write_classes(self.classes, [("app.orders", "ssn", ["secret"])], POLICY)
        code, _, err = self.generate()
        self.assertEqual(code, 2)
        self.assertIn("ssn", err)

    def test_two_objects_resolving_differently_is_exit_2_whatever_the_row_order(self):
        rows = [("app.orders", "amount", ["secret"]), ("db.app.orders", "amount", ["financial"])]
        for order in (rows, rows[::-1]):
            with self.subTest(first=order[0][0]):
                write_classes(self.classes, order, POLICY)
                code, _, err = self.generate()
                self.assertEqual(code, 2)
                self.assertIn("app.orders", err)
                self.assertIn("db.app.orders", err)


class Wiring(unittest.TestCase):
    def test_mask_kinds_are_gone(self):
        self.assertFalse(hasattr(ti, "MASK_KINDS"))
        self.assertEqual(ti.TENANT_ISOLATION_SUPPORTS, {"keep", "null", "redact", "mask"})

    def test_documented_entrypoints_parse(self):
        manifest = json.loads((HERE / "module.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["entrypoints"])
        for name, line in manifest["entrypoints"].items():
            argv = shlex.split(line)
            self.assertEqual(argv[1], "tenant_isolation.py")
            with self.subTest(entrypoint=name), redirect_stderr(io.StringIO()):
                ti.build_parser().parse_args(argv[2:])

    def test_depends_on_the_masking_layer(self):
        manifest = json.loads((HERE / "module.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["depends_on"], ["column-classify", "data-classes", "column-actions"])


class PostgresGenerator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = spec()
        cls.sql = ti.generate(cls.spec, "postgres")

    def test_deterministic(self):
        self.assertEqual(self.sql, ti.generate(spec(), "postgres"))

    def test_every_table_enabled_and_forced(self):
        for t in ("app.orders", "app.invoices"):
            block = table_block(self.sql, t)
            self.assertIn(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;", block)
            self.assertIn(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY;", block)
            self.assertLess(block.index("ENABLE ROW LEVEL SECURITY"), block.index("FORCE ROW LEVEL SECURITY"))
        self.assertEqual(self.sql.count("ENABLE ROW LEVEL SECURITY;"), 2)
        self.assertEqual(self.sql.count("FORCE ROW LEVEL SECURITY;"), 2)

    def test_force_is_explained(self):
        self.assertRegex(self.sql, r"FORCE matters: without it the table OWNER[^\n]*\n--[^\n]*bypasses every policy")

    def test_policy_has_using_and_with_check_on_session_setting(self):
        for t in ("app.orders", "app.invoices"):
            block = table_block(self.sql, t)
            m = re.search(rf"CREATE POLICY tenant_isolation ON {re.escape(t)}\n"
                          r"  AS PERMISSIVE FOR ALL TO PUBLIC\n"
                          r"  USING \((?P<using>.*?)\)\n  WITH CHECK \((?P<check>.*?)\);", block, re.S)
            self.assertIsNotNone(m, block)
            self.assertEqual(m["using"], m["check"], "USING and WITH CHECK must enforce the same rule")
            self.assertIn("tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::text", m["using"])
            self.assertIn("app_security.tenant_permitted(tenant_id)", m["using"])
            self.assertIn(f"DROP POLICY IF EXISTS tenant_isolation ON {t};", block)

    def test_key_type_and_custom_key_flow_through(self):
        s = spec(tenant_key_type="uuid", tables=[
            {"name": "core.accounts", "tenant_key": "org_id", "columns": ["id", "org_id"]}])
        sql = ti.generate(s, "postgres")
        self.assertIn("org_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid", sql)
        self.assertIn("tenant_permitted(p_tenant uuid)", sql)
        self.assertIn("tenant_id uuid NOT NULL", sql)
        self.assertIn("ALTER TABLE core.accounts FORCE ROW LEVEL SECURITY;", sql)

    def test_session_key_is_configurable(self):
        sql = ti.generate(spec(session_key="ctx.org"), "postgres")
        self.assertIn("current_setting('ctx.org', true)", sql)
        self.assertNotIn("app.tenant_id", sql)

    def test_roles_per_tenant_and_never_bypass(self):
        for tenant in ("tenant_a", "tenant_b"):
            for kind in ("reader", "writer"):
                self.assertIn(f"CREATE ROLE app_{tenant}_{kind} NOLOGIN NOBYPASSRLS;", self.sql)
                self.assertIn(f"VALUES ('{tenant}', 'app_{tenant}_{kind}')", self.sql)
        self.assertIn("CREATE ROLE app_break_glass NOLOGIN NOBYPASSRLS;", self.sql)
        code = "\n".join(l for l in self.sql.splitlines() if not l.lstrip().startswith("--"))
        self.assertNotRegex(code, r"(?<!NO)BYPASSRLS")
        self.assertNotIn("SUPERUSER", code.upper())

    def test_session_context_comes_from_identity(self):
        fn = self.sql[self.sql.index("CREATE OR REPLACE FUNCTION app_security.set_tenant_from_identity()"):]
        fn = fn[:fn.index("END $fn$;")]
        self.assertIn("SECURITY INVOKER", fn)
        self.assertIn("pg_has_role(current_user, r.role_name, 'MEMBER')", fn)
        self.assertIn("INTO STRICT", fn)
        self.assertIn("set_config('app.tenant_id', v_tenant::text, true)", fn)
        self.assertIn("too_many_rows", fn)
        self.assertIn("NEVER passes a tenant id taken from a request", self.sql)
        # the session function takes no argument: there is no tenant parameter to supply
        self.assertNotRegex(self.sql, r"set_tenant_from_identity\(\s*\w")

    def test_backstop_checks_role_membership(self):
        fn = self.sql[self.sql.index("FUNCTION app_security.tenant_permitted("):]
        fn = fn[:fn.index("$fn$;")]
        self.assertIn("SECURITY INVOKER", fn)
        self.assertIn("r.tenant_id = p_tenant", fn)
        self.assertIn("pg_has_role(current_user, r.role_name, 'MEMBER')", fn)

    def test_break_glass_is_audited_and_read_only(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS app_security.break_glass_log", self.sql)
        self.assertIn("REVOKE ALL ON app_security.break_glass_log FROM PUBLIC;", self.sql)
        self.assertIn("INSERT INTO app_security.break_glass_log (opened_by, reason, expires_at)", self.sql)
        self.assertIn("length(coalesce(trim(p_reason), '')) < 15", self.sql)
        self.assertIn("p_minutes > 60", self.sql)
        for t in ("app.orders", "app.invoices"):
            self.assertIn(f"CREATE POLICY break_glass_read ON {t}\n  AS PERMISSIVE FOR SELECT TO app_break_glass\n"
                          f"  USING (app_security.break_glass_active());", self.sql)
        self.assertNotRegex(self.sql, r"break_glass\w*\s+ON [\w.]+\s+AS PERMISSIVE FOR (ALL|INSERT|UPDATE|DELETE)")
        self.assertIn("SET search_path = pg_catalog, app_security", self.sql)

    def test_masked_table_grants_and_view(self):
        block = table_block(self.sql, "app.orders")
        self.assertIn("REVOKE ALL ON app.orders FROM PUBLIC;", block)
        # readers never get the raw table
        self.assertNotRegex(block, r"GRANT SELECT ON app\.orders TO [^;]*reader")
        self.assertIn("GRANT SELECT (order_id, tenant_id, amount, created_at) ON app.orders TO "
                      "app_tenant_a_writer, app_tenant_b_writer;", block)
        self.assertIn("CREATE OR REPLACE VIEW app.orders_v WITH (security_barrier = true) AS", block)
        self.assertIn("CASE WHEN pg_has_role(current_user, 'app_data_owner', 'MEMBER') THEN customer_email::text "
                      "ELSE CASE WHEN strpos(customer_email::text, '@') > 0 THEN '****@' || reverse(split_part(reverse(customer_email::text), '@', 1)) ELSE '****' END END AS customer_email", block)
        self.assertIn("  CASE WHEN length(card_number::text) > 4 THEN '****' || right(card_number::text, 4) ELSE '****' END AS card_number", block)   # no unmask roles
        self.assertIn("ALTER VIEW app.orders_v OWNER TO app_view_owner;", block)
        self.assertIn("GRANT SELECT ON app.orders_v TO app_tenant_a_reader, app_tenant_b_reader", block)

    def test_unmasked_table_grants(self):
        block = table_block(self.sql, "app.invoices")
        self.assertIn("GRANT SELECT ON app.invoices TO app_tenant_a_reader, app_tenant_b_reader, app_break_glass;", block)
        self.assertIn("GRANT SELECT, INSERT, UPDATE, DELETE ON app.invoices TO app_tenant_a_writer, "
                      "app_tenant_b_writer;", block)
        self.assertNotIn("CREATE OR REPLACE VIEW", block)

    def test_no_view_owner_without_masks(self):
        s = spec(tables=[{"name": "app.invoices", "tenant_key": "tenant_id"}])
        self.assertNotIn("app_view_owner", ti.generate(s, "postgres"))

    def test_cli_writes_file(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "pg.sql"
            code, _, _ = run(["generate", "--spec", str(HERE / "tenant-isolation.example.json"),
                              "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertIn("FORCE ROW LEVEL SECURITY", out.read_text(encoding="utf-8"))


class OtherVendors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = spec()

    def test_all_vendors_to_directory(self):
        with tempfile.TemporaryDirectory() as d:
            code, _, _ = run(["generate", "--spec", str(HERE / "tenant-isolation.example.json"),
                              "--vendor", "all", "--out", d])
            self.assertEqual(code, 0)
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()),
                             sorted(f"{v}.sql" for v in ti.VENDORS))

    def test_snowflake(self):
        sql = ti.generate(self.spec, "snowflake")
        self.assertIn("CREATE OR REPLACE ROW ACCESS POLICY APP_SECURITY.TENANT_ROW_ACCESS", sql)
        self.assertIn("IS_ROLE_IN_SESSION(M.ROLE_NAME)", sql)
        for t in ("APP.ORDERS", "APP.INVOICES"):
            self.assertIn(f"ALTER TABLE {t} ADD ROW ACCESS POLICY APP_SECURITY.TENANT_ROW_ACCESS ON (TENANT_ID);", sql)
            self.assertIn(f"CREATE OR REPLACE SECURE VIEW {t}_SV", sql)
        self.assertIn("SET MASKING POLICY APP_SECURITY.MASK_ORDERS_CUSTOMER_EMAIL", sql)
        self.assertIn("IS_ROLE_IN_SESSION('APP_DATA_OWNER') THEN val", sql)
        self.assertIn("ACCOUNT_USAGE.QUERY_HISTORY", sql)

    def test_databricks(self):
        sql = ti.generate(self.spec, "databricks")
        self.assertIn("CREATE OR REPLACE FUNCTION app_security.tenant_row_filter(tenant_val STRING)", sql)
        self.assertIn("(tenant_val = 'tenant_a' AND (is_account_group_member('app_tenant_a_reader')", sql)
        self.assertIn("ALTER TABLE app.orders SET ROW FILTER app_security.tenant_row_filter ON (tenant_id);", sql)
        self.assertIn("ALTER TABLE app.orders ALTER COLUMN customer_email SET MASK app_security.mask_orders_customer_email;", sql)
        self.assertIn("CREATE OR REPLACE VIEW app.orders_dv AS", sql)
        self.assertIn("system.access.audit", sql)

    def test_redshift(self):
        sql = ti.generate(self.spec, "redshift")
        self.assertIn("CREATE RLS POLICY app_rls_tenant_a_tenant_id\nWITH (tenant_id VARCHAR(256))\n"
                      "USING (tenant_id = 'tenant_a');", sql)
        for t in ("app.orders", "app.invoices"):
            self.assertIn(f"ALTER TABLE {t} ROW LEVEL SECURITY ON;", sql)
            self.assertIn(f"ATTACH RLS POLICY app_rls_tenant_b_tenant_id ON {t} TO ROLE app_tenant_b_reader;", sql)
        self.assertIn("GRANT IGNORE RLS TO ROLE app_break_glass;", sql)
        self.assertIn("ATTACH MASKING POLICY app_mask_orders_customer_email ON app.orders(customer_email) TO PUBLIC;", sql)
        self.assertIn("TO ROLE app_data_owner PRIORITY 100;", sql)
        self.assertLess(sql.index("CREATE MASKING POLICY app_unmasked"), sql.index("ATTACH MASKING POLICY app_unmasked"))

    def test_sqlserver(self):
        sql = ti.generate(self.spec, "sqlserver")
        self.assertIn("CREATE SECURITY POLICY [app_security].[tenant_isolation]", sql)
        for t in ("[app].[orders]", "[app].[invoices]"):
            self.assertIn(f"ADD FILTER PREDICATE [app_security].[fn_tenant_filter](tenant_id) ON {t}", sql)
            for when in ("AFTER INSERT", "AFTER UPDATE", "BEFORE UPDATE", "BEFORE DELETE"):
                self.assertIn(f"ADD BLOCK PREDICATE [app_security].[fn_tenant_block](tenant_id) ON {t} {when}", sql)
        self.assertIn("RETURNS TABLE WITH SCHEMABINDING", sql)
        self.assertIn("@read_only = 1", sql)
        block_fn = sql[sql.index("[fn_tenant_block](@tenant_id"):]
        block_fn = block_fn[:block_fn.index("GO")]
        self.assertNotIn("break_glass", block_fn)           # break-glass never writes across tenants
        # M5: DDM email() shows the first local character; keep_domain is fully masked on SQL Server
        self.assertIn("ADD MASKED WITH (FUNCTION = 'partial(0,\"****\",0)')", sql)
        self.assertNotIn("email()", sql)
        self.assertIn("CREATE DATABASE AUDIT SPECIFICATION", sql)


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


class Audit(unittest.TestCase):
    COLS = [
        ("cat.app.orders", "order_id"), ("cat.app.orders", "tenant_id"),
        ("cat.app.invoices", "invoice_id"),                      # spec says tenant table; column missing
        ("cat.app.payments", "payment_id"), ("cat.app.payments", "tenant_id"),   # scoped by column
        ("cat.app.currency_rates", "code"),                       # exempt
        ("cat.app.notes", "note_id"),                             # shared, not exempt
    ]

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.dir = Path(self.d.name)
        self.cols = self.dir / "columns.csv"
        write_csv(self.cols, ["table", "column", "definition"], [(t, c, "") for t, c in self.COLS])
        self.spec_path = HERE / "tenant-isolation.example.json"

    def tearDown(self):
        self.d.cleanup()

    def test_findings(self):
        with open(self.cols, encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        pol = [{"table": "app.orders", "policy": "tenant_isolation", "rls_enabled": "true", "rls_forced": "false"}]
        f = ti.audit(rows, pol, spec(), strict=True)
        got = {(t, k) for t, k, _ in f}
        self.assertIn(("cat.app.invoices", "missing_tenant_column"), got)
        self.assertIn(("cat.app.invoices", "missing_policy"), got)
        self.assertIn(("cat.app.payments", "missing_policy"), got)
        self.assertIn(("cat.app.orders", "rls_not_forced"), got)
        self.assertIn(("cat.app.notes", "unscoped_table"), got)
        self.assertNotIn(("cat.app.currency_rates", "unscoped_table"), got)
        self.assertNotIn(("cat.app.orders", "missing_policy"), got)

    def test_table_not_found(self):
        f = ti.audit([{"table": "x.y", "column": "tenant_id"}], None, spec())
        self.assertIn(("app.orders", "table_not_found"), {(t, k) for t, k, _ in f})

    def test_clean_exits_0_and_findings_exit_1(self):
        cols = self.dir / "clean.csv"
        write_csv(cols, ["object", "column"], [("app.orders", "tenant_id"), ("app.invoices", "tenant_id")])
        pols = self.dir / "policies.csv"
        write_csv(pols, ["table", "policy", "rls_enabled", "rls_forced"],
                  [("app.orders", "tenant_isolation", "t", "t"), ("app.invoices", "tenant_isolation", "t", "t")])
        out = self.dir / "audit.csv"
        code, stdout, _ = run(["audit", "--columns", str(cols), "--policies", str(pols),
                               "--spec", str(self.spec_path), "--out", str(out)])
        self.assertEqual(code, 0, stdout)
        code, stdout, _ = run(["audit", "--columns", str(self.cols), "--policies", str(pols),
                               "--spec", str(self.spec_path), "--strict", "--out", str(out)])
        self.assertEqual(code, 1)
        self.assertIn("missing_tenant_column", out.read_text(encoding="utf-8"))

    def test_without_policies_says_so(self):
        out = self.dir / "audit.csv"
        code, stdout, _ = run(["audit", "--columns", str(self.cols), "--out", str(out)])
        self.assertIn("NOT checked", stdout)
        self.assertEqual(code, 0)     # no spec, no strict: payments has its column; nothing to flag

    def test_bad_columns_csv_exits_2(self):
        bad = self.dir / "bad.csv"
        write_csv(bad, ["name"], [("x",)])
        self.assertEqual(run(["audit", "--columns", str(bad), "--out", str(self.dir / "o.csv")])[0], 2)


if __name__ == "__main__":
    unittest.main()
