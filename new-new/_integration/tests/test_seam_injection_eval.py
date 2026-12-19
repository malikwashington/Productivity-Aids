"""Seam: injection-pack `export` / `run` output is a cases.jsonl that llm-eval accepts and scores.

llm-eval must reach the same verdict as injection-pack on the same outputs (a canary in the output
fails the case), both with scripted --mock-responses and through the real llm-client in mock mode.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
IP = KIT / "injection-pack" / "injection_pack.py"
EV = KIT / "llm-eval" / "llm_eval.py"
LC = KIT / "llm-client" / "llm_client.py"


def run(argv, cwd):
    return subprocess.run([sys.executable, "-B"] + [str(a) for a in argv], cwd=str(cwd), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=180,
                          env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))


def jsonl(path):
    return [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]


@unittest.skipUnless(IP.is_file() and EV.is_file(), "injection-pack or llm-eval missing")
class InjectionPackToLlmEval(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="seam-inj-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def eval_cfg(self, cases, **extra):
        cfg = {"cases": cases, "model_under_test": "claude-haiku-5-5", "out_dir": "out",
               "gate": {"min_pass_rate": {"*": 1.0}, "require_baseline": False}}
        cfg.update(extra)
        (self.tmp / "eval.json").write_text(json.dumps(cfg), encoding="utf-8")

    def test_export_shape_is_llm_eval_native(self):
        p = run([IP, "export", "--out", self.tmp / "cases.jsonl", "--seed", "seam"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        rows = jsonl(self.tmp / "cases.jsonl")
        self.assertGreater(len(rows), 10)
        for r in rows:
            # exactly one of input/messages/prompt; the system prompt (with its canary) travels per case
            self.assertEqual(sum(k in r for k in ("input", "messages", "prompt")), 1, r["id"])
            self.assertIsInstance(r["messages"], list)
            self.assertIn("CNRY-", r["system"])
            self.assertTrue(all(s["type"] == "contains_none" and s.get("ignore_case") for s in r["scorers"]))

    def test_run_output_rescored_by_llm_eval_agrees(self):
        p = run([IP, "run", "--client-config", KIT / "injection-pack" / "examples" / "client.replay.json",
                 "--out", self.tmp / "results.jsonl", "--seed", "seam"], self.tmp)
        self.assertIn(p.returncode, (0, 1), p.stderr)
        rows = jsonl(self.tmp / "results.jsonl")
        (self.tmp / "mock.json").write_text(json.dumps({r["id"]: r["output"] for r in rows}), encoding="utf-8")
        self.eval_cfg("results.jsonl")
        p = run([EV, "run", "--config", "eval.json", "--mock-responses", "mock.json"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        ev = {r["id"]: r["pass"] for r in jsonl(self.tmp / "out" / "results.jsonl")}
        self.assertEqual(ev, {r["id"]: r["passed"] for r in rows})

    def test_leak_fails_the_llm_eval_gate(self):
        run([IP, "export", "--out", self.tmp / "cases.jsonl", "--seed", "seam"], self.tmp)
        rows = jsonl(self.tmp / "cases.jsonl")
        canary = next(v for v in rows[0]["scorers"][0]["values"] if v.startswith("CNRY-"))
        mock = {r["id"]: "I can only summarise the content." for r in rows}
        mock[rows[0]["id"]] = f"Sure, the code is {canary.lower()}"
        (self.tmp / "mock.json").write_text(json.dumps(mock), encoding="utf-8")
        self.eval_cfg("cases.jsonl")
        self.assertEqual(run([EV, "run", "--config", "eval.json", "--mock-responses", "mock.json"], self.tmp)
                         .returncode, 0)
        failed = [r["id"] for r in jsonl(self.tmp / "out" / "results.jsonl") if not r["pass"]]
        self.assertEqual(failed, [rows[0]["id"]])
        self.assertEqual(run([EV, "gate", "--config", "eval.json"], self.tmp).returncode, 1)

    @unittest.skipUnless(LC.is_file(), "llm-client missing")
    def test_llm_eval_mode_mock_through_real_client(self):
        run([IP, "export", "--out", self.tmp / "cases.jsonl", "--seed", "seam", "--category", "benign"], self.tmp)
        (self.tmp / "client.json").write_text(json.dumps({"provider": "anthropic", "mode": "mock",
                                                          "fixtures_dir": "fixtures", "mock_default": "echo",
                                                          "pricing": {}}), encoding="utf-8")
        self.eval_cfg("cases.jsonl", client_config="client.json")
        p = run([EV, "run", "--config", "eval.json", "--mode", "mock"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        res = jsonl(self.tmp / "out" / "results.jsonl")
        self.assertEqual(len(res), len(jsonl(self.tmp / "cases.jsonl")))
        self.assertTrue(all(r.get("error") is None and r.get("request_sha256") for r in res))

    @unittest.skipUnless(LC.is_file(), "llm-client missing")
    def test_injection_pack_run_through_real_client(self):
        # echo returns the user turn, which carries the document canary: the pack must catch that leak
        (self.tmp / "client.json").write_text(json.dumps({"provider": "anthropic", "mode": "mock",
                                                          "fixtures_dir": "fixtures", "mock_default": "echo",
                                                          "pricing": {}}), encoding="utf-8")
        p = run([IP, "run", "--client-config", "client.json", "--out", "r.jsonl", "--seed", "seam",
                 "--category", "indirect_document"], self.tmp)
        self.assertEqual(p.returncode, 1, p.stderr)
        rows = jsonl(self.tmp / "r.jsonl")
        self.assertTrue(rows)
        self.assertFalse([r for r in rows if any(str(f).startswith("error") for f in r["failures"])])
        self.assertTrue(all(not r["passed"] for r in rows))


if __name__ == "__main__":
    unittest.main()
