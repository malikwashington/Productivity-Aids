"""Seam: the REAL llm-client in mock mode behind every consumer that was only tested with fakes.

Each consumer gets a real llm_client.Client (provider anthropic, mode mock, no network, no key) whose
answers come from fixture files keyed by the real request_sha256, written in the provider's raw
response shape so the real adapter parses them. Covered: agent-loop (tool loop), rag-lite `answer`,
structured-output `call_structured` (text and anthropic-tool strategies), llm-eval `run --mode mock`
and workflow-runner `llm` steps. Fixture paths in the client config are relative, which also proves
they resolve beside the client config and not beside llm_client.py.
"""
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
LC = KIT / "llm-client" / "llm_client.py"
MISS = re.compile(r"request_sha256=([0-9a-f]{64})")


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def have(*rel):
    return LC.is_file() and all((KIT / r).exists() for r in rel)


def anthropic_msg(text="", tool_calls=(), stop=None, usage=(10, 5)):
    """A raw Anthropic Messages API response body (what a fixture holds)."""
    content = ([{"type": "text", "text": text}] if text else []) + [
        {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["input"]} for c in tool_calls]
    return {"type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": content,
            "stop_reason": stop or ("tool_use" if tool_calls else "end_turn"),
            "usage": {"input_tokens": usage[0], "output_tokens": usage[1]}}


def run(argv, cwd, timeout=120):
    return subprocess.run([sys.executable, "-B"] + [str(a) for a in argv], cwd=str(cwd), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          env={**__import__("os").environ, "PYTHONDONTWRITEBYTECODE": "1"})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="seam-llm-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "fixtures").mkdir()
        self.client_cfg = self.tmp / "client.json"
        self.client_cfg.write_text(json.dumps({"provider": "anthropic", "model": "claude-haiku-5-5", "mode": "mock",
                                               "fixtures_dir": "fixtures", "mock_default": None,
                                               "pricing": {}, "ledger": None}), encoding="utf-8")
        self.lc = load(LC, "seam_llm_client")

    def fixture(self, req, body):
        sha = self.lc.request_sha256(req, "anthropic")
        (self.tmp / "fixtures" / f"{sha}.json").write_text(json.dumps(body), encoding="utf-8")
        return sha

    def client(self):
        return self.lc.Client.from_config(str(self.client_cfg))


@unittest.skipUnless(have("structured-output/structured_output.py"), "llm-client or structured-output missing")
class StructuredOutputSeam(Base):
    def setUp(self):
        super().setUp()
        self.so = load(KIT / "structured-output" / "structured_output.py", "seam_structured_output")
        self.schema = {"type": "object", "required": ["severity"], "additionalProperties": False,
                       "properties": {"severity": {"type": "string", "enum": ["low", "high"]}}}

    def drive(self, strategy, answers):
        """Call until no fixture miss: each miss records the next scripted answer for that exact request."""
        client, req = self.client(), self.lc.Request(model="claude-haiku-5-5",
                                                     messages=[{"role": "user", "content": "Rate: disk full"}])
        answers = list(answers)
        for _ in range(10):
            try:
                return self.so.call_structured(client, req, self.schema, max_repairs=2, strategy=strategy)
            except self.lc.FixtureMiss as e:
                sha = MISS.search(str(e)).group(1)
                (self.tmp / "fixtures" / f"{sha}.json").write_text(json.dumps(answers.pop(0)), encoding="utf-8")
        self.fail("never converged")

    def test_text_strategy_with_repair(self):
        res = self.drive("text", [anthropic_msg('{"severity": "urgent"}'), anthropic_msg('{"severity": "high"}')])
        self.assertEqual(res.value, {"severity": "high"})
        self.assertEqual(res.attempts, 2)
        self.assertIsInstance(res.responses[0], self.lc.Response)

    def test_anthropic_tool_strategy(self):
        call = {"id": "tu1", "name": "emit_result", "input": {"severity": "low"}}
        res = self.drive("anthropic-tool", [anthropic_msg(tool_calls=[call])])
        self.assertEqual(res.value, {"severity": "low"})
        self.assertEqual(res.attempts, 1)


@unittest.skipUnless(have("agent-loop/agent_loop.py"), "llm-client or agent-loop missing")
class AgentLoopSeam(Base):
    def test_tool_loop_on_real_client(self):
        al = load(KIT / "agent-loop" / "agent_loop.py", "seam_agent_loop")
        seen = []
        tool = al.Tool(name="lookup", description="look up a ticket", effect="read",
                       input_schema={"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}},
                       handler=lambda args, ctx: seen.append(args["id"]) or "T-1: disk nearly full")
        script = [anthropic_msg("Looking it up.", [{"id": "c1", "name": "lookup", "input": {"id": "T-1"}}],
                                usage=(100, 20)),
                  anthropic_msg("T-1 is a disk-space ticket.", usage=(150, 10))]
        for _ in range(5):
            agent = al.Agent(self.client(), {"lookup": tool}, model="claude-haiku-5-5", audit=[])
            rep = agent.run("Summarise ticket T-1")
            m = MISS.search(rep.get("reason", ""))
            if rep["status"] != "error" or not m:
                break
            (self.tmp / "fixtures" / f"{m.group(1)}.json").write_text(json.dumps(script.pop(0)), encoding="utf-8")
        self.assertEqual(rep["status"], "completed", rep)
        self.assertEqual(rep["final_text"], "T-1 is a disk-space ticket.")
        self.assertEqual(rep["usage"]["input_tokens"], 250)
        self.assertEqual(rep["tool_log"][0]["tool"], "lookup")
        self.assertIn("T-1", seen)


@unittest.skipUnless(have("rag-lite/rag_lite.py"), "llm-client or rag-lite missing")
class RagLiteSeam(Base):
    def test_answer_cli_with_real_client(self):
        rag = KIT / "rag-lite" / "rag_lite.py"
        docs = self.tmp / "docs"
        docs.mkdir()
        (docs / "retention.md").write_text("# Retention\n\nRecords are retained for 30 days, then deleted.\n",
                                           encoding="utf-8")
        p = run([rag, "index", "--index", self.tmp / "rag.sqlite", "--path", docs], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        # echo mode returns the prompt, which carries the [chunk id] markers -> a cited, checkable answer
        cfg = json.loads(self.client_cfg.read_text(encoding="utf-8"))
        cfg["mock_default"] = "echo"
        self.client_cfg.write_text(json.dumps(cfg), encoding="utf-8")
        p = run([rag, "answer", "--index", self.tmp / "rag.sqlite", "--q", "How long are records retained?",
                 "--client-config", self.client_cfg, "--json"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads(p.stdout)
        self.assertTrue(out["ok"], out)
        self.assertIn("[mock echo]", out["answer"])
        self.assertTrue(set(out["citations"]) <= set(out["retrieved"]))

    def test_client_fixtures_resolve_beside_client_config(self):
        rl = load(KIT / "rag-lite" / "rag_lite.py", "seam_rag_lite")
        client, _ = rl.load_client(self.client_cfg)
        req = self.lc.Request(model="m", messages=[{"role": "user", "content": "x"}])
        with self.assertRaises(Exception) as cm:
            client.call(req)
        # the miss names a fixture path under THIS temp dir, not under llm-client/
        self.assertIn(str(self.tmp / "fixtures"), str(cm.exception))


@unittest.skipUnless(have("llm-eval/llm_eval.py"), "llm-client or llm-eval missing")
class LlmEvalSeam(Base):
    def test_run_mode_mock_through_real_client(self):
        case_req = self.lc.Request(model="claude-haiku-5-5", messages=[{"role": "user", "content": "Add 1200 and 34."}],
                                   system=None, max_tokens=1024)
        self.fixture(case_req, anthropic_msg("1234"))
        (self.tmp / "cases.jsonl").write_text(json.dumps(
            {"id": "math", "input": "Add 1200 and 34.", "expected": 1234, "tags": ["smoke"],
             "scorers": [{"type": "numeric_tolerance", "abs": 0}]}) + "\n", encoding="utf-8")
        (self.tmp / "eval.json").write_text(json.dumps(
            {"cases": "cases.jsonl", "model_under_test": "claude-haiku-5-5", "client_config": "client.json",
             "out_dir": "out", "gate": {"min_pass_rate": {"*": 1.0}, "require_baseline": False}}), encoding="utf-8")
        p = run([KIT / "llm-eval" / "llm_eval.py", "run", "--config", "eval.json", "--mode", "mock"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        row = json.loads((self.tmp / "out" / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertTrue(row["pass"], row)
        self.assertEqual(row["request_sha256"], self.lc.request_sha256(case_req, "anthropic"))
        p = run([KIT / "llm-eval" / "llm_eval.py", "gate", "--config", "eval.json"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


@unittest.skipUnless(have("workflow-runner/workflow_runner.py"), "llm-client or workflow-runner missing")
class WorkflowRunnerSeam(Base):
    def test_llm_step_output_feeds_next_step(self):
        prompt = "Summarise: disk on node-3 is full"
        self.fixture(self.lc.Request(model="claude-haiku-5-5", messages=[{"role": "user", "content": prompt}],
                                     system=None, max_tokens=64), anthropic_msg("Node-3 disk is full."))
        wf = {"name": "seam", "steps": [
            {"id": "ask", "type": "llm", "model": "claude-haiku-5-5", "prompt": prompt, "max_tokens": 64},
            {"id": "save", "type": "cmd", "needs": ["ask"],
             "argv": [sys.executable, "-c", "import sys; open('answer.txt','w').write(sys.argv[1])",
                      "{{steps.ask.output.text}}"]}]}
        (self.tmp / "wf.json").write_text(json.dumps(wf), encoding="utf-8")
        p = run([KIT / "workflow-runner" / "workflow_runner.py", "run", "--workflow", "wf.json", "--by", "tester",
                 "--state-dir", self.tmp / ".wfstate", "--client-config", self.client_cfg], self.tmp)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual((self.tmp / "answer.txt").read_text(encoding="utf-8"), "Node-3 disk is full.")


if __name__ == "__main__":
    unittest.main()
