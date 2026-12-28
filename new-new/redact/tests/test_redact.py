"""Offline, deterministic tests for redact.py."""
import csv
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import redact as R  # noqa: E402

KEY = "unit-test-key-0123456789abcdef"


def labels(text, profile=None):
    return [lab for _, _, lab in R.find_spans(text, profile or R.Profile({}))]


def quiet(fn, *a):
    with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
        code = fn(*a)
    return code, out.getvalue(), err.getvalue()


class Validators(unittest.TestCase):
    def test_luhn(self):
        self.assertTrue(R.luhn_ok("4111111111111111"))
        self.assertFalse(R.luhn_ok("4111111111111112"))

    def test_iban(self):
        self.assertTrue(R.iban_ok("DE89 3704 0044 0532 0130 00"))
        self.assertFalse(R.iban_ok("DE89 3704 0044 0532 0130 01"))


class Detectors(unittest.TestCase):
    def test_each_label(self):
        cases = {
            "EMAIL": "write to a.person@example.com",
            "PHONE": "call +44 20 7946 0018",
            "CARD": "pay 4111-1111-1111-1111",
            "IBAN": "iban GB82WEST12345698765432",
            "IPV4": "from 192.0.2.10",
            "IPV6": "from 2001:db8::1",
            "NATIONAL_ID": "id 123-45-6789",
            "DOB": "D.O.B. 14/02/1990",
            "URL_CREDENTIALS": "dsn=postgres://svc:pw@db.example.com/app",
        }
        for label, text in cases.items():
            self.assertEqual(labels(text), [label], text)

    def test_negatives(self):
        for text in ("order 2026-01-15 shipped", "version 1.2.3", "at 12:30:45", "1234567890123456",
                     "https://example.com/path", "logo@2x.png", "000-12-3456"):
            self.assertEqual(labels(text), [], text)

    def test_dob_needs_keyword(self):
        self.assertEqual(labels("shipped 1990-02-14"), [])
        self.assertEqual(labels("born on 3 March 1985"), ["DOB"])

    def test_url_credentials_beats_email(self):
        self.assertEqual(labels("https://user:pw@example.com/x"), ["URL_CREDENTIALS"])

    def test_phone_keeps_trailing_paren(self):
        text, _ = R.redact_text("(+1 555 0100 1234).", {"mode": "mask"})
        self.assertTrue(text.endswith(")."))

    def test_custom_and_allow(self):
        p = R.Profile({"custom": [{"label": "EMPLOYEE_ID", "pattern": r"\bE\d{6}\b", "class": "person_identifier"}],
                       "allow": [r"[a-z.]+@example\.com"]})
        self.assertEqual(labels("E123456 and a.person@example.com and b@test.example.org", p),
                         ["EMPLOYEE_ID", "EMAIL"])

    def test_roster(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "roster.txt").write_text("Alex Sample\n# a comment\nJamie Example\n", encoding="utf-8")
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps({"profiles": {"p": {"roster": "roster.txt"}}}), encoding="utf-8")
            p = R.load_profile(cfg, "p")
            self.assertEqual(labels("alex sample met Jamie Example; Alexandra Sampler did not", p),
                             ["PERSON", "PERSON"])

    def test_bad_profile(self):
        for cfg in ({"detectors": ["NOPE"]}, {"mode": "shred"}, {"custom": [{"label": "bad label", "pattern": "a", "class": "c"}]},
                    {"allow": ["("]}):
            with self.assertRaises(R.RedactError):
                R.Profile(cfg)


class RedactModes(unittest.TestCase):
    TEXT = "From a.person@example.com and A.Person@example.com; card 4111111111111111; b@example.com"

    def test_placeholder_stable_and_rehydrates(self):
        out, vault = R.redact_text(self.TEXT, {"mode": "placeholder"})
        self.assertEqual(out, "From <EMAIL_1> and <EMAIL_1>; card <CARD_1>; <EMAIL_2>")
        self.assertNotIn("example.com", out)
        back = R.rehydrate("Reply to <EMAIL_2> about <CARD_1>, cc <EMAIL_9>", vault)
        self.assertEqual(back, "Reply to b@example.com about 4111111111111111, cc <EMAIL_9>")

    def test_vault_continues_across_turns(self):
        _, vault = R.redact_text("x a.person@example.com", {})
        out, vault = R.redact_text("y b@example.com and a.person@example.com", {}, vault=vault)
        self.assertEqual(out, "y <EMAIL_2> and <EMAIL_1>")

    def test_expired_vault_refused(self):
        _, vault = R.redact_text("a.person@example.com", {"vault_ttl_seconds": 1})
        vault["expires_at"] = int(time.time()) - 1
        with self.assertRaises(R.RedactError):
            R.rehydrate("<EMAIL_1>", vault)

    def test_mask(self):
        # column-actions' mask with no params: every character, no last 4, no first letter (F13 carry)
        out, vault = R.redact_text("card 4111 1111 1111 1111 mail a.person@example.com", {"mode": "mask"})
        self.assertEqual(out, "card " + "*" * 19 + " mail " + "*" * 20)
        self.assertIsNone(vault)

    def test_token_needs_key(self):
        os.environ.pop("REDACT_TEST_KEY", None)
        with self.assertRaises(R.RedactError):
            R.redact_text("a.person@example.com", {"mode": "token", "key_env": "REDACT_TEST_KEY"})
        os.environ["REDACT_TEST_KEY"] = KEY
        try:
            a, _ = R.redact_text("a.person@example.com", {"mode": "token", "key_env": "REDACT_TEST_KEY"})
            b, _ = R.redact_text("A.Person@example.com", {"mode": "token", "key_env": "REDACT_TEST_KEY"})
            self.assertRegex(a, r"^EMAIL_[0-9a-f]{12}$")
            self.assertEqual(a, b)
        finally:
            os.environ.pop("REDACT_TEST_KEY")

    def test_counts(self):
        c = R.Counter()
        R.redact_text(self.TEXT, {}, counts=c)
        self.assertEqual(c, R.Counter({"EMAIL": 3, "CARD": 1}))


class Scan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_formats_and_no_values_in_report(self):
        (self.d / "a.csv").write_text("id,email\n1,a.person@example.com\n2,none\n", encoding="utf-8")
        (self.d / "b.json").write_text(json.dumps({"users": [{"card": 4111111111111111}]}), encoding="utf-8")
        (self.d / "c.jsonl").write_text('{"ip": "192.0.2.7"}\n\n{"ok": 1}\n', encoding="utf-8")
        (self.d / "d.log").write_text("ok\nlogin from 2001:db8::5\n", encoding="utf-8")
        (self.d / "clean.txt").write_text("nothing here\n", encoding="utf-8")
        report = self.d / "report.json"
        code, out, _ = quiet(R.main, ["scan", str(self.d), "--report", str(report)])
        self.assertEqual(code, 1)
        rep = json.loads(report.read_text(encoding="utf-8"))
        locs = {(Path(f["file"]).name, f["location"], f["label"]) for f in rep["findings"]}
        self.assertEqual(locs, {("a.csv", "row 1 column email", "EMAIL"),
                                ("b.json", "$.users[0].card", "CARD"),
                                ("c.jsonl", "line 1 $.ip", "IPV4"),
                                ("d.log", "line 2", "IPV6")})
        blob = report.read_text(encoding="utf-8") + out
        for value in ("a.person", "4111111111111111", "192.0.2.7", "2001:db8::5"):
            self.assertNotIn(value, blob)

    def test_clean_exits_0_and_allow_list(self):
        (self.d / "f.csv").write_text("email\nfixture@example.com\n", encoding="utf-8")
        cfg = self.d / "c.json"
        cfg.write_text(json.dumps({"profiles": {"gate": {"allow": [r"[a-z]+@example\.com"]}}}), encoding="utf-8")
        self.assertEqual(quiet(R.main, ["scan", str(self.d / "f.csv"), "--config", str(cfg)])[0], 0)
        self.assertEqual(quiet(R.main, ["scan", str(self.d / "f.csv")])[0], 1)

    def test_missing_path_exit_2(self):
        self.assertEqual(quiet(R.main, ["scan", str(self.d / "nope")])[0], 2)


DECISION = {"by": "privacy-officer", "justification": "fixture policy for the redact tests", "covers": ["tests"]}


def policy_doc(**rules):
    """A policy with one class per keyword argument; each value is that class's rules."""
    return {"version": "test.1", "classes": {
        name: {"severity": "high", "decision": DECISION, "rules": r} for name, r in rules.items()}}


POLICY = policy_doc(
    person_identifier={"dev_copy": "hmac", "release": "drop", "llm": "keep"},
    credential={"dev_copy": "drop", "release": "drop", "llm": "drop"},
    financial={"dev_copy": {"action": "mask", "keep_last": 4}, "llm": "redact"},
)
CSV_FIELDS = ["object", "column", "data_classes", "extends", "overrides", "severity", "matched_on",
              "gated", "gate", "finding", "definition", "policy_version", "policy_sha256"]


def override(destination, action):
    return {"destination": destination, "action": action, "reason": "fixture override",
            "decision": DECISION}


def write_classes(path, rows, policy):
    """A column_classes.csv as column-classify writes it. rows: (column, classes, overrides[, object])."""
    parsed = R.parse_policy(policy)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        for column, classes, overrides, *obj in rows:
            w.writerow({"object": obj[0] if obj else "s.t", "column": column, "data_classes": ";".join(classes),
                        "extends": "", "overrides": json.dumps(overrides) if overrides else "",
                        "severity": "high" if classes else "", "matched_on": f"name:{column}" if classes else "",
                        "gated": "false", "gate": "", "finding": "unmasked" if classes else "", "definition": "",
                        "policy_version": parsed.version, "policy_sha256": parsed.sha256})


CLASS_ROWS = [
    ("email", ["person_identifier"], []),
    ("password", ["credential"], []),
    ("date_of_birth", ["person_identifier"], [override("dev_copy", {"action": "generalize", "how": "year"})]),
    ("postal_code", ["person_identifier"], [override("dev_copy", {"action": "generalize", "how": "zip3"})]),
    ("notes", [], [override("dev_copy", {"action": "redact", "scope": "detected"})]),
]


class Columns(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.inp = self.d / "in.csv"
        self.inp.write_text(
            "id,email,password,date_of_birth,postal_code,notes,amount\n"
            "1,a.person@example.com,hunter2,1990-02-14,90210,call 555-010-0142,10\n"
            "2,b.person@example.com,pw,1985-07-01,10001,,20\n", encoding="utf-8")
        self.policy = self.d / "policy.json"
        self.policy.write_text(json.dumps(POLICY), encoding="utf-8")
        self.classes = self.d / "column_classes.csv"
        write_classes(self.classes, CLASS_ROWS, POLICY)
        self.cfg = self.d / "c.json"
        self.cfg.write_text(json.dumps({"profiles": {"pipeline": {
            "key_env": "REDACT_TEST_KEY", "mode": "mask"}}}), encoding="utf-8")
        os.environ["REDACT_TEST_KEY"] = KEY

    def tearDown(self):
        os.environ.pop("REDACT_TEST_KEY", None)
        self.tmp.cleanup()

    def run_cols(self, *extra, destination="dev_copy", policy=None):
        return quiet(R.main, ["columns", "--input", str(self.inp), "--out", str(self.d / "out.csv"),
                              "--classes", str(self.classes), "--config", str(self.cfg),
                              "--policy", str(policy or self.policy), "--destination", destination,
                              "--profile", "pipeline", "--source-env", "prod", "--target-env", "dev", *extra])

    def rows(self):
        with open(self.d / "out.csv", encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))

    def test_actions_and_manifest(self):
        self.assertEqual(self.run_cols()[0], 0)
        rows = self.rows()
        self.assertNotIn("password", rows[0])
        self.assertRegex(rows[0]["email"], r"^EMAIL_[0-9a-f]{12}$")
        self.assertEqual(rows[0]["date_of_birth"], "1990")
        self.assertEqual(rows[0]["postal_code"], "902")
        self.assertEqual(rows[0]["notes"], "call ************")
        self.assertEqual(rows[0]["amount"], "10")
        m = json.loads((self.d / "redaction_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["kind"], "redaction-manifest")
        self.assertEqual(m["flow"], {"source_env": "prod", "target_env": "dev"})
        self.assertEqual(m["outputs"][0]["sha256"], R.sha256_file(self.d / "out.csv"))
        self.assertEqual(m["inputs"][0]["sha256"], R.sha256_file(self.inp))
        self.assertEqual(m["counts"]["password:drop"], 2)
        self.assertTrue(m["key_fingerprint"])
        self.assertNotIn(KEY, json.dumps(m))

    def test_mixed_case_header_still_takes_its_class(self):
        # C1: column_classes.csv says email/password; the input says Email/PASSWORD
        self.inp.write_text("id,Email,PASSWORD\n1,a.person@example.com,hunter2\n", encoding="utf-8")
        self.assertEqual(self.run_cols()[0], 0)
        text = (self.d / "out.csv").read_text(encoding="utf-8")
        self.assertNotIn("a.person@example.com", text)
        self.assertNotIn("hunter2", text)
        self.assertNotIn("PASSWORD", self.rows()[0])
        self.assertRegex(self.rows()[0]["Email"], r"^EMAIL_[0-9a-f]{12}$")

    def test_uncatalogued_columns_take_the_unclassified_rule(self):
        # id and amount have no row in the classes file: kept without the field, dropped with it
        self.assertEqual(self.run_cols()[0], 0)
        self.assertEqual((self.rows()[0]["id"], self.rows()[0]["amount"]), ("1", "10"))
        doc = dict(POLICY, unclassified={"dev_copy": "drop"})
        self.policy.write_text(json.dumps(doc), encoding="utf-8")
        write_classes(self.classes, CLASS_ROWS, doc)
        self.assertEqual(self.run_cols()[0], 0)
        self.assertEqual(set(self.rows()[0]), {"email", "date_of_birth", "postal_code", "notes"})

    def test_manifest_records_destination_and_policy(self):
        self.assertEqual(self.run_cols()[0], 0)
        m = json.loads((self.d / "redaction_manifest.json").read_text(encoding="utf-8"))
        parsed = R.parse_policy(POLICY)
        self.assertEqual(m["destination"], "dev_copy")
        self.assertEqual(m["policy"], {"version": "test.1", "sha256": parsed.sha256})
        self.assertEqual(m["sources"]["email"], "class:person_identifier")
        self.assertEqual(m["sources"]["date_of_birth"], "override:privacy-officer")
        self.assertEqual(m["sources"]["amount"], "unclassified")

    def test_same_value_same_token_as_text_mode(self):
        self.run_cols()
        email_token = self.rows()[0]["email"]
        tok = R.tokenizer.token(R.tokenizer.load_key("REDACT_TEST_KEY"), "a.person@example.com", "EMAIL")
        self.assertEqual(email_token, tok)

    def test_class_without_rule_is_a_gap_and_writes_nothing(self):
        # message has no financial rule: drop, reported as a gap, nothing written
        write_classes(self.classes, [("amount", ["financial"], [])], POLICY)
        code, out, _ = self.run_cols(destination="message")
        self.assertEqual(code, 1)
        self.assertIn("amount: drop from fail_closed:financial; gaps: financial", out)
        self.assertFalse((self.d / "out.csv").exists())

    def test_unmatched_column_is_kept(self):
        write_classes(self.classes, [("amount", [], [])], POLICY)
        self.assertEqual(self.run_cols()[0], 0)
        self.assertEqual(self.rows()[0]["amount"], "10")
        self.assertEqual(self.rows()[0]["email"], "a.person@example.com")

    def two_card_rows(self, order):
        # the review repro (R28): s.a has a keep-last-4 override, s.b gets plain mask from its class rule
        self.inp.write_text("card\n4111111111111111\n", encoding="utf-8")
        rows = {"a": ("card", ["financial"], [override("dev_copy", {"action": "mask", "keep_last": 4})], "s.a"),
                "b": ("card", ["financial"], [], "s.b")}
        policy = policy_doc(**{**{k: v["rules"] for k, v in POLICY["classes"].items()},
                               "financial": {"dev_copy": "mask"}})
        self.policy.write_text(json.dumps(policy), encoding="utf-8")
        write_classes(self.classes, [rows[k] for k in order], policy)

    def test_column_resolving_differently_across_objects_is_exit_2_in_any_order(self):
        for order in ("ab", "ba"):
            with self.subTest(order=order):
                self.two_card_rows(order)
                code, _, err = self.run_cols()
                self.assertEqual(code, 2, err)
                for text in ("card", "s.a", "s.b", "--object"):
                    self.assertIn(text, err)
                self.assertFalse((self.d / "out.csv").exists())

    def test_object_selects_that_objects_rows(self):
        for obj, want in (("s.a", "*" * 12 + "1111"), ("s.b", "*" * 16)):
            with self.subTest(object=obj):
                self.two_card_rows("ba")
                self.assertEqual(self.run_cols("--object", obj)[0], 0)
                self.assertEqual(self.rows()[0]["card"], want)

    def test_object_matching_no_row_is_exit_2(self):
        # a typo in --object would otherwise leave every column unclassified, and so kept
        code, _, err = self.run_cols("--object", "s.nope")
        self.assertEqual(code, 2)
        self.assertIn("s.nope", err)
        self.assertFalse((self.d / "out.csv").exists())

    def test_object_without_classes_is_exit_2(self):
        # M8 F16: --object narrows --classes; without --classes it was silently ignored
        code, _, err = quiet(R.main, ["columns", "--input", str(self.inp), "--out", str(self.d / "out.csv"),
                                      "--config", str(self.cfg), "--policy", str(self.policy),
                                      "--destination", "dev_copy", "--profile", "pipeline", "--object", "s.t"])
        self.assertEqual(code, 2)
        self.assertIn("--object needs --classes", err)
        self.assertFalse((self.d / "out.csv").exists())

    def test_identical_resolutions_across_objects_merge(self):
        write_classes(self.classes, [("email", ["person_identifier"], [], "s.t"),
                                     ("email", ["person_identifier"], [], "s.u")], POLICY)
        self.assertEqual(self.run_cols()[0], 0)
        self.assertRegex(self.rows()[0]["email"], r"^EMAIL_[0-9a-f]{12}$")
        m = json.loads((self.d / "redaction_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["classified"], {"s.t.email": ["person_identifier"], "s.u.email": ["person_identifier"]})

    def test_unknown_class_is_exit_2(self):
        write_classes(self.classes, [("amount", ["financial", "made_up"], [])], POLICY)
        code, _, err = self.run_cols()
        self.assertEqual(code, 2)
        self.assertIn("made_up", err)
        self.assertFalse((self.d / "out.csv").exists())

    def test_columns_needs_policy_and_destination(self):
        base = ["columns", "--input", str(self.inp), "--out", str(self.d / "out.csv"),
                "--classes", str(self.classes), "--config", str(self.cfg), "--profile", "pipeline"]
        for extra in (["--destination", "dev_copy"], ["--policy", str(self.policy)]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                R.main(base + extra)
            self.assertEqual(cm.exception.code, 2, extra)
        self.assertFalse((self.d / "out.csv").exists())

    def test_columns_refuses_stale_classification(self):
        newer = policy_doc(**{**{k: v["rules"] for k, v in POLICY["classes"].items()},
                              "credential": {"dev_copy": "null"}})
        newer["version"] = "test.2"
        write_classes(self.classes, CLASS_ROWS, newer)
        code, _, err = self.run_cols()
        self.assertEqual(code, 2)
        self.assertIn(R.parse_policy(newer).sha256, err)
        self.assertIn(R.parse_policy(POLICY).sha256, err)
        self.assertFalse((self.d / "out.csv").exists())

    def test_columns_refuses_unsupported_action(self):
        doc = policy_doc(person_identifier={"release": {"action": "date_shift", "key_column": "id"}},
                         credential={"release": "drop"})
        self.policy.write_text(json.dumps(doc), encoding="utf-8")
        write_classes(self.classes, [("email", ["person_identifier"], []), ("password", ["credential"], [])], doc)
        code, _, err = self.run_cols(destination="release")
        self.assertEqual(code, 2)
        self.assertIn("date_shift", err)
        self.assertIn("email", err)
        self.assertFalse((self.d / "out.csv").exists())

    def test_detector_scrub_needs_mask_or_token_mode(self):
        self.cfg.write_text(json.dumps({"profiles": {"pipeline": {"key_env": "REDACT_TEST_KEY"}}}), encoding="utf-8")
        code, _, err = self.run_cols()
        self.assertEqual(code, 2)
        self.assertIn("placeholder", err)

    def test_missing_key_exit_2_writes_nothing(self):
        os.environ.pop("REDACT_TEST_KEY")
        self.assertEqual(self.run_cols()[0], 2)
        self.assertFalse((self.d / "out.csv").exists())


class OldConfigShape(unittest.TestCase):
    """The old per-profile column keys are a hard break: exit 2, naming the new key."""

    def run_with(self, profile_cfg):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps({"profiles": {"p": profile_cfg}}), encoding="utf-8")
            (Path(d) / "x.txt").write_text("nothing\n", encoding="utf-8")
            return quiet(R.main, ["scan", str(Path(d) / "x.txt"), "--config", str(cfg), "--profile", "p"])

    def test_class_actions_is_exit_2_naming_policy_rules(self):
        code, _, err = self.run_with({"class_actions": {"credential": "drop"}})
        self.assertEqual(code, 2)
        self.assertIn("class_actions", err)
        self.assertIn("rules", err)
        self.assertIn("--policy", err)

    def test_default_action_is_exit_2_naming_extends(self):
        code, _, err = self.run_with({"default_action": "drop"})
        self.assertEqual(code, 2)
        self.assertIn("default_action", err)
        self.assertIn("columns.<object>.<column>.extends", err)

    def test_columns_is_exit_2_naming_overrides(self):
        code, _, err = self.run_with({"columns": {"email": "mask"}})
        self.assertEqual(code, 2)
        self.assertIn("columns.<object>.<column>.overrides", err)


class DetectorClasses(unittest.TestCase):
    def test_every_detector_has_a_class(self):
        self.assertEqual(set(R.DETECTOR_CLASS), set(R.ALL))
        self.assertEqual(R.DETECTOR_CLASS["CARD"], "financial")
        self.assertEqual(R.DETECTOR_CLASS["URL_CREDENTIALS"], "credential")
        self.assertEqual(R.DETECTOR_CLASS["DOB"], "person_identifier")

    def test_custom_detector_without_class_is_exit_2(self):
        with self.assertRaises(R.RedactError):
            R.Profile({"custom": [{"label": "EMPLOYEE_ID", "pattern": r"\bE\d{6}\b"}]})
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps({"profiles": {"p": {"custom": [{"label": "EMPLOYEE_ID", "pattern": "E1"}]}}}),
                           encoding="utf-8")
            (Path(d) / "x.txt").write_text("E1\n", encoding="utf-8")
            code, _, err = quiet(R.main, ["scan", str(Path(d) / "x.txt"), "--config", str(cfg), "--profile", "p"])
        self.assertEqual(code, 2)
        self.assertIn("class", err)

    def test_custom_detector_may_not_reuse_a_builtin_label(self):
        with self.assertRaises(R.RedactError) as cm:
            R.Profile({"custom": [{"label": "EMAIL", "pattern": "x", "class": "public"}]})
        self.assertIn("EMAIL", str(cm.exception))
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps({"profiles": {"p": {"custom": [
                {"label": "email", "pattern": "x", "class": "public"}]}}}), encoding="utf-8")
            (Path(d) / "x.txt").write_text("x\n", encoding="utf-8")
            code, _, err = quiet(R.main, ["scan", str(Path(d) / "x.txt"), "--config", str(cfg), "--profile", "p"])
        self.assertEqual(code, 2)
        self.assertIn("built-in", err)

    def test_redact_supports(self):
        self.assertNotIn("date_shift", R.REDACT_SUPPORTS)
        self.assertIn("redact:detected", R.REDACT_SUPPORTS)


class RedactFor(unittest.TestCase):
    def setUp(self):
        os.environ["REDACT_TEST_KEY"] = KEY
        self.profile = R.Profile({"key_env": "REDACT_TEST_KEY"})

    def tearDown(self):
        os.environ.pop("REDACT_TEST_KEY", None)

    def test_redact_for_llm_keeps_what_the_policy_keeps(self):
        policy = R.parse_policy(policy_doc(person_identifier={"llm": "keep"}, financial={"llm": "redact"},
                                           credential={"llm": "drop"}))
        self.assertEqual(R.redact_for("a@example.com 4111111111111111", policy=policy, destination="llm"),
                         ("a@example.com [CARD]", {"CARD": 1}))

    def test_hmac_rule_writes_a_token(self):
        policy = R.parse_policy(policy_doc(person_identifier={"message": "hmac"}, financial={}, credential={}))
        text, counts = R.redact_for("mail alice@example.com", policy=policy, destination="message",
                                    profile=self.profile)
        tok = R.tokenizer.token(KEY.encode(), "alice@example.com", "EMAIL")
        self.assertEqual((text, counts), (f"mail {tok}", {"EMAIL": 1}))

    def test_missing_rule_fails_closed(self):
        policy = R.parse_policy(policy_doc(person_identifier={"release": "keep"}, financial={"release": "keep"},
                                           credential={}))
        text, counts = R.redact_for("a@example.com 4111111111111111", policy=policy, destination="llm")
        self.assertEqual(text, "[EMAIL] [CARD]")
        self.assertEqual(counts, {"EMAIL": 1, "CARD": 1, "fail_closed:person_identifier": 1,
                                  "fail_closed:financial": 1})

    def test_class_the_policy_lacks_raises(self):
        policy = R.parse_policy(policy_doc(person_identifier={"llm": "keep"}))
        with self.assertRaises(R.PolicyError):
            R.redact_for("4111111111111111", policy=policy, destination="llm")

    def test_every_detector_class_is_checked_before_any_match(self):
        # a typo in a custom class fails on text with no match at all, not at the first match
        profile = R.Profile({"custom": [{"label": "EMPLOYEE_ID", "pattern": r"\bE\d{6}\b", "class": "staf"}]})
        policy = R.parse_policy(policy_doc(person_identifier={"llm": "keep"}, financial={"llm": "drop"},
                                           credential={"llm": "drop"}, staff={"llm": "drop"}))
        with self.assertRaises(R.PolicyError) as cm:
            R.redact_for("nothing to find here", policy=policy, destination="llm", profile=profile)
        self.assertIn("staf", str(cm.exception))

    def test_custom_detector_uses_its_declared_class(self):
        profile = R.Profile({"detectors": [],
                             "custom": [{"label": "EMPLOYEE_ID", "pattern": r"\bE\d{6}\b", "class": "staff"}]})
        policy = R.parse_policy(policy_doc(staff={"llm": "drop"}))
        self.assertEqual(R.redact_for("id E123456", policy=policy, destination="llm", profile=profile),
                         ("id [EMPLOYEE_ID]", {"EMPLOYEE_ID": 1}))


    def test_spans_for_lists_each_replaced_span_and_skips_kept_ones(self):
        policy = R.parse_policy(policy_doc(person_identifier={"llm": "keep"}, financial={"llm": "redact"},
                                           credential={"llm": "drop"}))
        text = "a@example.com 4111111111111111"
        self.assertEqual(R.spans_for(text, policy=policy, destination="llm"), [(14, 30, "[CARD]")])

    def test_spans_for_fails_closed_and_counts_like_redact_for(self):
        policy = R.parse_policy(policy_doc(person_identifier={"release": "keep"}, financial={"release": "keep"},
                                           credential={}))
        counts = R.Counter()
        spans = R.spans_for("a@example.com 4111111111111111", policy=policy, destination="llm", counts=counts)
        self.assertEqual(spans, [(0, 13, "[EMAIL]"), (14, 30, "[CARD]")])
        self.assertEqual(dict(counts), {"EMAIL": 1, "CARD": 1, "fail_closed:person_identifier": 1,
                                        "fail_closed:financial": 1})

    def test_spans_for_rebuilds_redact_for_exactly(self):
        policy = R.parse_policy(policy_doc(person_identifier={"message": "hmac"}, financial={"message": "drop"},
                                           credential={}))
        # adjacent and overlapping candidates: URL credentials holding an email, a card next to an email
        text = ("x https://u:p@a.example.test/b@c.example.test 4111111111111111a@example.com "
                "+44 20 7946 0958 10.0.0.1 123-45-6789 DE89370400440532013000 born 1990-01-02")
        spans = R.spans_for(text, policy=policy, destination="message", profile=self.profile)
        out, pos = [], 0
        for s, e, repl in spans:
            out += [text[pos:s], repl]
            pos = e
        out.append(text[pos:])
        self.assertEqual("".join(out), R.redact_for(text, policy=policy, destination="message",
                                                    profile=self.profile)[0])
        self.assertEqual([s for s, e, r in spans], sorted(s for s, e, r in spans))
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])))


class SpansForAgainstTheFixBase(unittest.TestCase):
    """redact_for was rebuilt on spans_for (Task 7). A random differential run against the old function
    covered the built-in detectors under three policy shapes; these vectors cover what it did not (the
    roster PERSON detector, allow-lists, custom detectors in other classes, HMAC under two keys and with
    no key, other actions and destinations, no rule at all). Each expected value was produced by
    redact_for at d575f76, before the rebuild, and is written here as data."""
    KEY2 = "another-test-key-fedcba9876543210"
    THREE = dict(person_identifier={"llm": "redact"}, financial={"llm": "drop"}, credential={"llm": "drop"})
    HMAC = dict(person_identifier={"message": "hmac"}, financial={"message": "hmac"}, credential={})
    CUSTOM = {"key_env": "REDACT_TEST_KEY", "custom": [
        {"label": "ACCOUNT_REF", "pattern": r"\bACC-\d{6}\b", "class": "financial"},
        {"label": "API_TOKEN", "pattern": r"\btok_[a-z0-9]{8}\b", "class": "credential"}]}
    VECTORS = [   # name, profile, policy rules, destination, text, (text, counts in order) at d575f76
        ("roster", {"roster": "roster.txt"}, THREE, "llm",
         "Alice Synthetic and bob example wrote to alice.synthetic@example.test",
         ("[PERSON] and [PERSON] wrote to [EMAIL]", [("PERSON", 2), ("EMAIL", 1)])),
        ("allow", {"allow": [r"[a-z.]+@example\.test"]}, THREE, "llm",
         "mail alice.synthetic@example.test or a@other.example.com, card 4111111111111111",
         ("mail alice.synthetic@example.test or [EMAIL], card [CARD]", [("EMAIL", 1), ("CARD", 1)])),
        ("custom detectors in other classes", CUSTOM,
         dict(person_identifier={"llm": "keep"}, financial={"llm": "hmac"}, credential={"llm": "redact"}), "llm",
         "ref ACC-123456 key tok_abcd1234 for alice.synthetic@example.test card 4111111111111111",
         ("ref ACCOUNT_REF_8e941bbf6be9 key [API_TOKEN] for alice.synthetic@example.test card CARD_8bab058cd3a6",
          [("ACCOUNT_REF", 1), ("API_TOKEN", 1), ("CARD", 1)])),
        ("hmac, first key", {"key_env": "REDACT_TEST_KEY"}, HMAC, "message",
         "alice.synthetic@example.test paid with 4111111111111111",
         ("EMAIL_26da3265c5f3 paid with CARD_8bab058cd3a6", [("EMAIL", 1), ("CARD", 1)])),
        ("hmac, another key", {"key_env": "REDACT_TEST_KEY2"}, HMAC, "message",
         "alice.synthetic@example.test paid with 4111111111111111",
         ("EMAIL_bceae6d917b5 paid with CARD_cd2326f22a36", [("EMAIL", 1), ("CARD", 1)])),
        ("mask, fake and null actions for dev_copy", {},
         dict(person_identifier={"dev_copy": "mask"}, financial={"dev_copy": "fake"}, credential={"dev_copy": "null"}),
         "dev_copy", "alice.synthetic@example.test 4111111111111111 https://u:p@h.example.test/x",
         ("[EMAIL] [CARD] [URL_CREDENTIALS]", [("EMAIL", 1), ("CARD", 1), ("URL_CREDENTIALS", 1)])),
        ("no rule for the destination", {}, dict(person_identifier={}, financial={}, credential={}), "release",
         "alice.synthetic@example.test card 4111111111111111 ip 10.0.0.1",
         ("[EMAIL] card [CARD] ip [IPV4]", [("fail_closed:person_identifier", 2), ("EMAIL", 1),
                                             ("fail_closed:financial", 1), ("CARD", 1), ("IPV4", 1)])),
    ]

    def setUp(self):
        os.environ["REDACT_TEST_KEY"] = KEY
        os.environ["REDACT_TEST_KEY2"] = self.KEY2
        self.tmp = tempfile.TemporaryDirectory()
        (Path(self.tmp.name) / "roster.txt").write_text("Alice Synthetic\nBob Example\n", encoding="utf-8")

    def tearDown(self):
        os.environ.pop("REDACT_TEST_KEY", None)
        os.environ.pop("REDACT_TEST_KEY2", None)
        self.tmp.cleanup()

    def policy(self, rules):
        return R.parse_policy(policy_doc(**rules))

    def test_vectors(self):
        for name, prof, rules, dest, text, (want, counts) in self.VECTORS:
            with self.subTest(name):
                profile = R.Profile(prof, "t", Path(self.tmp.name))
                got, got_counts = R.redact_for(text, policy=self.policy(rules), destination=dest, profile=profile)
                self.assertEqual((got, list(got_counts.items())), (want, counts))
                spans = R.spans_for(text, policy=self.policy(rules), destination=dest, profile=profile)
                detections = {(s, e) for s, e, _ in R.find_spans(text, profile)}
                rebuilt, pos = [], 0
                for s, e, repl in spans:
                    self.assertGreaterEqual(s, pos)            # in order, non-overlapping
                    self.assertIn((s, e), detections)          # placed on the original text
                    rebuilt += [text[pos:s], repl]
                    pos = e
                self.assertEqual("".join(rebuilt) + text[pos:], want)

    def test_hmac_without_a_key_raises_through_both(self):
        policy = self.policy(self.HMAC)
        profile = R.Profile({"key_env": "REDACT_TEST_KEY_UNSET"})
        for fn in (R.redact_for, R.spans_for):
            with self.subTest(fn.__name__), self.assertRaises(R.RedactError):
                fn("alice.synthetic@example.test", policy=policy, destination="message", profile=profile)


class MovedToColumnActions(unittest.TestCase):
    def test_tokens_unchanged_after_move(self):
        # the Task 13 golden key and token
        os.environ["REDACT_GOLDEN_KEY"] = "0123456789abcdef0123456789abcdef"
        try:
            out, _ = R.redact_text("alice@example.com", {"mode": "token", "key_env": "REDACT_GOLDEN_KEY"})
        finally:
            os.environ.pop("REDACT_GOLDEN_KEY")
        self.assertEqual(out, "EMAIL_e2143b6a7492")

    def test_no_copy_survives_in_redact(self):
        for name in ("ACTIONS", "_norm_action", "generalize", "fake_value", "mask_value", "apply_action",
                     "load_classes", "FAKE_FIRST", "FAKE_LAST", "_tokenizer"):
            self.assertFalse(hasattr(R, name), name)
        self.assertFalse((HERE / "_tokenizer.py").exists())


class CliTextAndSelftest(unittest.TestCase):
    def test_redact_rehydrate_cli(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "p.txt").write_text("hello a.person@example.com", encoding="utf-8")
            code, _, _ = quiet(R.main, ["redact", "--in", str(d / "p.txt"), "--out", str(d / "r.txt"),
                                        "--vault", str(d / "v.json"), "--manifest", str(d / "m.json")])
            self.assertEqual(code, 0)
            self.assertEqual((d / "r.txt").read_text(encoding="utf-8"), "hello <EMAIL_1>")
            self.assertEqual(json.loads((d / "m.json").read_text(encoding="utf-8"))["counts"], {"EMAIL": 1})
            self.assertEqual(quiet(R.main, ["rehydrate", "--in", str(d / "r.txt"), "--vault", str(d / "v.json"),
                                            "--out", str(d / "back.txt")])[0], 0)
            self.assertEqual((d / "back.txt").read_text(encoding="utf-8"), "hello a.person@example.com")

    def test_placeholder_needs_vault_path(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "p.txt").write_text("a.person@example.com", encoding="utf-8")
            self.assertEqual(quiet(R.main, ["redact", "--in", str(Path(d) / "p.txt")])[0], 2)

    def test_selftest_passes(self):
        rows, ok = R.selftest()
        self.assertTrue(ok, [r for r in rows if not r["pass"]])
        self.assertEqual({r["detector"] for r in rows}, set(R.ALL))
        self.assertEqual(quiet(R.main, ["selftest"])[0], 0)


if __name__ == "__main__":
    unittest.main()
