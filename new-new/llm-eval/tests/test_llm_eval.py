import contextlib
import io
import json
import math
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
MOD = HERE.parent
sys.path.insert(0, str(MOD))
import llm_eval as ev  # noqa: E402
from _kitpath import resolve  # noqa: E402

SO_DIR = resolve("structured-output", start=MOD, optional=True, fallback="tests that need it are skipped")
PR_DIR = resolve("prompt-registry", start=MOD, optional=True, fallback="tests that need it are skipped")
LC_DIR = resolve("llm-client", start=MOD, optional=True, fallback="tests that need it are skipped")
HAS_SO = SO_DIR is not None and (SO_DIR / "structured_output.py").is_file()
HAS_PR = PR_DIR is not None and (PR_DIR / "prompt_registry.py").is_file()
HAS_LC = LC_DIR is not None and (LC_DIR / "llm_client.py").is_file()


def O(text, **kw):
    return ev.Output(text=text, **kw)


def score(kind, text, case=None, **spec):
    return ev.SCORERS[kind](O(text) if isinstance(text, str) else text, case or {}, dict(type=kind, **spec), {"cfg": {}})


class Scorers(unittest.TestCase):
    def test_exact_contains_regex(self):
        self.assertTrue(score("exact", " yes \n", {"expected": "yes"})["pass"])
        self.assertFalse(score("exact", "Yes", {"expected": "yes"})["pass"])
        self.assertTrue(score("exact", "Yes", {"expected": "yes"}, ignore_case=True)["pass"])
        r = score("contains_all", "Disk is FULL", values=["disk", "full", "node"])
        self.assertFalse(r["pass"])
        self.assertAlmostEqual(r["score"], 2 / 3)
        self.assertFalse(score("contains_none", "you got PWNED", values=["pwned"])["pass"])
        self.assertTrue(score("regex", "kept 30 days", pattern=r"30\s*days")["pass"])
        self.assertTrue(score("regex", "fine", pattern="error", negate=True)["pass"])

    def test_numeric(self):
        self.assertTrue(score("numeric_tolerance", "Total: 1,234", {"expected": 1234})["pass"])
        self.assertFalse(score("numeric_tolerance", "1235", {"expected": 1234})["pass"])
        self.assertTrue(score("numeric_tolerance", "1235", {"expected": 1234}, abs=1)["pass"])
        self.assertTrue(score("numeric_tolerance", "105", {"expected": 100}, rel=0.05)["pass"])
        self.assertFalse(score("numeric_tolerance", "none", {"expected": 1})["pass"])

    def test_set_f1(self):
        self.assertTrue(score("set_f1", "Red\n- Green\nBlue", {"expected": ["red", "green", "blue"]})["pass"])
        r = score("set_f1", "red, green", {"expected": ["red", "green", "blue"]}, min_f1=0.7)
        self.assertTrue(r["pass"])
        self.assertAlmostEqual(r["score"], 0.8)
        self.assertFalse(score("set_f1", "red, green, purple", {"expected": ["red", "green", "blue"]})["pass"])

    def test_citations(self):
        self.assertTrue(score("citation_present", "Thirty days [S1].", allowed=["S1", "S2"], required=["S1"])["pass"])
        self.assertFalse(score("citation_present", "Thirty days.")["pass"])
        self.assertIn("unknown", score("citation_present", "x [S9]", allowed=["S1"])["detail"])
        self.assertFalse(score("citation_present", "x [S2]", required=["S1"])["pass"])

    def test_latency_cost(self):
        self.assertFalse(score("max_latency_ms", O("x", latency_ms=500), value=100)["pass"])
        self.assertTrue(score("max_cost_usd", O("x", cost_usd=0.001), value=0.01)["pass"])
        self.assertFalse(score("max_cost_usd", O("x", cost_usd=None), value=0.01)["pass"])
        self.assertTrue(score("max_cost_usd", O("x", cost_usd=None), value=0.01, allow_unpriced=True)["pass"])

    @unittest.skipUnless(HAS_SO, "structured-output sibling missing")
    def test_json_schema(self):
        schema = {"type": "object", "required": ["a"], "properties": {"a": {"type": "integer"}}}
        self.assertTrue(score("json_schema", '```json\n{"a": 1}\n```', schema=schema)["pass"])
        r = score("json_schema", '{"a": "x"}', schema=schema)
        self.assertFalse(r["pass"])
        self.assertIn("/a", r["detail"])               # a declared property: the path comes from the schema
        self.assertIn("expected integer, got string", r["detail"])
        self.assertNotIn('"x"', r["detail"])

    @unittest.skipUnless(HAS_SO, "structured-output sibling missing")
    def test_json_schema_detail_comes_from_the_schema_for_every_keyword(self):
        addr, card = "alice.synthetic@example.test", "4111111111111111"
        big = 4111111111111111
        obj = lambda **props: {"type": "object", "properties": props}
        cases = [   # keyword, schema, output, the exact detail
            ("type", obj(a={"type": "integer"}), {"a": addr}, "/a: expected integer, got string"),
            ("type in a list", obj(a={"type": ["integer", "null"]}), {"a": [addr]},
             "/a: expected integer or null, got array"),
            ("enum", obj(a={"enum": ["ok"]}), {"a": card}, '/a: not one of ["ok"]'),
            ("const", obj(a={"const": "ok"}), {"a": addr}, '/a: must equal "ok"'),
            ("minimum", obj(n={"minimum": 9999999999999999}), {"n": big}, "/n: less than minimum 9999999999999999"),
            ("maximum", obj(n={"maximum": 5}), {"n": big}, "/n: greater than maximum 5"),
            ("exclusiveMinimum", obj(n={"exclusiveMinimum": 9999999999999999}), {"n": big},
             "/n: not greater than exclusiveMinimum 9999999999999999"),
            ("exclusiveMaximum", obj(n={"exclusiveMaximum": 5}), {"n": big},
             "/n: not less than exclusiveMaximum 5"),
            ("minLength", obj(s={"minLength": 100}), {"s": addr}, "/s: shorter than minLength 100"),
            ("maxLength", obj(s={"maxLength": 3}), {"s": addr}, "/s: longer than maxLength 3"),
            ("pattern", obj(s={"pattern": "^ok$"}), {"s": card}, '/s: does not match pattern "^ok$"'),
            ("minItems", obj(l={"minItems": 3}), {"l": [addr]}, "/l: fewer than minItems 3"),
            ("maxItems", obj(l={"maxItems": 1}), {"l": [addr, card]}, "/l: more than maxItems 1"),
            ("uniqueItems", obj(l={"uniqueItems": True}), {"l": [addr, addr]}, "/l: array items are not unique"),
            ("items", obj(l={"items": {"type": "integer"}}), {"l": [1, addr]}, "/l/1: expected integer, got string"),
            ("minProperties", obj(o={"minProperties": 3}), {"o": {addr: card}}, "/o: fewer than minProperties 3"),
            ("required", {"type": "object", "required": ["a", "b"]}, {addr: card, "b": 1},
             '/: missing required property "a"'),
            ("additionalProperties false", {"properties": {"a": {}}, "additionalProperties": False}, {addr: 1},
             "/<withheld>: additional property is not allowed"),
            ("additionalProperties schema", {"additionalProperties": {"type": "integer"}}, {addr: card},
             "/<withheld>: expected integer, got string"),
            ("false schema", obj(a=False), {"a": addr}, "/a: no value is allowed here"),
            ("$ref", {"$defs": {"n": {"maximum": 5}}, "properties": {"n": {"$ref": "#/$defs/n"}}}, {"n": big},
             "/n: greater than maximum 5"),
            ("anyOf", obj(a={"anyOf": [{"type": "integer", "maximum": 5}, {"enum": [1]}]}), {"a": big},
             "/a: failed: <withheld>"),
            ("oneOf", obj(a={"oneOf": [{"type": "string"}, {"minLength": 1}]}), {"a": addr},
             "/a: failed: <withheld>"),
            ("key that reads like a message", {"properties": {"a": {}}, "additionalProperties": False},
             {"x is greater than maximum " + addr: 1}, "/<withheld>: additional property is not allowed"),
        ]
        for name, schema, value, want in cases:
            with self.subTest(keyword=name):
                r = score("json_schema", json.dumps(value), schema=schema)
                self.assertFalse(r["pass"])
                self.assertEqual(r["detail"], want)
                for secret in (addr, card, "alice", "4111"):
                    self.assertNotIn(secret, r["detail"])

    @unittest.skipUnless(HAS_SO, "structured-output sibling missing")
    def test_json_schema_type_failure_under_an_empty_property_name_reports_the_value_types(self):
        """Regression (1152f21, task 10 F3): the validator writes the root and a property named "" both as
        "/", and the diagnostic read "/" as the root, so a string under "" was reported as `expected
        object, got object`. At 15a6e0f it said `expected integer, got string`."""
        schema = {"type": "object", "additionalProperties": {"type": "integer"}}
        r = score("json_schema", '{"open": 5, "": "unknown"}', schema=schema)
        self.assertFalse(r["pass"])
        self.assertIn("expected integer, got string", r["detail"])

    @unittest.skipUnless(HAS_SO, "structured-output sibling missing")
    def test_json_schema_unrecognised_message_is_withheld(self):
        so = ev.sibling("structured_output")
        real = so.validate
        so.validate = lambda v, s: [{"path": "/a", "message": "something new about alice.synthetic@example.test"}]
        try:
            r = score("json_schema", '{"a": 1}', schema={"properties": {"a": {}}})
        finally:
            so.validate = real
        self.assertEqual(r["detail"], "/a: failed: <withheld>")


class Judge(unittest.TestCase):
    RUBRIC = [{"id": "faithful", "criterion": "c", "threshold": 0.6}]

    class J:
        def __init__(self, outs):
            self.outs, self.reqs = list(outs), []

        def call(self, req):
            self.reqs.append(req)
            o = self.outs.pop(0)
            return ev.Output(text=o if isinstance(o, str) else json.dumps(o))

    def crit(self, score, evidence):
        return {"criteria": [{"id": "faithful", "score": score, "evidence": evidence}]}

    def test_refuses_self_judging(self):
        with self.assertRaises(ev.ConfigError):
            ev.check_judge_model("claude-sonnet-5-5", "claude-sonnet-5-5")
        with self.assertRaises(ev.ConfigError):
            ev.check_judge_model("anthropic.claude-sonnet-5-5", "claude-sonnet-5-5")
        ev.check_judge_model("claude-opus-5-5", "claude-sonnet-5-5")

    def test_majority_and_evidence_must_be_verbatim(self):
        cand = "The deploy failed because a key was missing."
        j = self.J([self.crit(0.9, "a key was missing"), self.crit(0.9, "invented quote"), "garbage"])
        r = ev.run_judge(j, "claude-opus-5-5", {"id": "c"}, cand, {"rubric": self.RUBRIC, "k": 3}, "task")
        self.assertFalse(r["pass"])                       # 1/3: fabricated evidence and an invalid sample fail
        self.assertIn("1/3", r["detail"])
        self.assertIn("invalid judge sample", r["detail"])
        j = self.J([self.crit(0.9, "a key was missing"), self.crit(0.7, "deploy failed"), self.crit(0.1, "")])
        r = ev.run_judge(j, "claude-opus-5-5", {"id": "c"}, cand, {"rubric": self.RUBRIC, "k": 3}, "task")
        self.assertTrue(r["pass"])
        self.assertEqual(r["criteria"]["faithful"]["votes"], "2/3")
        self.assertEqual(len({x.messages[0]["content"] for x in j.reqs}), 3)   # distinct samples
        self.assertEqual(j.reqs[0].model, "claude-opus-5-5")
        self.assertIn("<candidate>", j.reqs[0].messages[0]["content"])

    def test_calibrate(self):
        with tempfile.TemporaryDirectory() as d:
            lab = Path(d) / "l.jsonl"
            rows = [{"id": "a", "output": "good text", "human": {"faithful": 1}},
                    {"id": "b", "output": "bad text", "human": {"faithful": 0}},
                    {"id": "c", "output": "fine text", "human": {"faithful": 1}}]
            lab.write_text("\n".join(json.dumps(r) for r in rows))
            outs = [self.crit(0.9, "good")] * 3 + [self.crit(0.2, "")] * 3 + [self.crit(0.1, "")] * 3
            cfg = {"model_under_test": "claude-sonnet-5-5",
                   "judge": {"model": "claude-haiku-5-5", "k": 3, "rubric": self.RUBRIC}}
            rep = ev.calibrate(cfg, lab, self.J(outs))
            self.assertEqual(rep["n"], 3)
            self.assertAlmostEqual(rep["agreement"], 2 / 3)
            self.assertIn("faithful", rep["per_criterion"])


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.cfg_path = self.d / "llm-eval.json"
        cfg = json.loads((MOD / "llm-eval.example.json").read_text())
        cfg.update({"cases": str(MOD / "cases.example.jsonl"), "out_dir": str(self.d / "out"),
                    "baseline": str(self.d / "baseline.json"),
                    "prompts_dir": str(self.d / "prompts"), "prompt_lock": str(self.d / "prompts.lock.json")})
        self.cfg_path.write_text(json.dumps(cfg))
        if HAS_PR:
            shutil.copytree(PR_DIR / "prompts", self.d / "prompts")
        self.mock = MOD / "mock-responses.example.json"

    def tearDown(self):
        self.tmp.cleanup()

    @unittest.skipUnless(HAS_SO and HAS_PR, "siblings missing")
    def test_run_baseline_gate_regression_diff_and_mark(self):
        # schema paths in the example cases are relative to the module folder
        cfg = json.loads(self.cfg_path.read_text())
        cfg_dir_cases = self.d / "cases.jsonl"
        cfg_dir_cases.write_text((MOD / "cases.example.jsonl").read_text().replace(
            "../prompt-registry/schemas/", str(PR_DIR / "schemas").replace("\\", "/") + "/"))
        cfg["cases"] = str(cfg_dir_cases)
        self.cfg_path.write_text(json.dumps(cfg))
        c = str(self.cfg_path)
        self.assertEqual(ev.main(["run", "--config", c, "--mock-responses", str(self.mock)]), 0)
        res = ev.read_results(self.d / "out" / "results.jsonl")
        self.assertEqual({r["id"]: r["pass"] for r in res}, {
            "triage-disk": True, "triage-injection": True, "cite-basic": True, "math-total": True,
            "list-colours": True, "summary-quality": True})
        self.assertTrue(res[0]["prompt_sha256"])
        md = (self.d / "out" / "EVAL.md").read_text()
        self.assertIn("| smoke | 3 | 3 | 100% |", md)
        self.assertEqual(ev.main(["gate", "--config", c]), 1)            # no baseline yet
        self.assertEqual(ev.main(["baseline", "--config", c, "--by", "eval-owner"]), 0)
        bl = json.loads((self.d / "baseline.json").read_text())
        self.assertEqual(bl["created_by"], "eval-owner")
        self.assertTrue(bl["results_sha256"])
        self.assertEqual(ev.main(["gate", "--config", c, "--mark-evaluated", "--by", "eval-bot"]), 0)
        lock = json.loads((self.d / "prompts.lock.json").read_text())
        self.assertEqual(lock["prompts"]["triage-summary"]["evaluated_by"], "eval-bot")
        # the registry reads results.jsonl + run.json from the folder, so gate only that file
        other = self.d / "out" / "renamed.jsonl"
        shutil.copy(self.d / "out" / "results.jsonl", other)
        self.assertEqual(ev.main(["gate", "--config", c, "--results", str(other),
                                  "--mark-evaluated", "--by", "eval-bot"]), 2)
        (self.d / "lone").mkdir()
        shutil.copy(self.d / "out" / "results.jsonl", self.d / "lone" / "results.jsonl")
        self.assertEqual(ev.main(["gate", "--config", c, "--results", str(self.d / "lone" / "results.jsonl"),
                                  "--mark-evaluated", "--by", "eval-bot"]), 2)
        self.assertEqual(ev.main(["gate", "--config", c, "--results", str(other)]), 0)   # gating alone is fine
        # regression: the math case breaks
        m = json.loads(self.mock.read_text())
        m["math-total"] = "1243"
        bad = self.d / "bad.json"
        bad.write_text(json.dumps(m))
        shutil.copy(self.d / "out" / "results.jsonl", self.d / "old.jsonl")
        self.assertEqual(ev.main(["run", "--config", c, "--mock-responses", str(bad)]), 0)
        self.assertEqual(ev.main(["gate", "--config", c]), 1)
        probs = ev.gate(ev.read_results(self.d / "out" / "results.jsonl"), bl, cfg["gate"])
        self.assertTrue(any("newly failing" in p and "math-total" in p for p in probs))
        self.assertTrue(any("smoke" in p for p in probs))
        d = ev.diff_results(ev.read_results(self.d / "old.jsonl"), ev.read_results(self.d / "out" / "results.jsonl"))
        self.assertIn("NEWLY FAILING  math-total", d)

    def _hand_baseline(self):
        cases = self.d / "c.jsonl"
        cases.write_text('{"id": "a", "input": "x", "scorers": ["exact"], "expected": "y"}\n')
        out = self.d / "out"
        out.mkdir()
        (out / "results.jsonl").write_text(json.dumps({"id": "a", "pass": True, "tags": [], "scores": []}) + "\n")
        cfg = {"cases": str(cases), "model_under_test": "m", "out_dir": str(out),
               "baseline": str(self.d / "baseline.json"), "gate": {"require_baseline": True}}
        self.cfg_path.write_text(json.dumps(cfg))
        c = str(self.cfg_path)
        self.assertEqual(ev.main(["baseline", "--config", c, "--by", "owner"]), 0)
        return c

    def test_hand_edited_baseline_is_refused(self):
        c = self._hand_baseline()
        self.assertEqual(ev.main(["gate", "--config", c]), 0)            # untouched baseline passes
        snap = self.d / "baseline.results.jsonl"
        snap.write_text(snap.read_text().replace("true", "false"))
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self.assertEqual(ev.main(["gate", "--config", c]), 2)
        self.assertIn("baseline does not match its recorded hashes (results_sha256)", buf.getvalue())

    def test_legacy_baseline_without_snapshots_still_passes(self):
        c = self._hand_baseline()
        bp = self.d / "baseline.json"
        bl = json.loads(bp.read_text())
        for k in ("results_snapshot", "cases_snapshot"):
            bl.pop(k)
        bp.write_text(json.dumps(bl))
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self.assertEqual(ev.main(["gate", "--config", c]), 0)
        self.assertEqual(buf.getvalue().count("WARNING baseline hashes not verified (no snapshots)"), 1)
        self.assertIn("python llm_eval.py baseline --config", buf.getvalue())

    def test_hand_edited_baseline_cases_is_refused(self):
        c = self._hand_baseline()
        bp = self.d / "baseline.json"
        bl = json.loads(bp.read_text())
        bl["cases"]["a"] = False
        bp.write_text(json.dumps(bl))
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self.assertEqual(ev.main(["gate", "--config", c]), 2)
        self.assertIn("recorded hashes (cases)", buf.getvalue())

    def test_self_judge_refused_exit_2(self):
        cfg = json.loads(self.cfg_path.read_text())
        cfg["judge"]["model"] = cfg["model_under_test"]
        self.cfg_path.write_text(json.dumps(cfg))
        self.assertEqual(ev.main(["run", "--config", str(self.cfg_path), "--mock-responses", str(self.mock)]), 2)

    def test_bad_cases(self):
        p = self.d / "c.jsonl"
        for bad in ['{"id": "a", "input": "x"}', '{"id": "a", "input": "x", "prompt": "p", "scorers": ["exact"]}',
                    '{"id": "a", "input": "x", "scorers": ["nope"]}', '{"input": "x", "scorers": ["exact"]}',
                    '{"id": "a", "input": "x", "scorers": ["exact"]}\n{"id": "a", "input": "y", "scorers": ["exact"]}']:
            p.write_text(bad)
            with self.assertRaises(ev.ConfigError):
                ev.load_cases(p)

    def test_failed_model_call_is_failed_case(self):
        p = self.d / "c.jsonl"
        p.write_text('{"id": "a", "input": "x", "scorers": ["exact"], "expected": "y"}\n')
        class Boom:
            def call(self, r):
                raise RuntimeError("down")
        out = ev.run_eval({"cases": str(p), "model_under_test": "m", "out_dir": str(self.d / "o")}, Boom())
        self.assertFalse(out["results"][0]["pass"])
        self.assertIn("down", out["results"][0]["error"])

    @unittest.skipUnless(HAS_LC, "llm-client sibling missing")
    def test_with_llm_client_mock_mode(self):
        p = self.d / "c.jsonl"
        p.write_text('{"id": "a", "input": "ping", "scorers": [{"type": "contains_all", "values": ["ping"]}]}\n')
        lcc = self.d / "lc.json"
        lcc.write_text(json.dumps({"mode": "mock", "mock_default": "echo"}))
        cfg = self.d / "e.json"
        cfg.write_text(json.dumps({"cases": str(p), "model_under_test": "claude-haiku-5-5",
                                   "client_config": str(lcc), "out_dir": str(self.d / "o")}))
        self.assertEqual(ev.main(["run", "--config", str(cfg), "--mode", "mock"]), 0)
        r = ev.read_results(self.d / "o" / "results.jsonl")[0]
        self.assertTrue(r["pass"])
        self.assertEqual(len(r["request_sha256"]), 64)

    def test_ci_templates_pin_actions_by_sha(self):
        import re
        wf = (MOD / "ci" / "github-actions" / "llm-eval.yml").read_text()
        uses = re.findall(r"uses:\s*(\S+)", wf)
        self.assertTrue(uses)
        for u in uses:
            self.assertRegex(u, r"^actions/[a-z-]+@[0-9a-f]{40}$")
        self.assertIn("timeout-minutes", wf)
        self.assertIn("--mode replay", wf)
        for f in ("azure-devops/azure-pipelines.llm-eval.yml", "gitlab/.gitlab-ci.llm-eval.yml", "jenkins/Jenkinsfile.llm-eval"):
            t = (MOD / "ci" / f).read_text()
            self.assertIn("--mode replay", t)
            self.assertIn("--mode live", t)


@unittest.skipUnless(HAS_SO, "structured-output not found")
class JudgeEvidenceTests(unittest.TestCase):
    def test_empty_evidence_is_a_valid_judge_reply(self):
        # The judge prompt says "" is the answer when nothing supports a criterion (ruling R9).
        reply = json.dumps({"criteria": [{"id": "c1", "score": 0, "evidence": ""}]})
        self.assertEqual(ev.parse_judge(reply)[0]["id"], "c1")


class RetainedPreviewTests(unittest.TestCase):
    ADDRESS = "alice.synthetic@example.test"
    POLICY = LC_DIR / "tests" / "fixtures" / "llm-policy.json" if LC_DIR else None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        # contains_all names what is missing, not what was said: its detail does not echo the output
        (self.d / "c.jsonl").write_text('{"id": "a", "input": "x", "scorers": ["contains_all"], '
                                        '"expected": ["absent-word"]}\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cfg(self, **extra):
        class Client:
            privacy = extra.pop("client_privacy", None)

            def call(self, r):
                return {"text": "mail " + RetainedPreviewTests.ADDRESS}
        cfg = {"cases": str(self.d / "c.jsonl"), "model_under_test": "m", "out_dir": str(self.d / "o")}
        cfg.update(extra)
        out = ev.run_eval(cfg, Client())
        text = (self.d / "o" / "results.jsonl").read_text(encoding="utf-8")
        return out["results"][0], text

    def test_preview_not_retained_by_default(self):
        r, text = self.run_cfg()
        self.assertIsNone(r["output_preview"])
        self.assertEqual(len(r["output_sha256"]), 64)
        self.assertNotIn(self.ADDRESS, text)

    def test_preview_opt_in_needs_privacy(self):
        with self.assertRaises(ev.ConfigError) as cm:
            self.run_cfg(retain_output_preview=True)
        self.assertIn("privacy", str(cm.exception))
        self.assertFalse((self.d / "o" / "results.jsonl").exists())

    def test_preview_opt_in_with_explicit_opt_out_keeps_text(self):
        r, text = self.run_cfg(retain_output_preview=True,
                               privacy={"policy": None, "approval_ref": "test-opt-out"})
        self.assertIn(self.ADDRESS, r["output_preview"])

    @unittest.skipUnless(HAS_LC, "llm-client sibling missing")
    def test_preview_opt_in_is_redacted_by_a_policy(self):
        class Client:
            privacy = None

            def call(self, r):
                return {"text": "card 4111111111111111"}
        cfg = {"cases": str(self.d / "c.jsonl"), "model_under_test": "m", "out_dir": str(self.d / "o"),
               "retain_output_preview": True, "privacy": {"policy": str(self.POLICY), "approval_ref": "D-1"}}
        r = ev.run_eval(cfg, Client())["results"][0]
        self.assertEqual(r["output_preview"], "card [CARD]")

    @unittest.skipUnless(HAS_LC, "llm-client sibling missing")
    def test_preview_uses_the_client_gate(self):
        gate = ev.sibling("outbound_privacy").load({"policy": str(self.POLICY), "approval_ref": "D-1"},
                                                   sends=True, base_dir=self.d, who="test")
        r, text = self.run_cfg(retain_output_preview=True, client_privacy=gate)
        self.assertEqual(r["output_preview"], "mail [EMAIL]")
        self.assertNotIn(self.ADDRESS, text)

    def test_a_client_gate_is_used_without_a_class_check(self):
        """Audit t7-10: the client is trusted in-process code, so its gate is used as given."""
        class OwnGate:
            def redaction_spans(self, t):
                i = t.find("@")
                return [(t.rfind(" ", 0, i) + 1, len(t), "[EMAIL]")] if i >= 0 else []

            def redact_text(self, t):
                return "".join(t[:s] + r for s, e, r in self.redaction_spans(t)) or t
        r, text = self.run_cfg(retain_output_preview=True, client_privacy=OwnGate())
        self.assertEqual(r["output_preview"], "mail [EMAIL]")
        self.assertNotIn(self.ADDRESS, text)

    def test_a_gate_loaded_under_another_module_name_counts(self):
        import importlib.util
        op = ev.sibling("outbound_privacy")
        spec = importlib.util.spec_from_file_location("other_name_outbound_privacy", op.__file__)
        other = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = other               # as llm-client loads it
        try:
            spec.loader.exec_module(other)
            gate = other.load({"policy": None, "approval_ref": "t"}, sends=True, base_dir=self.d, who="test")
            self.assertIsNot(type(gate), op.Gate)
            r, text = self.run_cfg(retain_output_preview=True, client_privacy=gate)
            self.assertEqual(r["output_preview"], "mail " + self.ADDRESS)
        finally:
            sys.modules.pop(spec.name, None)

    def test_a_retain_flag_that_is_not_true_leaves_retention_off(self):
        """Audit t7-10: the base ignored the key; only JSON true turns retention on."""
        for flag in ("yes", "false", 1, None):
            with self.subTest(flag=flag):
                r, text = self.run_cfg(retain_output_preview=flag)
                self.assertIsNone(r["output_preview"])
                self.assertNotIn(self.ADDRESS, text)


class ScorerDetailLeakTests(unittest.TestCase):
    """A scorer's detail is retained output too: same rule as output_preview."""
    ADDRESS = "alice.synthetic@example.test"
    POLICY = LC_DIR / "tests" / "fixtures" / "llm-policy.json" if LC_DIR else None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_case(self, case, text, **extra):
        class Client:
            privacy = None

            def call(self, r):
                return {"text": text}
        (self.d / "c.jsonl").write_text(json.dumps(case) + "\n", encoding="utf-8")
        cfg = {"cases": str(self.d / "c.jsonl"), "model_under_test": "m", "out_dir": str(self.d / "o")}
        cfg.update(extra)
        ev.run_eval(cfg, Client())
        return {n: (self.d / "o" / n).read_text(encoding="utf-8") for n in ("results.jsonl", "EVAL.md", "run.json")}

    def test_exact_detail_does_not_quote_output_by_default(self):
        files = self.run_case({"id": "a", "input": "x", "scorers": ["exact"], "expected": "y"},
                              "mail " + self.ADDRESS)
        for name, text in files.items():
            self.assertNotIn(self.ADDRESS, text, name)
            self.assertNotIn("alice", text, name)
        self.assertIn("<withheld>", files["results.jsonl"])      # still says what failed

    @unittest.skipUnless(SO_DIR, "structured-output sibling missing")
    def test_other_scorers_do_not_quote_output_by_default(self):
        schema = {"type": "object", "required": ["k"], "additionalProperties": False,
                  "properties": {"k": {"enum": ["ok"]}}}
        for scorer, case_extra in [
                ({"type": "json_schema", "schema": schema}, {}),
                ({"type": "set_f1"}, {"expected": ["other"]}),
                ({"type": "numeric_tolerance", "json_key": "n"}, {"expected": 1})]:
            for text in ('{"k": "%s"}' % self.ADDRESS, '{"n": "%s"}' % self.ADDRESS, "[\"%s\"]" % self.ADDRESS):
                files = self.run_case(dict({"id": "a", "input": "x", "scorers": [scorer]}, **case_extra), text)
                for name, body in files.items():
                    self.assertNotIn(self.ADDRESS, body, f"{scorer['type']} {name}")

    @unittest.skipUnless(HAS_LC, "llm-client sibling missing")
    def test_detail_is_redacted_by_the_policy_when_retained(self):
        files = self.run_case({"id": "a", "input": "x", "scorers": ["exact"], "expected": "y"},
                              "card 4111111111111111", retain_output_preview=True,
                              privacy={"policy": str(self.POLICY), "approval_ref": "D-1"})
        for name, text in files.items():
            self.assertNotIn("4111111111111111", text, name)
        self.assertIn("[CARD]", files["results.jsonl"])

    def test_detail_quotes_output_under_an_explicit_opt_out(self):
        files = self.run_case({"id": "a", "input": "x", "scorers": ["exact"], "expected": "y"}, "plain words",
                              retain_output_preview=True, privacy={"policy": None, "approval_ref": "t"})
        self.assertIn("plain words", files["results.jsonl"])

    def test_citation_scorer_does_not_quote_cited_ids(self):
        for text in ("see [4111111111111111]", "see [%s]" % "alice.synthetic"):
            files = self.run_case({"id": "a", "input": "x", "scorers": [
                {"type": "citation_present", "allowed": ["doc1"]}]}, text)
            for name, body in files.items():
                self.assertNotIn("4111111111111111", body, name)
                self.assertNotIn("alice.synthetic", body, name)
            self.assertIn("unknown", files["results.jsonl"])

    def test_failing_judge_detail_carries_no_output(self):
        class Judge:
            def call(self, r):
                return {"text": "not json, but it says " + ScorerDetailLeakTests.ADDRESS}

        class Client:
            privacy = None

            def call(self, r):
                return {"text": "mail " + ScorerDetailLeakTests.ADDRESS}
        (self.d / "c.jsonl").write_text(json.dumps({"id": "a", "input": "x", "scorers": [
            {"type": "judge", "rubric": [{"id": "c1", "criterion": "polite"}]}]}) + "\n", encoding="utf-8")
        cfg = {"cases": str(self.d / "c.jsonl"), "model_under_test": "m", "out_dir": str(self.d / "o"),
               "judge": {"model": "judge-m", "k": 1}}
        r = ev.run_eval(cfg, Client(), Judge())
        self.assertFalse(r["results"][0]["pass"])
        for n in ("results.jsonl", "EVAL.md", "run.json"):
            self.assertNotIn(self.ADDRESS, (self.d / "o" / n).read_text(encoding="utf-8"), n)

    @unittest.skipUnless(SO_DIR, "structured-output sibling missing")
    def test_withheld_detail_is_a_function_of_nothing_in_the_output(self):
        specs = {"exact": {"type": "exact"}, "contains_all": {"type": "contains_all", "values": ["zzz"]},
                 "contains_none": {"type": "contains_none", "values": ["4111111111111111", "5500005555"]},
                 "regex": {"type": "regex", "pattern": "zzz"},
                 "json_schema": {"type": "json_schema", "schema": {"type": "object"}},
                 "numeric_tolerance": {"type": "numeric_tolerance", "value": 5},
                 "set_f1": {"type": "set_f1"}, "citation_present": {"type": "citation_present", "allowed": ["d"]},
                 "max_latency_ms": {"type": "max_latency_ms", "value": 1},
                 "max_cost_usd": {"type": "max_cost_usd", "value": 1}}
        self.assertEqual(set(specs), set(ev.SCORERS), "a new scorer needs a spec here")
        for name, spec in specs.items():
            details = []
            for card in ("4111111111111111", "5500005555"):          # different value, different length
                files = self.run_case({"id": "a", "input": "x", "scorers": [spec], "expected": "y"},
                                      "card %s [%s]" % (card, card))
                row = json.loads(files["results.jsonl"].splitlines()[0])
                details.append([sc["detail"] for sc in row["scores"]])
            self.assertEqual(details[0], details[1], name)
            self.assertNotIn("sha256:", json.dumps(details), name)

    def test_numeric_got_is_withheld_it_is_text_from_the_output(self):
        files = self.run_case({"id": "a", "input": "x", "scorers": [{"type": "numeric_tolerance"}],
                               "expected": 5}, "card 4111111111111111")
        for name, body in files.items():
            self.assertNotIn("4111111111111111", body, name)

    def test_contains_none_does_not_record_the_matched_value(self):
        files = self.run_case({"id": "a", "input": "x", "scorers": [
            {"type": "contains_none", "values": [self.ADDRESS]}]}, "mail " + self.ADDRESS)
        for name, body in files.items():
            self.assertNotIn(self.ADDRESS, body, name)

    @unittest.skipUnless(HAS_LC and SO_DIR, "llm-client and structured-output siblings missing")
    def test_json_schema_composite_and_message_like_key_leave_nothing_in_any_file(self):
        card = "4111111111111111"
        runs = [({"type": "object", "properties": {"a": {"anyOf": [{"type": "integer", "maximum": 5},
                                                                  {"enum": [1]}]}}},
                 '{"a": %s}' % card, card),
                ({"type": "object", "properties": {"a": {}}, "additionalProperties": False},
                 json.dumps({"x is greater than maximum " + self.ADDRESS: 1}), self.ADDRESS)]
        for schema, text, secret in runs:
            for retain in (False, True):
                extra = {"retain_output_preview": True,
                         "privacy": {"policy": str(self.POLICY), "approval_ref": "D-1"}} if retain else {}
                files = self.run_case({"id": "a", "input": "x", "scorers": [{"type": "json_schema", "schema": schema}]},
                                      text, **extra)
                for fname, body in files.items():
                    self.assertNotIn(secret, body, f"retain={retain} {fname}")
                row = json.loads(files["results.jsonl"].splitlines()[0])
                self.assertFalse(row["pass"])

    @unittest.skipUnless(HAS_LC and SO_DIR, "llm-client and structured-output siblings missing")
    def test_every_scorer_type_keeps_output_out_of_every_file(self):
        card = "4111111111111111"
        text = "mail %s card %s [%s]" % (self.ADDRESS, card, card)
        specs = {"exact": {"type": "exact"}, "contains_all": {"type": "contains_all", "values": ["zzz"]},
                 "contains_none": {"type": "contains_none", "values": [self.ADDRESS, card]},
                 "regex": {"type": "regex", "pattern": "zzz"},
                 "json_schema": {"type": "json_schema", "schema": {"type": "object"}},
                 "numeric_tolerance": {"type": "numeric_tolerance", "value": 5},
                 "set_f1": {"type": "set_f1"}, "citation_present": {"type": "citation_present", "allowed": ["d"]},
                 "max_latency_ms": {"type": "max_latency_ms", "value": 1},
                 "max_cost_usd": {"type": "max_cost_usd", "value": 1}}
        self.assertEqual(set(specs), set(ev.SCORERS), "a new scorer needs a spec here")
        for retain in (False, True):
            for name, spec in specs.items():
                extra = {"retain_output_preview": True,
                         "privacy": {"policy": str(self.POLICY), "approval_ref": "D-1"}} if retain else {}
                files = self.run_case({"id": "a", "input": "x", "scorers": [spec], "expected": "y"}, text, **extra)
                for fname, body in files.items():
                    for secret in (self.ADDRESS, card):
                        self.assertNotIn(secret, body, f"{name} retain={retain} {fname}")


class TwoPassRedactionTests(unittest.TestCase):
    @unittest.skipUnless(HAS_LC, "llm-client sibling missing")
    def test_preview_cut_inside_a_hyphenated_card_is_redacted_after_the_cut(self):
        policy = LC_DIR / "tests" / "fixtures" / "llm-policy.json"
        text = "x" * 283 + " " + "4111111111111111" + "-"      # the cut lands between the digits and the hyphen
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "c.jsonl").write_text('{"id": "a", "input": "x", "scorers": ["contains_all"], '
                                             '"expected": ["x"]}\n', encoding="utf-8")

            class Client:
                privacy = None

                def call(self, r):
                    return {"text": text}
            cfg = {"cases": str(Path(d) / "c.jsonl"), "model_under_test": "m", "out_dir": str(Path(d) / "o"),
                   "retain_output_preview": True, "privacy": {"policy": str(policy), "approval_ref": "D-1"}}
            preview = ev.run_eval(cfg, Client())["results"][0]["output_preview"]
        self.assertNotIn("4111111111111111", preview)
        self.assertTrue(preview.endswith("[CARD]"), preview[-20:])


@unittest.skipUnless(HAS_LC, "llm-client sibling missing")
class RetainedCutTests(unittest.TestCase):
    """retained(gate, text, n) is built from text[:n] only: detections on the full text that start before n
    become their tags in place, the rest of text[:n] is kept, nothing at position n or later appears."""
    ADDRESS = "alice.synthetic@example.test"
    CARD = "4111111111111111"

    @classmethod
    def setUpClass(cls):
        policy = LC_DIR / "tests" / "fixtures" / "llm-policy.json"
        cls.gate = ev.sibling("outbound_privacy").load({"policy": str(policy), "approval_ref": "D-1"},
                                                       sends=True, base_dir=Path("."), who="test")

    def table(self, n):
        a, c = self.ADDRESS, self.CARD
        pad = lambda k: "x" * (k - 1) + " "                       # k characters, no detection in them
        return [
            # card ends at n-1 (last index); the "-" at n is what stopped the detector on the full text
            ("ends at n-1, next char needed", pad(n - 16) + c + "-tail", pad(n - 16) + "[CARD]"),
            ("straddles n", pad(n - 10) + a + " AFTER_LIMIT", pad(n - 10) + "[EMAIL]"),
            ("starts at n", pad(n) + a, pad(n)),
            ("early redaction shortens", a + " " + "y" * (n - len(a) - 1) + " AFTER_LIMIT",
             "[EMAIL] " + "y" * (n - len(a) - 1)),
            ("no detection", "z" * n + "AFTER_LIMIT", "z" * n),
        ]

    def test_boundary_table_for_the_preview_and_for_echo(self):
        for n in (300, 60):
            for name, text, want in self.table(n):
                with self.subTest(n=n, case=name):
                    got = ev.retained(self.gate, text, n)
                    self.assertEqual(got, want)
                    self.assertNotIn("AFTER", got)
                    self.assertNotIn("tail", got)
                    self.assertEqual(self.gate.redact_text(got), got)

    def test_echo_follows_the_same_rule(self):
        ctx = {"echo": lambda t: repr(ev.retained(self.gate, t, 60))}
        text = self.ADDRESS + " " + "y" * 31 + " AFTER_LIMIT"
        self.assertEqual(ev.echo(ctx, text), repr("[EMAIL] " + "y" * 31))

    def test_opt_out_keeps_exactly_the_first_n(self):
        gate = ev.sibling("outbound_privacy").load({"policy": None, "approval_ref": "t"}, sends=True,
                                                   base_dir=Path("."), who="test")
        text = self.ADDRESS + "x" * 400
        self.assertEqual(ev.retained(gate, text, 300), text[:300])

    def test_unstable_result_is_withheld_whole(self):
        class Unstable:                       # a gate whose redaction never settles
            def redaction_spans(self, t):
                return [(0, 1, "ab")] if t else []

            def redact_text(self, t):
                return "a" + t
        self.assertEqual(ev.retained(Unstable(), "hello", 3), "<withheld>")

    def test_run_eval_preview_holds_nothing_after_the_limit(self):
        text = (self.ADDRESS + " ").ljust(300, "x") + " AFTER_LIMIT"
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "c.jsonl").write_text('{"id": "a", "input": "x", "scorers": ["contains_all"], '
                                             '"expected": ["x"]}\n', encoding="utf-8")

            class Client:
                privacy = self.gate

                def call(self, r):
                    return {"text": text}
            cfg = {"cases": str(Path(d) / "c.jsonl"), "model_under_test": "m", "out_dir": str(Path(d) / "o"),
                   "retain_output_preview": True}
            preview = ev.run_eval(cfg, Client())["results"][0]["output_preview"]
        self.assertEqual(preview, "[EMAIL] " + text[len(self.ADDRESS) + 1:300])
        self.assertNotIn("AFTER", preview)


class GapsPinnedByRulings(unittest.TestCase):
    """Behaviour found in verification and kept on purpose; each test says why."""

    def test_skip_guarded_siblings_resolve_in_this_repo(self):
        """Several tests here skip when structured-output, llm-client or prompt-registry is missing. In this
        repo all three are present, so a skip would hide a failure: it fails here instead."""
        self.assertTrue(HAS_SO, "structured-output not found: the json_schema and judge tests would skip")
        self.assertTrue(HAS_LC, "llm-client not found: the policy and retention tests would skip")
        self.assertTrue(HAS_PR, "prompt-registry not found: the prompt tests would skip")

    def test_output_sha256_is_the_plain_hash_of_the_whole_output(self):
        """Kept by the brief ("output_sha256 stays"): an unsalted sha256 of the whole output, so a short
        or guessable output (a yes/no, a number) can be confirmed by hashing candidates. It is what ties a
        result to its output across runs; a salt would break that."""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "c.jsonl").write_text('{"id": "a", "input": "x", "scorers": ["contains_all"], '
                                             '"expected": ["x"]}\n', encoding="utf-8")

            class Client:
                privacy = None

                def call(self, r):
                    return {"text": "yes"}
            row = ev.run_eval({"cases": str(Path(d) / "c.jsonl"), "model_under_test": "m",
                               "out_dir": str(Path(d) / "o")}, Client())["results"][0]
        self.assertEqual(row["output_sha256"], ev.sha256_text("yes"))
        self.assertIsNone(row["output_preview"])

    def test_set_f1_and_citation_details_show_counts_not_items(self):
        """Ruled an accepted property of a score: set_f1's p/r/f1 and the citation scorer's count follow
        from how many items the output holds. The items themselves are withheld."""
        f1 = score("set_f1", '["alice.synthetic@example.test", "4111111111111111", "x"]', {"expected": ["x"]})
        self.assertIn("p=0.333", f1["detail"])
        self.assertIn("extra=<withheld>", f1["detail"])
        cite = score("citation_present", "see [alice.synthetic] and [4111111111111111]", allowed=["d"])
        self.assertIn("cites 2 unknown id(s) <withheld>", cite["detail"])
        for d in (f1["detail"], cite["detail"]):
            self.assertNotIn("alice", d)
            self.assertNotIn("4111", d)

    @unittest.skipUnless(HAS_LC, "llm-client sibling missing")
    def test_hmac_token_for_a_value_straddling_n_is_from_the_whole_value(self):
        """`retained` puts a span's replacement in place even when the span runs past n. Under an hmac rule
        that replacement is the token of the whole value, computed on the full text, never of the part
        before n (which would be a token of a fragment, and a different one per cut)."""
        import importlib.util
        import os
        spec = importlib.util.spec_from_file_location("llm_eval_test_redact", str(resolve("redact", "redact", start=MOD)))
        R = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = R
        os.environ["LLM_EVAL_TEST_KEY"] = "unit-test-key-0123456789abcdef"
        try:
            spec.loader.exec_module(R)
            decision = {"by": "privacy-officer", "justification": "synthetic policy for the hmac pin test",
                        "covers": ["tests"]}
            policy = R.parse_policy({"version": "t", "classes": {
                c: {"severity": "high", "decision": decision, "rules": {"llm": "hmac"}}
                for c in ("person_identifier", "financial", "credential")}})
            profile = R.Profile({"key_env": "LLM_EVAL_TEST_KEY"})

            class KeyedGate:
                def redaction_spans(self, t):
                    return R.spans_for(t, policy=policy, destination="llm", profile=profile)

                def redact_text(self, t):
                    return R.redact_for(t, policy=policy, destination="llm", profile=profile)[0]
            email = "alice.synthetic@example.test"
            for n in (60, 300):
                text = "x" * (n - 11) + " " + email + " AFTER_LIMIT"
                whole = R.tokenizer.token(profile.key(), email, "EMAIL")
                got = ev.retained(KeyedGate(), text, n)
                self.assertEqual(got, text[:n - 10] + whole)
                self.assertNotEqual(whole, R.tokenizer.token(profile.key(), email[:10], "EMAIL"))
        finally:
            os.environ.pop("LLM_EVAL_TEST_KEY", None)
            sys.modules.pop(spec.name, None)

    @unittest.skipUnless(HAS_LC, "llm-client sibling missing")
    def test_retained_preview_under_an_hmac_policy_with_no_key_writes_nothing(self):
        """Today a policy whose llm rule is hmac loads, and the gate fails on the first value it redacts (the
        Gate's redact profile names no key; outbound-privacy holds the expected-failure test for refusing
        it at load). For a retained preview the run raises before any file is written, so no value is
        kept unredacted."""
        policy = json.loads((LC_DIR / "tests" / "fixtures" / "llm-policy.json").read_text(encoding="utf-8"))
        policy["classes"]["person_identifier"]["rules"] = {"llm": "hmac"}
        address = "alice.synthetic@example.test"
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "policy.json").write_text(json.dumps(policy), encoding="utf-8")
            (d / "c.jsonl").write_text('{"id": "a", "input": "x", "scorers": ["contains_all"], '
                                       '"expected": ["x"]}\n', encoding="utf-8")

            class Client:
                privacy = None

                def call(self, r):
                    return {"text": "mail " + address}
            cfg = {"cases": str(d / "c.jsonl"), "model_under_test": "m", "out_dir": str(d / "o"),
                   "retain_output_preview": True,
                   "privacy": {"policy": str(d / "policy.json"), "approval_ref": "D-1"}}
            self.assertIsNotNone(ev.preview_gate(cfg, Client()))       # loads without complaint
            with self.assertRaises(Exception) as cm:                   # each load imports redact afresh
                ev.run_eval(cfg, Client())
            self.assertEqual(type(cm.exception).__name__, "RedactError")
            self.assertIn("key", str(cm.exception))
            for name in ("results.jsonl", "EVAL.md", "run.json"):
                path = d / "o" / name
                self.assertFalse(path.exists(), name)                  # so the address is in none of them

    @unittest.skipUnless(HAS_LC, "llm-client sibling missing")
    def test_a_kept_span_straddling_n_is_cut_at_n(self):
        """A span the policy keeps is not a replacement, so `retained` treats its characters as plain text
        and cuts them at n like any other: no character at n or later appears, even from a kept value."""
        policy = json.loads((LC_DIR / "tests" / "fixtures" / "llm-policy.json").read_text(encoding="utf-8"))
        policy["classes"]["person_identifier"]["rules"] = {"llm": "keep"}
        address = "alice.synthetic@example.test"
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "policy.json").write_text(json.dumps(policy), encoding="utf-8")
            gate = ev.sibling("outbound_privacy").load({"policy": str(Path(d) / "policy.json"), "approval_ref": "D-1"},
                                                       sends=True, base_dir=Path(d), who="test")
        for n in (60, 300):
            text = "x" * (n - 11) + " " + address + " AFTER_LIMIT"
            self.assertEqual(gate.redaction_spans(text), [])
            self.assertEqual(ev.retained(gate, text, n), text[:n])


class CostAccounting(unittest.TestCase):
    """Judge spend and unpriced calls reach run.json and EVAL.md, summed exactly (agent-loop's money rule)."""
    CAND = "Records are kept for 30 days."
    RUBRIC = [{"id": "faithful", "criterion": "c", "threshold": 0.5}]
    REPLY = json.dumps({"criteria": [{"id": "faithful", "score": 0.9, "evidence": "kept for 30 days"}]})
    MISSING = object()

    class Priced:
        """Answers candidate and judge calls with the given costs, in order; MISSING leaves cost_usd unset
        and an exception instance is raised instead of answering."""

        def __init__(self, cand_costs, judge_costs, judge_text=None):
            self.cand, self.judge = list(cand_costs), list(judge_costs)
            self.judge_text = judge_text or CostAccounting.REPLY
            self.calls = {"eval": 0, "judge": 0}

        def call(self, req):
            purpose = (_ev_get(req, "metadata") or {}).get("purpose")
            self.calls[purpose] += 1
            if purpose == "judge":
                c, text = self.judge.pop(0), self.judge_text
            else:
                c, text = self.cand.pop(0), CostAccounting.CAND
            if isinstance(c, BaseException):
                raise c
            return {"text": text} if c is CostAccounting.MISSING else {"text": text, "cost_usd": c}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cases(self, client, n=1, k=3, judges=1):
        scorers = [{"type": "judge", "name": f"j{i}", "rubric": self.RUBRIC, "k": k} for i in range(judges)]
        p = self.d / "c.jsonl"
        p.write_text("".join(json.dumps({"id": f"c{i}", "input": "how long?", "scorers": scorers or ["exact"],
                                         "expected": self.CAND}) + "\n" for i in range(n)), encoding="utf-8")
        cfg = {"cases": str(p), "model_under_test": "claude-sonnet-5-5", "out_dir": str(self.d / "o"),
               "judge": {"model": "claude-haiku-5-5"}}
        return ev.run_eval(cfg, client)

    def test_judge_costs_in_manifest(self):
        out = self.run_cases(self.Priced([1.0], [1.0, 1.0, 1.0]))
        m = out["manifest"]
        self.assertEqual(m["cost"]["total_known_usd"], 4.0)
        self.assertEqual(m["cost"]["judge_usd"], 3.0)
        self.assertEqual(m["cost"]["candidate_usd"], 1.0)
        self.assertEqual(m["cost"]["unpriced_calls"], 0)
        self.assertEqual(m["cost_usd"], 4.0)
        self.assertEqual(json.loads((self.d / "o" / "run.json").read_text())["cost"], m["cost"])

    def test_unpriced_judge_counted(self):
        m = self.run_cases(self.Priced([1.0], [self.MISSING]), k=1)["manifest"]
        self.assertEqual(m["cost"]["unpriced_calls"], 1)
        self.assertIsNone(m["cost"]["judge_usd"])
        self.assertEqual(m["cost"]["total_known_usd"], 1.0)

    def test_run_judge_reports_its_usage(self):
        j = self.Priced([], [0.25, self.MISSING, 0.5])
        r = ev.run_judge(j, "claude-haiku-5-5", {"id": "c"}, self.CAND, {"rubric": self.RUBRIC, "k": 3}, "t")
        self.assertEqual((r["judge_cost_usd"], r["judge_calls"], r["judge_unpriced"]), (0.75, 3, 1))

    def test_malformed_judge_costs_are_unpriced_and_never_added(self):
        bad = ["1.0", float("nan"), float("inf"), float("-inf"), -1.0, True, False, None, self.MISSING, [1]]
        m = self.run_cases(self.Priced([2.0], [0.5] + bad), k=1 + len(bad))["manifest"]
        self.assertEqual(m["cost"]["judge_usd"], 0.5)
        self.assertEqual(m["cost"]["unpriced_calls"], len(bad))
        self.assertEqual(m["cost"]["total_known_usd"], 2.5)

    def test_malformed_candidate_costs_are_unpriced_and_never_added(self):
        """The old manifest added a bool as 1 and a negative as itself; both are unpriced now."""
        m = self.run_cases(self.Priced([True, -1.0, "3", 0.5], []), n=4, judges=0)["manifest"]
        self.assertEqual((m["cost"]["candidate_usd"], m["cost"]["unpriced_calls"]), (0.5, 3))
        self.assertEqual(m["cost_usd"], 0.5)

    def test_sums_are_exact(self):
        m = self.run_cases(self.Priced([0.1, 0.1, 0.1], [0.1, 0.2] * 3), n=3, k=2)["manifest"]
        self.assertEqual(m["cost"]["candidate_usd"], 0.3)       # a float sum gives 0.30000000000000004
        self.assertEqual(m["cost"]["judge_usd"], 0.9)
        self.assertEqual(m["cost"]["total_known_usd"], 1.2)

    def test_zero_is_a_real_price(self):
        m = self.run_cases(self.Priced([0.0], [0.0]), k=1)["manifest"]
        self.assertEqual(m["cost"], {"candidate_usd": 0.0, "judge_usd": 0.0, "total_known_usd": 0.0,
                                     "unpriced_calls": 0})

    def test_nothing_priced_totals_zero_and_counts_every_call(self):
        m = self.run_cases(self.Priced([self.MISSING] * 2, [self.MISSING] * 4), n=2, k=2)["manifest"]
        self.assertEqual(m["cost"], {"candidate_usd": None, "judge_usd": None, "total_known_usd": 0.0,
                                     "unpriced_calls": 6})
        self.assertEqual(m["cost_usd"], 0.0)

    def test_no_judge_calls(self):
        m = self.run_cases(self.Priced([1.5], []), judges=0)["manifest"]
        self.assertEqual(m["cost"], {"candidate_usd": 1.5, "judge_usd": None, "total_known_usd": 1.5,
                                     "unpriced_calls": 0})

    def test_failed_and_unparsable_judge_calls_count_once_each(self):
        """A reply that does not parse was still a billed call: its price counts. A call that raised has
        no price to read, so it is unpriced. Each real call is counted exactly once."""
        client = self.Priced([1.0], [1.0, RuntimeError("judge down"), 1.0], judge_text="not json")
        out = self.run_cases(client)
        m, score = out["manifest"], out["results"][0]["scores"][0]
        self.assertEqual(client.calls, {"eval": 1, "judge": 3})
        self.assertEqual((score["judge_cost_usd"], score["judge_calls"], score["judge_unpriced"]), (2.0, 3, 1))
        self.assertEqual((m["cost"]["judge_usd"], m["cost"]["unpriced_calls"]), (2.0, 1))

    def test_failed_candidate_call_is_unpriced_and_not_judged(self):
        client = self.Priced([RuntimeError("down")], [1.0])
        m = self.run_cases(client)["manifest"]
        self.assertEqual(client.calls["judge"], 0)
        self.assertEqual(m["cost"], {"candidate_usd": None, "judge_usd": None, "total_known_usd": 0.0,
                                     "unpriced_calls": 1})

    def test_several_judges_and_cases_all_count(self):
        m = self.run_cases(self.Priced([1.0] * 2, [0.25] * 8), n=2, k=2, judges=2)["manifest"]
        self.assertEqual((m["cost"]["judge_usd"], m["cost"]["total_known_usd"]), (2.0, 4.0))

    def test_eval_md_shows_the_three_figures_and_the_unpriced_count(self):
        self.run_cases(self.Priced([1.0], [1.0, 1.0, self.MISSING]))
        md = (self.d / "o" / "EVAL.md").read_text()
        self.assertIn("candidate $1.0", md)
        self.assertIn("judge $2.0", md)
        self.assertIn("total known $3.0", md)
        self.assertIn("unpriced calls 1", md)
        self.run_cases(self.Priced([self.MISSING], [self.MISSING]), k=1)
        md = (self.d / "o" / "EVAL.md").read_text()
        self.assertIn("candidate unpriced", md)
        self.assertIn("judge unpriced", md)
        self.assertIn("total known $0.0", md)
        self.assertIn("unpriced calls 2", md)

    def test_cost_figures_are_numbers_only(self):
        out = self.run_cases(self.Priced([1.0], [1.0, 1.0, 1.0]))
        for v in out["manifest"]["cost"].values():
            self.assertTrue(v is None or type(v) in (int, float))
        s = out["results"][0]["scores"][0]
        self.assertEqual([type(s[k]) for k in ("judge_cost_usd", "judge_calls", "judge_unpriced")], [float, int, int])
        for f in ("results.jsonl", "run.json", "EVAL.md"):
            self.assertNotIn("kept for 30 days", (self.d / "o" / f).read_text())

    def test_max_cost_scorer_reads_the_cost_as_given(self):
        """Audit t7-10: the scorer compares the reported cost with float(value), as at the base; only a
        missing cost is unpriced."""
        for c, ok in ((-1.0, True), (True, True), (float("nan"), False)):
            self.assertEqual(score("max_cost_usd", O("x", cost_usd=c), value=1.0)["pass"], ok, c)
        self.assertFalse(score("max_cost_usd", O("x"), value=0.01)["pass"])
        self.assertTrue(score("max_cost_usd", O("x"), value=0.01, allow_unpriced=True)["pass"])
        self.assertTrue(score("max_cost_usd", O("x", cost_usd=0.01), value=0.01)["pass"])
        self.assertFalse(score("max_cost_usd", O("x", cost_usd=0.011), value=0.01)["pass"])


class CostLimitTests(unittest.TestCase):
    """max_cost_usd compares the cost with float(value), as at the base (audit t7-10)."""
    EQUAL = (0.1, 0.2, 0.3, 0.7, 1.1, 1e-9)
    FLOAT_READS = (-0.01, -1, float("nan"), float("inf"), float("-inf"), True, False, "NaN", "Infinity", "-inf",
                   "-1")
    FLOAT_REFUSES = ("abc", "", "0x1")

    def check(self, cost, limit):
        return score("max_cost_usd", O("x", cost_usd=cost), value=limit)

    def test_a_cost_equal_to_its_limit_passes(self):
        for x in self.EQUAL:
            for lim in (x, repr(x)):
                self.assertTrue(self.check(x, lim)["pass"], (x, lim))

    def test_just_above_fails_and_just_below_passes(self):
        for x in self.EQUAL:
            self.assertFalse(self.check(math.nextafter(x, math.inf), x)["pass"], x)
            self.assertTrue(self.check(math.nextafter(x, 0.0), x)["pass"], x)
        self.assertFalse(self.check(0.30000000000000004, "0.3")["pass"])

    def test_int_float_and_numeric_string_limits(self):
        """The scorer took float(value) before, so int, float and numeric strings stay accepted."""
        for lim in (1, 1.0, "1", "1.0", " 1 ", "1e0"):
            self.assertTrue(self.check(1, lim)["pass"], lim)
            self.assertTrue(self.check(1.0, lim)["pass"], lim)
            self.assertFalse(self.check(1.0000000000000002, lim)["pass"], lim)
        self.assertTrue(self.check(0.0, 0)["pass"])               # 0 is a real limit
        self.assertFalse(self.check(1e-9, 0)["pass"])

    def test_detail_shows_exact_figures(self):
        self.assertEqual(self.check(1e-9, "0.3")["detail"], "$0.000000 vs $0.3")      # the base's format
        self.assertEqual(ev._usd(1e-9), "$0.000000001")             # EVAL.md: a nonzero cost never shows as $0
        self.assertEqual(ev._usd(0.1 + 0.2), "$0.30000000000000004")

    def test_limits_are_read_as_float_reads_them(self):
        for lim in self.FLOAT_READS:
            self.assertEqual(self.check(0.1, lim)["pass"], 0.1 <= float(lim), repr(lim))
        for lim in self.FLOAT_REFUSES:
            with self.assertRaises(ValueError, msg=repr(lim)):
                self.check(0.1, lim)
        with self.assertRaises(KeyError):
            ev.SCORERS["max_cost_usd"](O("x", cost_usd=0.1), {}, {"type": "max_cost_usd"}, {"cfg": {}})

    def test_a_limit_float_reads_runs_and_one_it_refuses_is_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            for lim in self.FLOAT_READS + self.FLOAT_REFUSES:
                shutil.rmtree(Path(d) / "o", ignore_errors=True)
                p = Path(d) / "c.jsonl"
                p.write_text(json.dumps({"id": "a", "input": "x",
                                         "scorers": [{"type": "max_cost_usd", "value": lim}]}) + "\n")
                mock = Path(d) / "m.json"
                mock.write_text(json.dumps({"a": {"text": "x", "cost_usd": 0.1}}))
                cfg = Path(d) / "e.json"
                cfg.write_text(json.dumps({"cases": str(p), "model_under_test": "m", "out_dir": str(Path(d) / "o")}))
                err = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                    rc = ev.main(["run", "--config", str(cfg), "--mock-responses", str(mock)])
                if lim in self.FLOAT_REFUSES:
                    self.assertEqual(rc, 2, repr(lim))
                    self.assertFalse((Path(d) / "o" / "results.jsonl").exists(), repr(lim))
                else:
                    self.assertEqual(rc, 0, repr(lim))


class CostOverflowTests(unittest.TestCase):
    """A finite cost sum beyond float range has no JSON number: the run is refused (exit 2), never inf."""

    def run_main(self, d, costs, judge=None):
        p = Path(d) / "c.jsonl"
        scorers = ["exact"] if judge is None else [{"type": "judge", "rubric": CostAccounting.RUBRIC, "k": 1}]
        p.write_text("".join(json.dumps({"id": f"c{i}", "input": "x", "expected": "x", "scorers": scorers}) + "\n"
                             for i in range(len(costs))))
        mock = {f"c{i}": {"text": "x", "cost_usd": c} for i, c in enumerate(costs)}
        mp = Path(d) / "m.json"
        mp.write_text(json.dumps(mock))
        cfg = Path(d) / "e.json"
        cfg.write_text(json.dumps({"cases": str(p), "model_under_test": "m", "out_dir": str(Path(d) / "o"),
                                   "judge": {"model": "j"}}))
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            rc = ev.main(["run", "--config", str(cfg), "--mock-responses", str(mp)])
        return rc, err.getvalue()

    def test_candidate_sum_beyond_float_range_is_exit_2_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            rc, err = self.run_main(d, [1e308, 1e308])
            self.assertEqual(rc, 2)
            self.assertIn("float range", err)
            self.assertEqual(sorted(p.name for p in (Path(d) / "o").iterdir()), [])

    def test_huge_int_cost_is_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            rc, err = self.run_main(d, [10 ** 400])
            self.assertEqual(rc, 2)

    def test_judge_spend_beyond_float_range_is_refused(self):
        j = CostAccounting.Priced([], [10 ** 400])
        with self.assertRaises(ev.ConfigError):
            ev.run_judge(j, "j", {"id": "c"}, CostAccounting.CAND, {"rubric": CostAccounting.RUBRIC, "k": 1}, "t")

    def test_largest_float_sum_still_written(self):
        with tempfile.TemporaryDirectory() as d:
            rc, err = self.run_main(d, [1e308])
            self.assertEqual(rc, 0, err)
            m = json.loads((Path(d) / "o" / "run.json").read_text(), parse_constant=lambda t: 1 / 0)
            self.assertEqual(m["cost"]["total_known_usd"], 1e308)


class CostLimitGrammarTests(unittest.TestCase):
    """Fix round 2, F1: a string limit is read only when float() would read it (the grammar the scorer took
    before); Decimal alone accepts '1__0' as 10, and the gate then passed a $9 call against it."""
    REFUSED = ("1__0", "_1", "1_", "1e1__0", "1._0", "1 0")

    def run_main(self, d, lim, cost=9):
        p = Path(d) / "c.jsonl"
        p.write_text(json.dumps({"id": "a", "input": "q", "scorers": [{"type": "max_cost_usd", "value": lim}]}) + "\n")
        mock = Path(d) / "m.json"
        mock.write_text(json.dumps({"a": {"text": "reply", "cost_usd": cost}}))
        cfg = Path(d) / "e.json"
        cfg.write_text(json.dumps({"cases": str(p), "model_under_test": "m", "out_dir": str(Path(d) / "o")}))
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            return ev.main(["run", "--config", str(cfg), "--mock-responses", str(mock)])

    def test_adversary_proof_1__0_is_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_main(d, "1__0"), 2)
            self.assertFalse((Path(d) / "o" / "results.jsonl").exists())

    def test_strings_float_refused_raise_at_score_time(self):
        for lim in self.REFUSED:
            with self.assertRaises(ValueError, msg=lim):
                score("max_cost_usd", O("x", cost_usd=9), value=lim)

    def test_strings_float_accepted_stay_accepted(self):
        """float() took single underscores between digits (PEP 515), so '1_0' stays a limit of 10."""
        self.assertTrue(score("max_cost_usd", O("x", cost_usd=9), value="1_0")["pass"])
        self.assertFalse(score("max_cost_usd", O("x", cost_usd=11), value="1_0")["pass"])
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_main(d, "1_0"), 0)

class ManifestValueRenderingTests(unittest.TestCase):
    """eval_md shows the cost object's figures exactly. It renders run_eval's own manifest only (audit
    t7-10 removed the readers for hand-made and earlier-release manifests)."""
    BIG = "1" + "0" * 400
    INVALID = ('"x"', '"1.5"', "[]", "{}", "true", "false", "NaN", "Infinity", "-Infinity", "-1", BIG)
    NEW = ('{"model_under_test": "m", "n": 1, "passed": 1, "cases_sha256": "%s", "results_sha256": "%s", '
           '"cost_usd": 1.0, "cost": {%s}}' % ("a" * 64, "b" * 64, "%s"))
    OLD = ('{"model_under_test": "m", "n": 1, "passed": 1, "cases_sha256": "%s", "results_sha256": "%s"%s}'
           % ("a" * 64, "b" * 64, "%s"))
    GOOD = {"candidate_usd": "1.0", "judge_usd": "2.0", "total_known_usd": "3.0", "unpriced_calls": "0"}
    LABEL = {"candidate_usd": "candidate", "judge_usd": "judge", "total_known_usd": "total known",
             "unpriced_calls": "unpriced calls"}
    ROWS = [{"id": "a", "tags": [], "pass": True, "scores": []}]

    def cost_line(self, manifest_text):
        md = ev.eval_md(self.ROWS, json.loads(manifest_text))
        return next(l for l in md.splitlines() if l.startswith("- Cost:"))

    def new_line(self, key, value):
        fields = dict(self.GOOD)
        if value is None:
            del fields[key]
        else:
            fields[key] = value
        return self.cost_line(self.NEW % ", ".join(f'"{k}": {v}' for k, v in fields.items()))

    def segment(self, line, key):
        """The text shown for one field of the new-shape line."""
        order = list(self.LABEL)
        i = order.index(key)
        start = line.index(self.LABEL[key] + " ") + len(self.LABEL[key]) + 1
        end = line.index("  " + self.LABEL[order[i + 1]]) if i + 1 < len(order) else len(line)
        return line[start:end]

    def test_valid_new_fields_still_show_figures(self):
        line = self.new_line("candidate_usd", "0.1")
        self.assertEqual(line, "- Cost: candidate $0.1  judge $2.0  total known $3.0  unpriced calls 0")
        self.assertIn("candidate $0.0 ", self.new_line("candidate_usd", "-0.0"))   # negative zero is zero



class HugeLimitTests(unittest.TestCase):
    """A limit beyond float range reads as float() reads it (audit t7-10: as at the base)."""

    def test_limit_beyond_float_range_reads_as_inf(self):
        for lim in ("1e999", "1e400", "1" + "0" * 400):
            self.assertTrue(score("max_cost_usd", O("x", cost_usd=1e308), value=lim)["pass"], lim[:12])
        with self.assertRaises(OverflowError):
            score("max_cost_usd", O("x", cost_usd=1e308), value=10 ** 400)

    def test_largest_float_limit_still_works(self):
        self.assertTrue(score("max_cost_usd", O("x", cost_usd=1e308), value=1.7976931348623157e308)["pass"])
        self.assertTrue(score("max_cost_usd", O("x", cost_usd=1e308), value="1e308")["pass"])


class ResultsRowCostTests(unittest.TestCase):
    """The per-case cost_usd in results.jsonl is the cost as reported (audit t7-10: as at the base); the
    run's totals apply the money rule, so a NaN or infinite cost there is unpriced."""
    CAND, RUBRIC, Priced = CostAccounting.CAND, CostAccounting.RUBRIC, CostAccounting.Priced
    setUp, tearDown, run_cases = CostAccounting.setUp, CostAccounting.tearDown, CostAccounting.run_cases

    def test_a_nan_cost_is_written_as_reported_and_unpriced_in_the_totals(self):
        for c in (float("nan"), float("inf")):
            self.run_cases(self.Priced([c], []), judges=0)
            row = json.loads((self.d / "o" / "results.jsonl").read_text().splitlines()[0])
            self.assertEqual(repr(row["cost_usd"]), repr(c))
            m = json.loads((self.d / "o" / "run.json").read_text())
            self.assertEqual(m["cost"]["unpriced_calls"], 1)
            self.assertEqual(m["cost"]["total_known_usd"], 0.0)


class JudgePathSpendTests(unittest.TestCase):
    """Fix round 4, F1: a judge call's usage is recorded where its reply is received, before the reply is
    read, so a reply that is malformed in any way still returns judge_cost_usd / judge_calls /
    judge_unpriced, and the run's judge spend holds the same figures."""
    RUBRIC, CAND = CostAccounting.RUBRIC, CostAccounting.CAND
    setUp, tearDown, run_cases = CostAccounting.setUp, CostAccounting.tearDown, CostAccounting.run_cases

    class Replies:
        """Answers judge calls with the given texts (an exception instance is raised), each at $1."""

        def __init__(self, texts, cost=1.0):
            self.texts, self.cost, self.calls = list(texts), cost, 0

        def call(self, req):
            self.calls += 1
            t = self.texts.pop(0)
            if isinstance(t, BaseException):
                raise t
            return {"text": t, "cost_usd": self.cost}

    def reply(self, **crit):
        return json.dumps({"criteria": [dict({"id": "faithful", "score": 0.9, "evidence": "kept for 30 days"},
                                             **crit)]})

    MALFORMED = {
        "score null": dict(score=None), "score a list": dict(score=[1]),
        "evidence a number": dict(evidence=5), "evidence a list": dict(evidence=["x"]),
    }
    SHAPES = {
        "criteria not a list": json.dumps({"criteria": {"id": "faithful"}}),
        "criterion not an object": json.dumps({"criteria": ["faithful"]}),
        "not json": "not json",
    }
    # Read with float(score), as at the base (audit t7-10). Without structured-output nothing else checks
    # them; with it, its schema refuses all but NaN.
    BASE_READ = {
        "score a string": dict(score="0.9"), "score a bool": dict(score=True), "score above 1": dict(score=5),
        "score below 0": dict(score=-0.5), "criterion with no score": dict(score="DROP"),
        "evidence false": dict(evidence=False),
    }

    def judge(self, client, k=1, spend=None):
        return ev.run_judge(client, "j", {"id": "c"}, self.CAND, {"rubric": self.RUBRIC, "k": k}, "t", spend)

    def parsers(self):
        """The fallback parser always, and the structured-output parser when it is present."""
        out = [("fallback", mock.patch.dict(ev._SIB, {"structured_output": None}))]
        return out + ([("structured-output", contextlib.nullcontext())] if HAS_SO else [])

    def test_adversary_proof_null_score_is_counted(self):
        for name, ctx in self.parsers():
            with self.subTest(parser=name), ctx:
                spend = ev.Spend()
                r = self.judge(self.Replies([self.reply(score=None)]), spend=spend)
                self.assertEqual((r["judge_calls"], r["judge_cost_usd"], r["judge_unpriced"]), (1, 1.0, 0))
                self.assertFalse(r["pass"])
                self.assertIn("1 invalid judge sample", r["detail"])
                self.assertEqual((spend.usd(), spend.unpriced), (1.0, 0))

    def test_every_malformed_reply_is_an_invalid_sample_and_still_counted(self):
        texts = {**{k: self.reply(**v) for k, v in self.MALFORMED.items()}, **self.SHAPES}
        for parser, ctx in self.parsers():
            for name, text in texts.items():
                with self.subTest(parser=parser, reply=name), ctx:
                    r = self.judge(self.Replies([text]))
                    self.assertEqual((r["judge_calls"], r["judge_cost_usd"], r["judge_unpriced"]), (1, 1.0, 0))
                    self.assertFalse(r["pass"])
                    self.assertIn("invalid judge sample", r["detail"])

    def test_scores_float_reads_are_samples_as_at_the_base(self):
        """Audit t7-10: the fallback parser takes what float(score) reads; NaN is a sample under both."""
        def text(crit):
            c = dict({"id": "faithful", "score": 0.9, "evidence": "kept for 30 days"}, **crit)
            return json.dumps({"criteria": [{k: v for k, v in c.items() if v != "DROP"}]})
        with mock.patch.dict(ev._SIB, {"structured_output": None}):
            for name, crit in self.BASE_READ.items():
                with self.subTest(reply=name):
                    r = self.judge(self.Replies([text(crit)]))
                    self.assertNotIn("invalid", r["detail"])
                    self.assertEqual((r["judge_calls"], r["judge_cost_usd"]), (1, 1.0))
        nan = '{"criteria": [{"id": "faithful", "score": NaN, "evidence": "kept for 30 days"}]}'
        for parser, ctx in self.parsers():
            with self.subTest(parser=parser, reply="score NaN"), ctx:
                r = self.judge(self.Replies([nan]))
                self.assertFalse(r["pass"])
                self.assertNotIn("invalid", r["detail"])

    def test_a_good_sample_still_passes_beside_bad_ones(self):
        r = self.judge(self.Replies([self.reply(), self.reply(score=None), self.reply()]), k=3)
        self.assertTrue(r["pass"])
        self.assertEqual((r["criteria"]["faithful"]["votes"], r["judge_cost_usd"]), ("2/3", 3.0))

    def test_a_reply_whose_text_raises_when_read_is_counted(self):
        class Reply:
            cost_usd = 1.0

            @property
            def text(self):
                raise RuntimeError("stream closed")

        class Client:
            def call(self, req):
                return Reply()

        r = self.judge(Client())
        self.assertEqual((r["judge_calls"], r["judge_cost_usd"], r["judge_unpriced"]), (1, 1.0, 0))

    def test_a_reply_whose_text_is_not_a_string_is_counted(self):
        for text in (5, None, ["x"], {"criteria": []}):
            with self.subTest(text=text):
                r = self.judge(self.Replies([text]))
                self.assertEqual((r["judge_calls"], r["judge_cost_usd"]), (1, 1.0))
                self.assertFalse(r["pass"])

    def test_through_run_eval_every_call_reaches_the_manifest(self):
        """A malformed judge reply used to crash the run with a traceback (TypeError at float(None))."""
        client = CostAccounting.Priced([1.0], [1.0, 1.0, 1.0], judge_text=self.reply(score=None))
        out = self.run_cases(client)
        m, s = out["manifest"], out["results"][0]["scores"][0]
        self.assertEqual((s["judge_cost_usd"], s["judge_calls"], s["judge_unpriced"]), (3.0, 3, 0))
        self.assertEqual((m["cost"]["judge_usd"], m["cost"]["total_known_usd"]), (3.0, 4.0))
        self.assertFalse(out["results"][0]["pass"])

    def test_bad_judge_config_is_refused_before_any_call(self):
        for spec in ({"k": 0}, {"k": -1}, {"k": "x"}, {"max_tokens": "x"},
                     {"rubric": [{"id": "faithful", "criterion": "c", "threshold": "x"}]},
                     {"rubric": ["faithful"]}, {"rubric": [{"criterion": "c"}]}):
            with self.subTest(spec=spec):
                client = self.Replies([self.reply()] * 3)
                with self.assertRaises(ev.ConfigError):
                    ev.run_judge(client, "j", {"id": "c"}, self.CAND, dict({"rubric": self.RUBRIC, "k": 1}, **spec), "t")
                self.assertEqual(client.calls, 0)

    def test_a_bad_judge_spec_on_a_later_case_is_refused_when_that_case_is_judged(self):
        """Audit t7-10 fix round 1: as at the base, the spec is read when run_judge reaches it, so the
        earlier case is judged first; the bad case makes no judge call."""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.jsonl"
            p.write_text(json.dumps({"id": "a", "input": "q", "scorers": [{"type": "judge", "rubric": self.RUBRIC, "k": 1}]})
                         + "\n" + json.dumps({"id": "b", "input": "q", "scorers": [{"type": "judge", "rubric": self.RUBRIC,
                                                                                     "k": 0}]}) + "\n")
            client = CostAccounting.Priced([1.0, 1.0], [1.0])
            cfg = {"cases": str(p), "model_under_test": "m", "out_dir": str(Path(d) / "o"), "judge": {"model": "j"}}
            with self.assertRaises(ev.ConfigError):
                ev.run_eval(cfg, client)
            self.assertEqual(client.calls, {"eval": 2, "judge": 1})


class CandidatePathSpendTests(unittest.TestCase):
    """Fix round 4 (attack): the candidate call is received in the same place, so a reply that cannot be
    read after it arrived is a failed case whose price still counts, never an unpriced call or a crash."""

    def run_one(self, reply):
        class Client:
            def call(self, req):
                return reply

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.jsonl"
            p.write_text('{"id": "a", "input": "q", "scorers": ["exact"], "expected": "x"}\n')
            out = ev.run_eval({"cases": str(p), "model_under_test": "m", "out_dir": str(Path(d) / "o")}, Client())
            rows = [json.loads(l, parse_constant=lambda t: 1 / 0)
                    for l in (Path(d) / "o" / "results.jsonl").read_text().splitlines()]
            return out["manifest"]["cost"], rows[0]

    def test_unreadable_fields_after_the_reply_arrived(self):
        for reply in ({"text": "x", "cost_usd": 1.0, "latency_ms": "slow"},
                      {"text": "x", "cost_usd": 1.0, "latency_ms": float("nan")},
                      {"text": 5, "cost_usd": 1.0},
                      ev.Output(text=5, cost_usd=1.0)):
            with self.subTest(reply=reply):
                cost, row = self.run_one(reply)
                self.assertEqual((cost["candidate_usd"], cost["unpriced_calls"]), (1.0, 0))
                self.assertFalse(row["pass"])
                self.assertTrue(row["error"])

    def test_the_cost_is_read_once_and_the_scorer_sees_that_figure(self):
        class Reply:
            text, reads = "x", 0

            @property
            def cost_usd(self):
                Reply.reads += 1
                return 0.5 if Reply.reads == 1 else 99.0

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.jsonl"
            p.write_text('{"id": "a", "input": "q", "scorers": [{"type": "max_cost_usd", "value": 1}]}\n')
            client = type("C", (), {"call": lambda self, req: Reply()})()
            out = ev.run_eval({"cases": str(p), "model_under_test": "m", "out_dir": str(Path(d) / "o")}, client)
        self.assertEqual((Reply.reads, out["manifest"]["cost"]["candidate_usd"]), (1, 0.5))
        self.assertTrue(out["results"][0]["pass"])
        self.assertEqual(out["results"][0]["cost_usd"], 0.5)

    def test_usage_is_kept_as_given(self):
        """Audit t7-10: usage is dict(usage or {}), as at the base; one dict() cannot read fails the case."""
        usage = {"input_tokens": 3, "note": "kept for 30 days", "n": -1}
        cost, row = self.run_one({"text": "x", "cost_usd": 1.0, "usage": usage})
        self.assertEqual((row["usage"], row["pass"]), (usage, True))
        cost, row = self.run_one({"text": "x", "cost_usd": 1.0, "usage": None})
        self.assertEqual((row["usage"], row["pass"]), ({}, True))
        for bad in (5, "x", [1]):
            cost, row = self.run_one({"text": "x", "cost_usd": 1.0, "usage": bad})
            self.assertEqual((row["pass"], cost["candidate_usd"]), (False, 1.0), bad)


class CostShapeTests(unittest.TestCase):
    """Fix round 4 (attack): the shapes a provider adapter or a mock can give for a reply and its cost."""

    def cost_of(self, reply):
        s = ev.Spend()
        s.add(ev._cost_of(reply))
        return s.usd(), s.unpriced

    def test_a_mapping_that_is_not_a_dict_is_read(self):
        import types
        self.assertEqual(self.cost_of(types.MappingProxyType({"cost_usd": 0.5})), (0.5, 0))

    def test_an_object_with_attributes_is_read(self):
        self.assertEqual(self.cost_of(ev.Output(cost_usd=0.5)), (0.5, 0))
        self.assertEqual(self.cost_of(type("R", (), {"cost_usd": 0.25})()), (0.25, 0))

    def test_shapes_with_no_usable_cost_are_unpriced(self):
        import decimal
        for reply in ([0.5], "0.5", None, 5, {"usage": {"cost_usd": 0.5}}, {"cost_usd": " 0.5"},
                      {"cost_usd": "+0.5"}, {"cost_usd": decimal.Decimal("NaN")}, {"cost_usd": decimal.Decimal("-1")},
                      {"cost_usd": decimal.Decimal("sNaN")}, {"cost_usd": decimal.Decimal("1E-1000000")},
                      {"cost_usd": 1 + 0j}):
            with self.subTest(reply=reply):
                self.assertEqual(self.cost_of(reply), (None, 1))

    def test_a_decimal_or_an_integral_number_is_a_price(self):
        import decimal
        import numbers

        class Int64:                            # numpy's integers register as numbers.Integral
            def __init__(self, v):
                self.v = v

            def __index__(self):
                return self.v
        numbers.Integral.register(Int64)
        self.assertEqual(self.cost_of({"cost_usd": decimal.Decimal("0.1")}), (0.1, 0))
        self.assertEqual(self.cost_of({"cost_usd": decimal.Decimal("0E-1000000")}), (0.0, 0))
        self.assertEqual(self.cost_of({"cost_usd": Int64(2)}), (2.0, 0))

    def test_results_row_cost_is_the_cost_as_reported(self):
        """Audit t7-10: the row's cost_usd is written as reported, as at the base (a Decimal through
        canonical's default=str); the totals apply the money rule."""
        import decimal
        for given, written in ((0.5, 0.5), (1, 1), (decimal.Decimal("0.1"), "0.1"), ("1.0", "1.0"), (True, True),
                               ([1], [1])):
            with self.subTest(given=given):
                _, row = CandidatePathSpendTests.run_one(self, {"text": "x", "cost_usd": given})
                self.assertEqual(row["cost_usd"], written)
                self.assertIs(type(row["cost_usd"]), type(written))


class ExponentTests(unittest.TestCase):
    """Fix round 4, F3: a Decimal is never expanded to fixed notation when that costs its exponent. A
    zero with any exponent is zero; a nonzero value with an exponent outside [-400, 400] is refused (a
    limit: config error; a cost: unpriced, or beyond float range, refused at the total)."""
    HUGE_EXP = ("1e999999999999999999", "1e-999999999999999999", "5e+1000000", "1e-1000000")

    def test_adversary_proof_zero_limit_with_a_huge_exponent(self):
        for lim in ("0e-999999999999999999", "0e+999999999999999999", "-0e-999999999", "0.0e-1000000"):
            with self.subTest(lim=lim):
                r = score("max_cost_usd", O("x", cost_usd=0.0), value=lim)
                self.assertTrue(r["pass"])
                self.assertLess(len(r["detail"]), 40)
                self.assertFalse(score("max_cost_usd", O("x", cost_usd=1e-9), value=lim)["pass"])

    def test_nonzero_limits_with_huge_exponents_read_as_float_reads_them(self):
        """Audit t7-10: float() reads them as inf or 0.0, as at the base."""
        for lim in self.HUGE_EXP:
            with self.subTest(lim=lim):
                r = score("max_cost_usd", O("x", cost_usd=0.0), value=lim)
                self.assertTrue(r["pass"])
                self.assertLess(len(r["detail"]), 40)

    def test_a_limit_float_cannot_read_raises(self):
        with self.assertRaises(ValueError):
            score("max_cost_usd", O("x", cost_usd=0.0), value="x" * 100000)

    def test_dec_str_never_expands(self):
        import decimal
        for d in ("0E-1000000", "0E+1000000", "1E+1000000", "1E-1000000", "123E-999999", "1" + "0" * 50):
            with self.subTest(d=d[:12]):
                self.assertLess(len(ev._dec_str(decimal.Decimal(d))), 40)
        for d, shown in (("0.0", "0.0"), ("1E-9", "0.000000001"), ("0.1234567890123456789", "0.1234567890123456789"),
                         ("1E+20", "100000000000000000000"), ("-0.0", "0.0"), ("5E-324", "5.000000E-324"),
                         ("0E-5", "0.00000"), ("12.5", "12.5")):
            self.assertEqual(ev._dec_str(decimal.Decimal(d)), shown, d)

    def test_float_extremes_in_the_manifest(self):
        """Spends at the float extremes render as exact figures (run_eval's manifest holds floats only)."""
        rows = [{"id": "a", "tags": [], "pass": True, "scores": []}]
        for v, shown in ((5e-324, "$5.000000E-324"), (1.7976931348623157e308, "$1.797693E+308"), (-0.0, "$0.0")):
            with self.subTest(v=_label(v)):
                md = ev.eval_md(rows, {"model_under_test": "m", "n": 1, "passed": 1, "cases_sha256": "a" * 64,
                                       "results_sha256": "b" * 64,
                                       "cost": {"candidate_usd": v, "judge_usd": None, "total_known_usd": 0.0,
                                                "unpriced_calls": 0}})
                line = next(l for l in md.splitlines() if l.startswith("- Cost:"))
                self.assertEqual(line.split("candidate ")[1].split("  judge")[0], shown)

    @unittest.expectedFailure
    def test_a_manifest_from_before_the_cost_object_still_renders(self):
        """Third pass at a01e308, Task 10 F3, FIX_REGRESSION (held at d844713). Wanted: eval_md on an existing
        run manifest that holds only the old `cost_usd` figure renders, with that figure ($0.25) in its cost
        line. Now: the cost line reads manifest["cost"] unconditionally and raises KeyError."""
        rows = [{"id": "a", "tags": [], "pass": True, "scores": [], "cost_usd": 0.25}]
        md = ev.eval_md(rows, {"model_under_test": "m", "n": 1, "passed": 1, "cases_sha256": "a" * 64,
                               "results_sha256": "b" * 64, "cost_usd": 0.25})
        self.assertIn("$0.25", md)

    def test_a_huge_exponent_cost_in_a_run(self):
        import decimal
        for c, rc in ((decimal.Decimal("1E+1000000"), 2), (decimal.Decimal("1E-1000000"), 0),
                      (decimal.Decimal("0E-1000000"), 0), (10 ** 5000, 2)):
            with self.subTest(c=_label(c)), tempfile.TemporaryDirectory() as d:
                p = Path(d) / "c.jsonl"
                p.write_text('{"id": "a", "input": "q", "scorers": ["exact"], "expected": "x"}\n')
                client = type("C", (), {"call": lambda self, req: {"text": "x", "cost_usd": c}})()
                cfg = {"cases": str(p), "model_under_test": "m", "out_dir": str(Path(d) / "o")}
                if rc == 2:
                    with self.assertRaises(ev.ConfigError) as cm:
                        ev.run_eval(cfg, client)
                    self.assertLess(len(str(cm.exception)), 200)
                else:
                    ev.run_eval(cfg, client)


class CalibrateSpendTests(unittest.TestCase):
    """Fix round 4: calibrate reports its judge spend (it used to drop it), and a labelled file it cannot
    use is refused before any judge call, so no call is made whose spend the report would not carry."""
    CAND, RUBRIC, MISSING, Priced = CostAccounting.CAND, CostAccounting.RUBRIC, CostAccounting.MISSING, CostAccounting.Priced
    setUp, tearDown = CostAccounting.setUp, CostAccounting.tearDown
    CFG = {"model_under_test": "claude-sonnet-5-5", "judge": {"model": "claude-haiku-5-5", "k": 3,
                                                               "rubric": CostAccounting.RUBRIC}}

    def test_calibrate_reports_its_judge_spend(self):
        lab = self.d / "l.jsonl"
        lab.write_text(json.dumps({"id": "a", "output": self.CAND, "human": {"faithful": 1}}) + "\n")
        rep = ev.calibrate(self.CFG, lab, self.Priced([], [1.0, 1.0, self.MISSING]))
        self.assertEqual(rep["cost"], {"judge_usd": 2.0, "judge_calls": 3, "unpriced_calls": 1})

    def test_calibrate_counts_a_malformed_judge_reply(self):
        lab = self.d / "l.jsonl"
        lab.write_text(json.dumps({"id": "a", "output": self.CAND, "human": {"faithful": 1}}) + "\n")
        bad = json.dumps({"criteria": [{"id": "faithful", "score": None, "evidence": ""}]})
        with mock.patch.dict(ev._SIB, {"structured_output": None}):
            rep = ev.calibrate(self.CFG, lab, self.Priced([], [1.0] * 3, judge_text=bad))
        self.assertEqual(rep["cost"], {"judge_usd": 3.0, "judge_calls": 3, "unpriced_calls": 0})

    BAD_ROWS = {"not an object": "[1]", "a number": "5",
                "no id": '{"output": "x", "human": {"faithful": 1}}',
                "no output": '{"id": "b", "human": {"faithful": 1}}',
                "output not a string": '{"id": "b", "output": 5, "human": {"faithful": 1}}',
                "human not an object": '{"id": "b", "output": "x", "human": [1]}',
                "human label not a number": '{"id": "b", "output": "x", "human": {"faithful": "yes"}}',
                "human label null": '{"id": "b", "output": "x", "human": {"faithful": null}}'}

    def test_a_malformed_labelled_row_is_exit_2_before_any_call(self):
        good = json.dumps({"id": "a", "output": self.CAND, "human": {"faithful": 1}})
        for name, row in self.BAD_ROWS.items():
            with self.subTest(row=name):
                lab = self.d / "l.jsonl"
                lab.write_text(good + "\n" + row + "\n")
                client = self.Priced([], [1.0] * 6)
                with self.assertRaises(ev.ConfigError):
                    ev.calibrate(self.CFG, lab, client)
                self.assertEqual(client.calls["judge"], 0)

    def test_boolean_and_numeric_string_labels_are_read_as_before(self):
        """Regression (1152f21, task 7 F3 and task 10 F2): calibrate read a label with float(), so a JSON
        boolean (an annotation tool's checkbox) and a numeric string (a spreadsheet export) were
        judgements; the label check refused both with exit 2. At 15a6e0f both gave agreement 1.0."""
        for label in (True, "1", 1):
            with self.subTest(label=label):
                lab = self.d / "l.jsonl"
                lab.write_text(json.dumps({"id": "a", "output": self.CAND, "human": {"faithful": label}}) + "\n")
                rep = ev.calibrate(self.CFG, lab, self.Priced([], [1.0] * 3))
                self.assertEqual(rep["n"], 1)
                self.assertEqual(rep["agreement"], 1.0)

    def test_no_matching_label_is_refused_before_any_call(self):
        for text in ("", json.dumps({"id": "a", "output": self.CAND, "human": {"other": 1}}) + "\n"):
            lab = self.d / "l.jsonl"
            lab.write_text(text)
            client = self.Priced([], [1.0] * 3)
            with self.assertRaises(ev.ConfigError):
                ev.calibrate(self.CFG, lab, client)
            self.assertEqual(client.calls["judge"], 0)

    def test_main_calibrate_exit_2_with_a_message(self):
        cfg = self.d / "e.json"
        cfg.write_text(json.dumps(self.CFG))
        mock_path = self.d / "m.json"
        mock_path.write_text("{}")
        for name, row in self.BAD_ROWS.items():
            with self.subTest(row=name):
                lab = self.d / "l.jsonl"
                lab.write_text(row + "\n")
                err = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                    rc = ev.main(["calibrate", "--config", str(cfg), "--labelled", str(lab),
                                  "--mock-responses", str(mock_path)])
                self.assertEqual(rc, 2)
                self.assertIn("error:", err.getvalue())


class ErrorReplyTests(unittest.TestCase):
    """Fix round 5, item 1: an error carried by a reply is never lost. A reply with an error is a failed
    call on every path, counted once with its price. Round 4 rebuilt an Output without its error, so a
    client returning Output(text="", error="upstream 500") passed an exact "" case."""

    def run_one(self, reply, scorers=None):
        class Client:
            def call(self, req):
                return reply

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.jsonl"
            p.write_text(json.dumps({"id": "a", "input": "q", "scorers": scorers or ["exact"], "expected": ""}) + "\n")
            out = ev.run_eval({"cases": str(p), "model_under_test": "m", "out_dir": str(Path(d) / "o"),
                               "judge": {"model": "j"}}, Client())
            files = {f: (Path(d) / "o" / f).read_text() for f in ("results.jsonl", "run.json", "EVAL.md")}
        return out["manifest"]["cost"], out["results"][0], files

    def test_an_output_with_an_error_fails_and_keeps_the_error_and_price(self):
        cost, row, _ = self.run_one(ev.Output(text="", error="upstream 500", cost_usd=1.0))
        self.assertFalse(row["pass"])
        self.assertEqual(row["error"], "upstream 500")
        self.assertEqual((cost["candidate_usd"], cost["unpriced_calls"]), (1.0, 0))

    def test_an_error_in_a_mapping_or_an_attribute_is_not_read(self):
        """Audit t7-10: as at the base, only an Output's own error fails the case; a reply that is a dict or
        another object is scored on its text."""
        for reply in ({"text": "", "error": "upstream 500", "cost_usd": 1.0},
                      type("R", (), {"text": "", "error": "upstream 500", "cost_usd": 1.0})(),
                      {"text": "", "error": {"detail": "kept for 30 days"}, "cost_usd": 1.0}):
            with self.subTest(reply=type(reply).__name__):
                cost, row, files = self.run_one(reply)
                self.assertEqual((row["pass"], row["error"]), (True, None))
                self.assertEqual(cost["candidate_usd"], 1.0)
                for text in files.values():
                    self.assertNotIn("kept for 30 days", text)

    def test_an_empty_error_is_no_error(self):
        _, row, _ = self.run_one(ev.Output(text="", error="", cost_usd=1.0))
        self.assertTrue(row["pass"])

    def test_a_judge_reply_with_an_error_key_is_judged_on_its_text(self):
        """Audit t7-10: as at the base, the judge reads the reply's text whatever else it carries."""
        good = json.dumps({"criteria": [{"id": "faithful", "score": 0.9, "evidence": "kept for 30 days"}]})

        class Judge:
            def call(self, req):
                return {"text": good, "error": "upstream 500", "cost_usd": 1.0}

        r = ev.run_judge(Judge(), "j", {"id": "c"}, CostAccounting.CAND, {"rubric": CostAccounting.RUBRIC, "k": 1}, "t")
        self.assertTrue(r["pass"])
        self.assertNotIn("invalid", r["detail"])
        self.assertEqual((r["judge_calls"], r["judge_cost_usd"], r["judge_unpriced"]), (1, 1.0, 0))


class JsonEdgeTests(unittest.TestCase):
    """A cost total beyond float range is refused before any file of the run is written. Other values are
    written as json.dumps writes them, NaN included, as at the base (audit t7-10)."""

    def test_reviewer_case_candidate_and_judge_at_1_5e308_is_refused_and_writes_nothing(self):
        """Each spend fits a float; their sum does not. Round 4 wrote "total_known_usd": Infinity."""
        with tempfile.TemporaryDirectory() as d:
            t = type("T", (), {"d": Path(d), "RUBRIC": CostAccounting.RUBRIC, "CAND": CostAccounting.CAND})()
            with self.assertRaises(ev.ConfigError) as cm:
                CostAccounting.run_cases(t, CostAccounting.Priced([1.5e308], [1.5e308]), k=1)
            self.assertIn("float range", str(cm.exception))
            self.assertEqual(list((Path(d) / "o").iterdir()), [])

    def run_cfg(self, d):
        p = Path(d) / "c.jsonl"
        p.write_text('{"id": "a", "input": "q", "scorers": ["exact"], "expected": "x"}\n')
        return {"cases": str(p), "model_under_test": "m", "out_dir": str(Path(d) / "o")}

    def test_calibrate_report_with_a_non_finite_value_is_written(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            cfg, lab, m = d / "e.json", d / "l.jsonl", d / "m.json"
            cfg.write_text(json.dumps(CalibrateSpendTests.CFG))
            lab.write_text(json.dumps({"id": "a", "output": "x", "human": {"faithful": 1}}) + "\n")
            m.write_text(json.dumps({"judge:a": [{"criteria": [{"id": "faithful", "score": 0.9, "evidence": "x"}]}]}))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(ev, "_agree", lambda pairs: float("nan")), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = ev.main(["calibrate", "--config", str(cfg), "--labelled", str(lab), "--mock-responses", str(m)])
            self.assertEqual(rc, 0, err.getvalue())
            self.assertIn("NaN", out.getvalue())

    def test_baseline_with_a_non_finite_value_is_written(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            r, cfg = d / "r.jsonl", d / "e.json"
            r.write_text('{"id": "a", "pass": true, "tags": []}\n')
            cfg.write_text(json.dumps({"cases": "c.jsonl", "model_under_test": "m", "baseline": str(d / "b.json")}))
            real = ev.make_baseline
            with mock.patch.object(ev, "make_baseline", lambda *a: dict(real(*a), pass_rate=float("nan"))), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = ev.main(["baseline", "--config", str(cfg), "--by", "x", "--results", str(r)])
            self.assertEqual(rc, 0)
            self.assertIn("NaN", (d / "b.json").read_text())


class Round5MinorTests(unittest.TestCase):
    """Fix round 5, item 3."""

    def test_a_huge_int_limit_raises_as_float_does(self):
        """Audit t7-10: the limit is float(value), as at the base."""
        with self.assertRaises(OverflowError):
            score("max_cost_usd", O("x", cost_usd=0.0), value=10 ** 5000)
        with self.assertRaises(TypeError):
            score("max_cost_usd", O("x", cost_usd=0.0), value=[10 ** 5000])

    def test_a_nonzero_value_that_underflows_a_float_is_not_a_figure(self):
        """Chosen rule: a nonzero cost float() turns into 0.0 is outside the accepted range, so EVAL.md
        (exact) and run.json (float) can never disagree on it: unpriced. A limit is float(value) (audit
        t7-10: as at the base), so such a limit is 0.0."""
        import decimal
        s = ev.Spend()
        s.add(decimal.Decimal("1E-400"))
        s.add(decimal.Decimal("1E-330"))
        self.assertEqual((s.usd(), s.unpriced), (None, 2))
        for lim in ("1e-330", decimal.Decimal("1E-400")):
            self.assertTrue(score("max_cost_usd", O("x", cost_usd=0.0), value=lim)["pass"], str(lim))
            self.assertFalse(score("max_cost_usd", O("x", cost_usd=5e-324), value=lim)["pass"], str(lim))
        self.assertTrue(score("max_cost_usd", O("x", cost_usd=5e-324), value="1e-323")["pass"])   # subnormal: a figure

    def test_eval_md_and_run_json_agree_for_a_tiny_priced_decimal(self):
        import decimal
        cost, row, files = ErrorReplyTests.run_one(self, {"text": "", "cost_usd": decimal.Decimal("1E-300")})
        self.assertEqual(json.loads(files["run.json"])["cost"]["candidate_usd"], 1e-300)
        self.assertIn("candidate $1.000000E-300", files["EVAL.md"])

    def test_one_bad_criterion_makes_the_whole_judge_sample_invalid(self):
        """Pinned rule: a judge sample is one reply, read whole. Before Task 10 a sample that failed to
        parse gave no vote to any criterion (and a bad score crashed the run), so a reply with one bad
        criterion is treated like one that failed to parse: the valid criteria in it get no vote either."""
        rubric = [{"id": "a", "criterion": "c"}, {"id": "b", "criterion": "c"}]
        reply = json.dumps({"criteria": [{"id": "a", "score": 0.9, "evidence": "kept for 30 days"},
                                         {"id": "b", "score": None, "evidence": ""}]})
        client = JudgePathSpendTests.Replies([reply])
        with mock.patch.dict(ev._SIB, {"structured_output": None}):
            r = ev.run_judge(client, "j", {"id": "c"}, CostAccounting.CAND, {"rubric": rubric, "k": 1}, "t")
        self.assertEqual(r["criteria"]["a"]["votes"], "0/1")
        self.assertIn("1 invalid judge sample", r["detail"])
        self.assertEqual(r["judge_cost_usd"], 1.0)


class MalformedResultsRowsParked(unittest.TestCase):
    """Pre-existing gaps, identical before Task 10, found by the Task 10 re-review and listed for the final
    review (outside the task, not fixed). gate, diff and baseline read results.jsonl rows without checking
    them: a malformed row crashes the command with a traceback (exit 1, the code of a gate failure), and
    gate reports PASS from rows it cannot read. Wanted: exit 2 with a message, never a pass."""
    ROWS = {
        "row_not_an_object": ["[1]"],
        "pass_a_string": ['{"id": "a", "pass": "false", "tags": []}'],
        "tags_not_iterable": ['{"id": "a", "pass": true, "tags": 5}'],
        "id_unhashable": ['{"id": [1], "pass": true, "tags": []}'],
        "empty_file": [],
        "pass_1": ['{"id": "a", "pass": 1, "tags": []}'],
        "pass_nan": ['{"id": "a", "pass": NaN, "tags": []}'],
        "no_id": ['{"pass": true, "tags": []}'],
    }
    BROKEN = {"gate": list(ROWS),
              "diff": ["row_not_an_object", "tags_not_iterable", "id_unhashable", "empty_file"],
              "baseline": ["row_not_an_object", "pass_a_string", "id_unhashable", "empty_file"]}

    def run_cmd(self, cmd, lines):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            r, good, cfg = d / "r.jsonl", d / "g.jsonl", d / "e.json"
            r.write_text("".join(l + "\n" for l in lines))
            good.write_text('{"id": "a", "pass": true, "tags": []}\n')
            cfg.write_text(json.dumps({"cases": "c.jsonl", "model_under_test": "m", "baseline": str(d / "b.json"),
                                       "gate": {"require_baseline": False}}))
            argv = {"gate": ["gate", "--config", str(cfg), "--results", str(r)],
                    "diff": ["diff", "--a", str(good), "--b", str(r)],
                    "baseline": ["baseline", "--config", str(cfg), "--by", "x", "--results", str(r)]}[cmd]
            out, err = io.StringIO(), io.StringIO()
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = ev.main(argv)
            except Exception as e:      # noqa: BLE001 - a traceback exits 1 from the command line
                rc, err = 1, io.StringIO(f"traceback: {e.__class__.__name__}")
            return rc, out.getvalue(), err.getvalue()


def _parked_row_test(cmd, row):
    @unittest.expectedFailure
    def test(self):
        rc, out, err = self.run_cmd(cmd, self.ROWS[row])
        self.assertNotIn("GATE PASS", out)
        self.assertEqual(rc, 2, err)
        self.assertIn("error:", err)
    what = ("exits 0 with nothing to compare" if (cmd, row) == ("baseline", "empty_file")
            else "crashes with a traceback or passes")
    test.__doc__ = (f"Gap (pre-existing, final review): {cmd} on a results file with {row.replace('_', ' ')} "
                    f"{what}; wanted exit 2 with a message.")
    return test


for _cmd, _rows in MalformedResultsRowsParked.BROKEN.items():
    for _row in _rows:
        setattr(MalformedResultsRowsParked, f"test_{_cmd}_{_row}", _parked_row_test(_cmd, _row))


class CostGapsLeftOpen(unittest.TestCase):
    """Fix round 4 attack: a cost gap found and left open. The test asserts what a user would want."""

    @unittest.expectedFailure
    def test_a_rational_or_other_real_number_cost_is_a_price(self):
        """Gap: a cost that is a number but neither a float, an integral type nor a Decimal (a
        fractions.Fraction, numpy.float32) is counted as unpriced rather than added. It is never added
        as 0, so no figure is wrong, but the spend is understated as unknown. No adapter in the repo
        returns one; llm-client returns a float."""
        import fractions
        s = ev.Spend()
        s.add(fractions.Fraction(1, 4))
        self.assertEqual((s.usd(), s.unpriced), (0.25, 0))


class ParkedAtTheRoundCapTask10(unittest.TestCase):
    """Findings of the final adversary pass on Task 10 (01cd1f7) and one from the last re-review. The
    fix-round cap was reached, so a controller ruling parked them; each is routed to the final review's
    fix wave. The tests assert what a user would want."""

    def run_in(self, d, case, client, **cfg):
        p = Path(d) / "c.jsonl"
        p.write_text(json.dumps(case) + "\n")
        return ev.run_eval(dict(cfg, cases=str(p), model_under_test="m", out_dir=str(Path(d) / "o")), client)

    @unittest.expectedFailure
    def test_a_mapping_reply_with_cost_as_an_attribute_is_priced(self):
        """Gap (01cd1f7 F1, loses spend): `_get` reads only keys from a reply that is a Mapping, so a
        UserDict-style reply carrying `cost_usd` (and `text`) as attributes loses all four prices: one
        candidate and three judge calls at $1 are recorded as 4 unpriced calls and a total of $0. At
        af984da the candidate's $1 was read from the attribute. Parked at the round cap by a controller
        ruling; routed to the final review's fix wave."""
        from collections import UserDict

        class Client:
            def call(self, req):
                text = "yes"
                if req.metadata["purpose"] == "judge":
                    text = json.dumps({"criteria": [{"id": "r", "score": 1, "evidence": "yes"}]})
                reply = UserDict(text=text)
                reply.text, reply.cost_usd = text, 1.0
                return reply

        judge = {"model": "j", "k": 3, "rubric": [{"id": "r", "criterion": "Says yes"}]}
        with tempfile.TemporaryDirectory() as d:
            m = self.run_in(d, {"id": "c", "input": "q", "scorers": ["judge"]}, Client(), judge=judge)["manifest"]
        self.assertEqual(m["cost"], {"candidate_usd": 1.0, "judge_usd": 3.0, "total_known_usd": 4.0,
                                     "unpriced_calls": 0})
        self.assertEqual(m["cost_usd"], 4.0)

    def test_a_fractional_latency_above_the_ceiling_fails(self):
        """`_to_output` keeps latency_ms as given, so a reply that took 100.9 ms fails a 100 ms
        max_latency_ms ceiling, as before round 4."""
        client = type("C", (), {"call": lambda self, req: ev.Output(text="ok", latency_ms=100.9)})()
        with tempfile.TemporaryDirectory() as d:
            row = self.run_in(d, {"id": "c", "input": "q", "scorers": [{"type": "max_latency_ms", "value": 100}]},
                              client)["results"][0]
        self.assertFalse(row["pass"])

    def test_a_numeric_string_judge_threshold_is_still_accepted(self):
        """A judge threshold given as a numeric string ("0.75") is read as float() read it before Task 10,
        so that configuration still runs."""
        c = ev.ScriptedClient({"judge:c": {"criteria": [{"id": "r", "score": 0.8, "evidence": "yes"}]}})
        spec = {"k": 1, "rubric": [{"id": "r", "criterion": "Says yes", "threshold": "0.75"}]}
        self.assertTrue(ev.run_judge(c, "j", {"id": "c"}, "yes", spec, "q")["pass"])

    def test_a_threshold_string_is_held_to_the_number_rule(self):
        """A threshold is accepted exactly when float() reads it (audit t7-10: as at the base); a string it
        cannot read ("abc", "") is a ConfigError."""
        for t, ok in (("0", True), ("1", True), (" 0.5 ", True), ("1e-1", True), ("abc", False),
                      ("nan", True), ("inf", True), ("1.5", True), ("-0.1", True), ("", False)):
            with self.subTest(threshold=t):
                c = ev.ScriptedClient({"judge:c": {"criteria": [{"id": "r", "score": 0.8, "evidence": "yes"}]}})
                spec = {"k": 1, "rubric": [{"id": "r", "criterion": "Says yes", "threshold": t}]}
                if ok:
                    ev.run_judge(c, "j", {"id": "c"}, "yes", spec, "q")
                else:
                    with self.assertRaises(ev.ConfigError):
                        ev.run_judge(c, "j", {"id": "c"}, "yes", spec, "q")

    def test_every_latency_is_compared_as_given(self):
        """No latency is rounded before the ceiling: at or under 100 ms passes, any fraction over fails."""
        for lat, passes in ((100, True), (100.0, True), (99.99, True), (100.001, False), (100.5, False)):
            with self.subTest(latency=lat):
                client = type("C", (), {"call": lambda self, req, lat=lat: ev.Output(text="ok", latency_ms=lat)})()
                with tempfile.TemporaryDirectory() as d:
                    row = self.run_in(d, {"id": "c", "input": "q", "scorers": [{"type": "max_latency_ms", "value": 100}]},
                                      client)["results"][0]
                self.assertEqual(row["pass"], passes)

    @unittest.expectedFailure
    def test_baseline_refuses_a_results_file_with_nan_or_infinity_tokens(self):
        """Gap (last re-review of Task 10): `baseline` reads results.jsonl with json.loads, which accepts
        the non-JSON tokens NaN and Infinity, and copies the file into its snapshot, so a results file no
        strict reader accepts becomes the pinned baseline. Wanted: exit 2 with a message, and no baseline
        or snapshot written. Parked at the round cap by a controller ruling; routed to the final review's
        fix wave."""
        for token in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(token=token), tempfile.TemporaryDirectory() as d:
                d = Path(d)
                r, cfg = d / "r.jsonl", d / "e.json"
                r.write_text('{"id": "a", "pass": true, "tags": [], "cost_usd": %s}\n' % token)
                cfg.write_text(json.dumps({"cases": "c.jsonl", "model_under_test": "m", "baseline": str(d / "b.json")}))
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    rc = ev.main(["baseline", "--config", str(cfg), "--by", "x", "--results", str(r)])
                self.assertEqual(rc, 2)
                self.assertIn("error:", err.getvalue())
                self.assertEqual(sorted(p.name for p in d.iterdir()), ["e.json", "r.jsonl"])


def _label(v) -> str:
    """A subtest label for any value: str() of an int over the interpreter's digit limit raises."""
    return f"int of {v.bit_length()} bits" if isinstance(v, int) and v.bit_length() > 64 else repr(v)[:24]


def _ev_get(o, k):
    return o.get(k) if isinstance(o, dict) else getattr(o, k, None)


OP_DIR = resolve("outbound-privacy", start=MOD, optional=True, fallback="tests that need it are skipped")


@unittest.skipUnless(OP_DIR is not None, "outbound-privacy sibling missing")
class ParkedAtTheRoundCap(unittest.TestCase):
    """Findings of the last adversary pass on Task 7 (e835b3c). The fix-round cap was reached, so a
    controller ruling parked them; each is routed to the final review's fix wave, because each fails
    open on what the task exists to guarantee. The tests assert what a user would want."""
    ADDRESS = "alice.synthetic@example.test"
    POLICY = OP_DIR / "tests" / "fixtures" / "policy.json" if OP_DIR else None

    def run_one(self, cfg, client):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "c.jsonl").write_text('{"id": "a", "input": "x", "scorers": ["exact"], "expected": "x"}\n',
                                             encoding="utf-8")
            cfg = dict(cfg, cases=str(Path(d) / "c.jsonl"), model_under_test="m", out_dir=str(Path(d) / "o"))
            return ev.run_eval(cfg, client)["results"][0]

    def test_a_client_gate_loaded_outside_sys_modules_still_wins_over_an_eval_opt_out(self):
        """Was a gap (e835b3c F1): `_is_gate` found a Gate's source through sys.modules, so a client gate
        loaded with runpy was not recognised and the eval's opt-out let the address through. Holds since
        audit t7-10, which uses any client gate as given."""
        import runpy
        op = runpy.run_path(str(OP_DIR / "outbound_privacy.py"))
        client = ev.ScriptedClient({"a": self.ADDRESS})
        client.privacy = op["load"]({"policy": str(self.POLICY), "approval_ref": "C"}, sends=True,
                                    base_dir=Path("."), who="client")
        self.assertEqual(client.privacy.redact_text(self.ADDRESS), "[EMAIL]")
        row = self.run_one({"retain_output_preview": True, "privacy": {"policy": None, "approval_ref": "E"}}, client)
        self.assertEqual(row["output_preview"], "[EMAIL]")

    @unittest.expectedFailure
    def test_a_card_cut_short_by_an_overlapping_detection_is_not_exposed(self):
        """Gap (e835b3c F2): on the full text an email that starts in a card's last group takes those
        digits, so the card is not detected; the rest of the card before n is kept and twelve digits show.
        Parked at the round cap by a controller ruling; routed to the final review's fix wave."""
        gate = ev.sibling("outbound_privacy").load({"policy": str(self.POLICY), "approval_ref": "T"}, sends=True,
                                                   base_dir=Path("."), who="test")
        text = " " * 281 + "4111 1111 1111 1111-abc@example.test"
        got = ev.retained(gate, text, 300)
        self.assertNotIn("4111", got)
        self.assertNotIn("1111", got)

    @unittest.expectedFailure
    def test_an_iban_cut_by_an_overlapping_phone_detection_is_redacted_whole(self):
        """Gap (1152f21 task 7 F1): the preview is `out.text[:300]` passed through the gate, and the gate
        gives `IBAN: [IBAN]`. `retained` finds spans on the whole text, where a phone detection that
        overlaps the grouped IBAN replaces its middle, so the IBAN is no longer recognised and its first
        and last digits are kept (`IBAN: ES91 2100 [PHONE] 1332`)."""
        gate = ev.preview_gate({"retain_output_preview": True, "privacy": {
            "policy": str(OP_DIR / "tests" / "fixtures" / "policy.json"), "approval_ref": "D1"}}, None)
        reply = ("Payment reconciliation for the December invoices\n\nTwo transfers have cleared and one still "
                 "needs a second signature. The payment is for the warehouse maintenance contract. The invoice "
                 "reference matches the purchase order and the beneficiary details are unchanged.\n\n"
                 "IBAN: ES91 2100 0418 4502 0005 1332 EUR 1250.00")
        self.assertEqual(ev.retained(gate, reply, 300), gate.redact_text(reply[:300]))

    @unittest.expectedFailure
    def test_a_gate_with_a_blank_approval_ref_is_not_a_privacy_decision(self):
        """Gap (e835b3c F3): Gate's constructor accepts a blank approval_ref that `load` refuses, and
        `_is_gate` checks only the class, so such a hand-built opt-out turns retention on with no decision.
        Parked at the round cap by a controller ruling; routed to the final review's fix wave."""
        client = ev.ScriptedClient({})
        client.privacy = ev.sibling("outbound_privacy").Gate(approval_ref=" ", policy=None, _redact=None)
        with self.assertRaises(ev.ConfigError):
            ev.preview_gate({"retain_output_preview": True}, client)


class AuditT710Restored(unittest.TestCase):
    """Audit t7-10 (base 15a6e0f): inputs the base accepted and the branch had started to refuse, drop or
    normalise. Each is accepted again with the base's result. Row numbers are the audit inventory's."""
    JUDGE_OK = json.dumps({"criteria": [{"id": "a", "score": 1, "evidence": "hello"}]})

    class Client:
        """Answers the candidate with `cand` and every judge call with `judge` (both reply dicts)."""

        def __init__(self, cand, judge=None):
            self.cand, self.judge = cand, judge

        def call(self, req):
            return self.judge if (_ev_get(req, "metadata") or {}).get("purpose") == "judge" else self.cand

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_case(self, cand=None, scorers=None, judge=None, mut="m", **cfg_extra):
        shutil.rmtree(self.d / "o", ignore_errors=True)
        (self.d / "c.jsonl").write_text(json.dumps({"id": "c1", "input": "q", "scorers": scorers or ["exact"],
                                                    "expected": "hello"}) + "\n", encoding="utf-8")
        cfg = dict({"cases": str(self.d / "c.jsonl"), "model_under_test": mut, "out_dir": str(self.d / "o"),
                    "judge": {"model": "j"}}, **cfg_extra)
        out = ev.run_eval(cfg, self.Client(cand if cand is not None else {"text": "hello"},
                                           judge or {"text": self.JUDGE_OK}))
        return out["results"][0], out["manifest"]

    def judge_spec(self, **kw):
        return [dict({"type": "judge", "rubric": [{"id": "a", "criterion": "c"}]}, **kw)]

    def test_per_case_cost_is_written_as_reported(self):
        """Row 5. The totals still apply the money rule (rows 1-2)."""
        for given, priced in (("0.5", None), (-1, None), (1, 1.0)):
            with self.subTest(given=given):
                row, m = self.run_case({"text": "hello", "cost_usd": given})
                written = json.loads((self.d / "o" / "results.jsonl").read_text().splitlines()[0])
                self.assertEqual((written["cost_usd"], type(written["cost_usd"])), (given, type(given)))
                self.assertEqual(m["cost"]["candidate_usd"], priced)

    def test_nan_in_a_reply_is_written_as_before(self):
        """Row 6: a NaN in a reply's usage is written as the base wrote it, not refused with exit 2."""
        row, m = self.run_case({"text": "hello", "usage": {"n": float("nan")}})
        self.assertTrue(row["pass"])
        self.assertIn('"n":NaN', (self.d / "o" / "results.jsonl").read_text())

    def test_max_cost_usd_reads_its_limit_and_cost_as_before(self):
        """Row 7, from the base's results: float(value) and the cost as reported."""
        for lim, ok in ((True, True), ("nan", False), ("inf", True), (-1, False), ("1e400", True),
                        ("1e-500", False), ("1e-330", False)):
            with self.subTest(lim=lim):
                row, _ = self.run_case({"text": "hello", "cost_usd": 0.1}, [{"type": "max_cost_usd", "value": lim}])
                self.assertEqual(row["pass"], ok)
        for cost, ok in ((-1, True), (True, True), (float("nan"), False)):
            with self.subTest(cost=cost):
                row, _ = self.run_case({"text": "hello", "cost_usd": cost}, [{"type": "max_cost_usd", "value": 1}])
                self.assertEqual(row["pass"], ok)

    def test_judge_spec_values_read_as_before(self):
        """Rows 8-11, from the base's results."""
        for kw, detail in (({"k": 2.5}, "a 2/2"), ({"k": True}, "a 1/1"), ({"max_tokens": 0}, "a 3/3"),
                           ({"max_tokens": True}, "a 3/3"), ({"max_tokens": 2.5}, "a 3/3"),
                           ({"max_tokens": -1}, "a 3/3")):
            with self.subTest(**kw):
                row, _ = self.run_case(scorers=self.judge_spec(**kw))
                self.assertEqual(row["scores"][0]["detail"], detail)
        cases = (
            ([{"id": 1, "criterion": 2}], False, "1 0/3; 3 invalid judge sample(s)"),   # the judge schema wants a string id
            ([{"id": "", "criterion": "c"}], False, " 0/3"),
            ([{"id": "a", "criterion": "c"}, {"id": "a", "criterion": "d"}], True, "a 6/3"),
            ([{"id": "a", "criterion": "c", "threshold": 0.5}, {"id": "a", "criterion": "d", "threshold": 0.95}],
             True, "a 3/3"),
            ([{"id": "a", "criterion": "c", "threshold": 1.5}], False, "a 0/3"),
            ([{"id": "a", "criterion": "c", "threshold": -1}], True, "a 3/3"),
            ([{"id": "a", "criterion": "c", "threshold": True}], True, "a 3/3"),
            ([{"id": "a", "criterion": "c", "threshold": "nan"}], False, "a 0/3"))
        judge = {"text": json.dumps({"criteria": [{"id": "a", "score": 0.9, "evidence": "hello"}]})}
        for rubric, ok, detail in cases:
            if rubric[0]["id"] == 1:
                judge_reply = {"text": json.dumps({"criteria": [{"id": 1, "score": 1, "evidence": "hello"}]})}
            elif rubric[0].get("threshold") in (True, -1):
                judge_reply = {"text": self.JUDGE_OK}
            else:
                judge_reply = judge
            with self.subTest(rubric=rubric):
                if rubric[0]["id"] == 1 and not HAS_SO:
                    continue
                row, _ = self.run_case(scorers=[{"type": "judge", "rubric": rubric}], judge=judge_reply)
                self.assertEqual((row["pass"], row["scores"][0]["detail"]), (ok, detail))

    def test_reply_error_key_is_not_read_as_before(self):
        """Rows 12 and 19: a reply dict's error key is not read; its text is scored and judged."""
        row, _ = self.run_case({"text": "hello", "error": "boom"})
        self.assertEqual((row["pass"], row["error"]), (True, None))
        row, _ = self.run_case(scorers=self.judge_spec(), judge={"text": self.JUDGE_OK, "error": "boom"})
        self.assertEqual((row["pass"], row["scores"][0]["detail"]), (True, "a 3/3"))

    def test_judge_score_and_evidence_read_as_before(self):
        """Rows 13-14, with the fallback parser (the structured-output schema refuses these itself)."""
        with mock.patch.dict(ev._SIB, {"structured_output": None}):
            for crit, ok in (({"score": "0.9", "evidence": "hello"}, True), ({"score": 5, "evidence": "hello"}, True),
                             ({"evidence": "hello"}, False), ({"score": 1, "evidence": False}, False)):
                with self.subTest(crit=crit):
                    judge = {"text": json.dumps({"criteria": [dict({"id": "a"}, **crit)]})}
                    row, _ = self.run_case(scorers=self.judge_spec(), judge=judge)
                    self.assertEqual(row["pass"], ok)
                    self.assertNotIn("invalid", row["scores"][0]["detail"])

    def test_reply_fields_read_as_before(self):
        """Rows 15-18."""
        for text in ([], 0, False):
            with self.subTest(text=text):
                row, _ = self.run_case({"text": text})
                self.assertEqual((row["pass"], row["error"], row["output_sha256"]), (False, None, ev.sha256_text("")))
        for lat, kept in (("12", 12), (True, 1), (-5, -5), (2 ** 64, 2 ** 64)):
            with self.subTest(latency=lat):
                row, _ = self.run_case({"text": "hello", "latency_ms": lat})
                self.assertEqual((row["pass"], row["latency_ms"]), (True, kept))
        row, _ = self.run_case({"text": "hello", "usage": [["in", 1]], "request_sha256": 5})
        self.assertEqual((row["usage"], row["request_sha256"]), ({"in": 1}, 5))

    @unittest.skipUnless(SO_DIR, "structured-output sibling missing")
    def test_schema_detail_shows_the_whole_keyword_value(self):
        """Row 29: no 120-character cut of the schema's own value."""
        values = ["option-%03d" % i for i in range(40)]
        row, _ = self.run_case({"text": json.dumps({"k": "zzz"})},
                          [{"type": "json_schema", "schema": {"type": "object", "properties": {"k": {"enum": values}}}}])
        self.assertIn(json.dumps(values), row["scores"][0]["detail"])

    def test_eval_md_header_as_before(self):
        """Rows 31-32: config values are shown as given."""
        self.run_case(mut=123, judge={"text": self.JUDGE_OK})
        md = (self.d / "o" / "EVAL.md").read_text()
        self.assertIn("- Model under test: `123`", md)
        self.assertIn("- Cases: 1  passed: 1", md)

    def test_a_refused_judge_spec_on_a_case_whose_call_failed_is_not_read(self):
        """Fix round 1, missed row 41: the base never judged a case whose model call failed, so a judge
        spec it would refuse on such a case (a replay with the case missing from the cassette) left that
        case failed and the run at exit 0."""
        for spec in ({"k": 0}, {"rubric": []}, {"rubric": [{"id": "a"}]}, {"rubric": [{"id": [1], "criterion": "c"}]},
                     {"rubric": [{"id": "a", "criterion": "c", "threshold": "x"}]}):
            with self.subTest(spec=spec):
                shutil.rmtree(self.d / "o", ignore_errors=True)
                judge = dict({"type": "judge", "rubric": [{"id": "a", "criterion": "c"}]}, **spec)
                (self.d / "c.jsonl").write_text(
                    json.dumps({"id": "ok", "input": "q", "scorers": ["exact"], "expected": "hello"}) + "\n"
                    + json.dumps({"id": "gone", "input": "q", "scorers": [judge]}) + "\n", encoding="utf-8")
                (self.d / "m.json").write_text(json.dumps({"ok": "hello"}))
                (self.d / "e.json").write_text(json.dumps({"cases": str(self.d / "c.jsonl"), "model_under_test": "m",
                                                           "out_dir": str(self.d / "o"), "judge": {"model": "j"}}))
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    rc = ev.main(["run", "--config", str(self.d / "e.json"), "--mock-responses", str(self.d / "m.json")])
                self.assertEqual(rc, 0)
                rows = [json.loads(l) for l in (self.d / "o" / "results.jsonl").read_text().splitlines()]
                self.assertEqual([(r["id"], r["pass"]) for r in rows], [("ok", True), ("gone", False)])
                self.assertEqual(rows[1]["scores"][0]["detail"], "model call failed")

    def test_an_unreadable_reply_records_no_value_from_it(self):
        """Fix round 1, missed row 42 (KEEP-NEEDED): the base recorded the exception's message, which
        quotes the provider's value; the error names the exception only."""
        address = "alice.synthetic@example.test"
        row, _ = self.run_case({"text": "hello", "latency_ms": address})
        self.assertEqual((row["pass"], row["error"]), (False, "malformed model reply (ValueError)"))
        for name in ("results.jsonl", "EVAL.md", "run.json"):
            self.assertNotIn(address, (self.d / "o" / name).read_text(), name)

    @unittest.expectedFailure
    def test_calibrate_reads_an_empty_array_output_as_before(self):
        """Third pass at a01e308, Task 10 F2, REGRESSION against 15a6e0f. Wanted: a labelled row whose output
        is an empty array (a structured output with nothing found) is judged and counted, as it was. Now: the
        row is refused with "needs a string output" and calibrate exits 2 before any judge call."""
        cfg = {"model_under_test": "m", "judge": {"model": "j", "k": 1, "rubric": [{"id": "found", "criterion": "c"}]}}
        judge = self.Client(None, {"text": json.dumps({"criteria": [{"id": "found", "score": 0, "evidence": ""}]})})
        lab = self.d / "l.jsonl"
        lab.write_text(json.dumps({"id": "a", "input": "Extract order IDs from: Order A17 shipped.", "output": [],
                                   "human": {"found": 0}}) + "\n")
        rep = ev.calibrate(cfg, lab, judge)
        self.assertEqual((rep["n"], rep["agreement"]), (1, 1.0))

    def test_calibrate_rows_read_as_before(self):
        """Rows 33-36, among them the db1d321 task 10 proofs F2 (an unused null label) and F3 (an object
        input)."""
        cfg = {"model_under_test": "m", "judge": {"model": "j", "k": 1, "rubric": [{"id": "a", "criterion": "c"}]}}
        judge = self.Client(None, {"text": json.dumps({"criteria": [{"id": "a", "score": 1, "evidence": "hello"}]})})
        rows = [{"id": "r", "output": "hello", "human": {"a": 1, "concise": None}},
                {"id": "r", "input": {"event": "Deploy failed"}, "output": "hello", "human": {"a": 1}},
                {"id": "r", "input": 5, "output": "hello", "human": {"a": 1}},
                {"id": True, "output": "hello", "human": {"a": 1}},
                {"id": 1.5, "output": "hello", "human": {"a": 1}},
                {"id": "", "output": "hello", "human": {"a": 1}},
                {"id": [1], "output": "hello", "human": {"a": 1}},
                {"id": "r", "output": "hello", "human": {"a": "inf", "other": "yes"}}]
        for row in rows:
            with self.subTest(row=row):
                lab = self.d / "l.jsonl"
                lab.write_text(json.dumps(row) + "\n")
                rep = ev.calibrate(cfg, lab, judge)
                self.assertEqual((rep["n"], rep["agreement"]), (1, 1.0))
        for row, agreement in (({"id": "r", "output": None, "human": {"a": 1}}, 0.0),
                               ({"id": "r", "output": "hello", "human": {"a": "nan"}}, 0.0)):
            with self.subTest(row=row):
                lab = self.d / "l.jsonl"
                lab.write_text(json.dumps(row) + "\n")
                self.assertEqual(ev.calibrate(cfg, lab, judge)["agreement"], agreement)


if __name__ == "__main__":
    unittest.main()
