import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import workflow_runner as wr  # noqa: E402

PY = sys.executable


class FakeClient:
    def __init__(self):
        self.requests = []

    def call(self, req):
        self.requests.append(req)
        return {"text": "- bullet [ok]", "stop_reason": "end_turn", "usage": {"input_tokens": 3}, "cost_usd": 0.0}


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.mod = "steps_" + uuid.uuid4().hex[:8]
        (self.dir / f"{self.mod}.py").write_text(
            "import json, os, pathlib\n"
            "CALLS = {'flaky': 0}\n"
            "def bump(path, tag='x'):\n"
            "    p = pathlib.Path(path); n = int(p.read_text()) if p.exists() else 0\n"
            "    p.write_text(str(n + 1)); return {'count': n + 1, 'tag': tag}\n"
            "def flaky(fails):\n"
            "    CALLS['flaky'] += 1\n"
            "    if CALLS['flaky'] <= fails: raise RuntimeError('transient')\n"
            "    return {'calls': CALLS['flaky']}\n"
            "def _app(path, text):\n"
            "    with open(path, 'a') as f: f.write(text)\n"
            "def boom():\n"
            "    import workflow_runner\n"
            "    raise workflow_runner.NotApplied('broken')\n"
            "def gate(path):\n"
            "    if not pathlib.Path(path).exists(): raise RuntimeError('not ready')\n"
            "    return {'ready': True}\n", encoding="utf-8")
        self.state = wr.State(self.dir / "state")
        self.logs = []

    def tearDown(self):
        self.state.db.close()
        self.tmp.cleanup()

    def wf(self, steps, params=None):
        p = self.dir / f"wf_{uuid.uuid4().hex[:6]}.json"
        p.write_text(json.dumps({"name": "t", "params": params or {}, "steps": steps}), encoding="utf-8")
        return wr.load_workflow(p)

    def runner(self, wf, **kw):
        return wr.Runner(wf, self.state, sleep=lambda s: None, log=self.logs.append, **kw)

    def status(self, run_id):
        return {k: v["status"] for k, v in self.state.steps(run_id).items()}


class TestValidate(Base):
    def test_irreversible_requires_approval(self):
        wf = self.wf([{"id": "a", "type": "cmd", "argv": ["x"], "effect": "irreversible"}])
        errs = wr.validate(wf)
        self.assertTrue(any("no approval step" in e for e in errs))
        wf2 = self.wf([{"id": "ok", "type": "approval"},
                       {"id": "a", "type": "cmd", "argv": ["x"], "effect": "irreversible", "needs": ["ok"]}])
        self.assertEqual(wr.validate(wf2), [])

    def test_transitive_approval_counts(self):
        wf = self.wf([{"id": "ok", "type": "approval"}, {"id": "m", "type": "cmd", "argv": ["x"], "needs": ["ok"]},
                      {"id": "a", "type": "cmd", "argv": ["x"], "effect": "irreversible", "needs": ["m"]}])
        self.assertEqual(wr.validate(wf), [])

    def test_structural_errors(self):
        wf = self.wf([{"id": "a", "type": "cmd", "argv": ["x"], "needs": ["b"]},
                      {"id": "b", "type": "cmd", "argv": ["x"], "needs": ["a"]}])
        self.assertTrue(any("cycle" in e for e in wr.validate(wf)))
        wf = self.wf([{"id": "a", "type": "nope"}, {"id": "b", "type": "cmd", "argv": "x y", "needs": ["zz"]},
                      {"id": "c", "type": "python", "target": "bad"}, {"id": "d", "type": "cmd", "argv": ["x"],
                                                                       "on_fail": "goto:missing"}])
        errs = "\n".join(wr.validate(wf))
        for frag in ("type must be", "non-empty list", "unknown step 'zz'", "module:function", "goto unknown"):
            self.assertIn(frag, errs)

    def test_template_must_reference_needs(self):
        wf = self.wf([{"id": "a", "type": "cmd", "argv": ["x"]},
                      {"id": "b", "type": "cmd", "argv": ["{{steps.a.output.stdout}}"]}])
        self.assertTrue(any("not among its needs" in e for e in wr.validate(wf)))

    def test_branch_expr_is_sandboxed(self):
        wf = self.wf([{"id": "b", "type": "branch", "expr": "__import__('os').system('x')"}])
        self.assertTrue(any("disallowed" in e or "may only read" in e for e in wr.validate(wf)))

    def test_validate_warns_on_keyless_write_step(self):
        wf = self.wf([{"id": "w", "type": "cmd", "argv": ["x"]},
                      {"id": "k", "type": "cmd", "argv": ["x"], "idempotency_key": "k"},
                      {"id": "r", "type": "cmd", "argv": ["x"], "effect": "read"}])
        self.assertEqual(wr.validate(wf), [])
        warns = wr.warnings(wf)
        self.assertEqual(len(warns), 1)
        self.assertIn("w:", warns[0])
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(wr.main(["validate", "--workflow", wf["_path"]]), 0)
        self.assertIn("WARN", out.getvalue())
        self.assertIn("ok", out.getvalue())

    def test_cli_validate_exit_codes(self):
        bad = self.wf([{"id": "a", "type": "cmd", "argv": ["x"], "effect": "irreversible"}])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(wr.main(["validate", "--workflow", bad["_path"]]), 1)
            self.assertEqual(wr.main(["validate", "--workflow", str(HERE / "workflow-runner.example.json")]), 0)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(wr.main(["validate", "--workflow", str(self.dir / "missing.json")]), 2)
            self.assertEqual(wr.main(["run", "--workflow", bad["_path"], "--state-dir", str(self.dir / "s2")]), 2)


class TestRun(Base):
    def test_cmd_templating_and_json_output(self):
        wf = self.wf([
            {"id": "a", "type": "cmd", "effect": "read",
             "argv": [PY, "-c", "import json,sys; print(json.dumps({'v': sys.argv[1]}))", "{{params.x}}"]},
            {"id": "b", "type": "cmd", "effect": "read", "needs": ["a"],
             "argv": [PY, "-c", "import sys; print(sys.argv[1])", "got-{{steps.a.output.json.v}}"]}],
            params={"x": "hello"})
        r = self.runner(wf)
        self.assertEqual(r.start(run_id="r1"), "succeeded")
        self.assertEqual(self.state.outputs("r1")["b"]["stdout"].strip(), "got-hello")

    def test_unknown_template_fails_step(self):
        wf = self.wf([{"id": "a", "type": "cmd", "effect": "read", "argv": [PY, "-c", "1", "{{params.nope}}"]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertIn("unknown template name", self.state.steps("r1")["a"]["error"])

    def test_cmd_timeout(self):
        wf = self.wf([{"id": "a", "type": "cmd", "effect": "read", "timeout": 1,
                       "argv": [PY, "-c", "import time; time.sleep(5)"]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertIn("Timeout", self.state.steps("r1")["a"]["error"])

    def test_retry_then_success(self):
        wf = self.wf([{"id": "f", "type": "python", "target": f"{self.mod}:flaky", "args": {"fails": 2},
                       "effect": "read", "retry": {"max": 2, "backoff": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(self.state.steps("r1")["f"]["attempts"], 3)

    def test_retry_exhausted(self):
        wf = self.wf([{"id": "f", "type": "python", "target": f"{self.mod}:boom", "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertEqual(self.state.steps("r1")["f"]["attempts"], 2)

    def delivery_mod(self, body):
        (self.dir / f"{self.mod}.py").write_text(
            (self.dir / f"{self.mod}.py").read_text() + body, encoding="utf-8")

    def test_lost_ack_not_redelivered(self):
        log = self.dir / "deliveries.txt"
        self.delivery_mod(
            "def send(path, idempotency_key=None):\n"
            "    _app(path, 'x')\n"
            "    raise RuntimeError('connection reset after send')\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "effect": "write", "idempotency_key": "k1", "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "needs_review")
        self.assertEqual(log.read_text(), "x")  # one delivery, not two
        self.assertEqual(self.status("r1")["w"], "needs_review")
        self.assertEqual(self.state.q("SELECT status FROM effects")[0]["status"], "started")
        code, _, _ = self.cli("resume", "--workflow", wf["_path"], "--run", "r1")
        self.assertEqual(code, 1)

    def test_not_applied_is_retried(self):
        log = self.dir / "deliveries.txt"
        self.delivery_mod(
            "import workflow_runner as _wr\n"
            "def send(path, idempotency_key=None):\n"
            "    if not os.path.exists(path + '.tried'):\n"
            "        pathlib.Path(path + '.tried').write_text('1')\n"
            "        raise _wr.NotApplied('refused before sending')\n"
            "    _app(path, 'x'); return {'ok': True}\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "effect": "write", "idempotency_key": "k1", "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(log.read_text(), "x")
        self.assertEqual(self.state.steps("r1")["w"]["attempts"], 2)

    def test_dedupes_step_retried_with_same_key(self):
        log = self.dir / "keys.txt"
        self.delivery_mod(
            "def send(path, idempotency_key=None):\n"
            "    _app(path, str(idempotency_key) + '\\n')\n"
            "    if pathlib.Path(path).read_text().count('\\n') < 2: raise RuntimeError('lost ack')\n"
            "    return {'ok': True}\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "effect": "write", "idempotency_key": "k1", "dedupes": True, "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        keys = log.read_text().split()
        self.assertEqual(len(keys), 2)
        self.assertEqual(keys[0], keys[1])
        self.assertNotEqual(keys[0], "None")

    def test_cmd_receives_idempotency_key_env(self):
        out = self.dir / "env.txt"
        wf = self.wf([{"id": "c", "type": "cmd", "effect": "write", "idempotency_key": "k1",
                       "argv": [PY, "-c", f"import os, pathlib; pathlib.Path({str(out)!r}).write_text(os.environ['WORKFLOW_IDEMPOTENCY_KEY'])"]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(out.read_text(), self.state.steps("r1")["c"]["idem_key"])

    def test_cmd_nonzero_exit_still_retried(self):
        wf = self.wf([{"id": "c", "type": "cmd", "effect": "write", "retry": {"max": 1},
                       "argv": [PY, "-c", "import sys; sys.exit(3)"]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertEqual(self.state.steps("r1")["c"]["attempts"], 2)

    def test_recovery_after_review(self):
        log = self.dir / "deliveries.txt"
        self.delivery_mod(
            "def send(path, idempotency_key=None):\n"
            "    first = not os.path.exists(path)\n"
            "    _app(path, 'x')\n"
            "    if first: raise RuntimeError('lost ack')\n"
            "    return {'ok': True}\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "effect": "write", "idempotency_key": "k1", "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "needs_review")
        code, _, _ = self.cli("resume", "--workflow", wf["_path"], "--run", "r1", "--force", "w")
        self.assertEqual(code, 0)
        self.assertEqual(self.status("r1")["w"], "succeeded")
        self.assertEqual(log.read_text(), "xx")

    def test_non_boolean_dedupes_is_accepted_as_not_dedupes(self):
        """Audit d844713 row 1: a dedupes value that is not true is accepted, as the base accepted any key,
        and read as not dedupes."""
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:boom", "dedupes": "false"}])
        self.assertEqual([e for e in wr.validate(wf) if "dedupes" in e], [])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")

    def test_string_dedupes_never_retries(self):
        log = self.dir / "deliveries.txt"
        self.delivery_mod(
            "def send(path):\n"
            "    _app(path, 'x')\n"
            "    raise RuntimeError('lost ack')\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "effect": "write", "idempotency_key": "k1", "dedupes": "false", "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "needs_review")
        self.assertEqual(log.read_text(), "x")

    def test_positional_only_idempotency_key_not_passed_by_keyword(self):
        self.delivery_mod("def send(idempotency_key=None, /):\n    return {'ok': True}\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "effect": "write",
                       "idempotency_key": "k1"}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")

    def test_key_goes_to_the_decorator_that_declares_it(self):
        log = self.dir / "deliveries.txt"
        self.delivery_mod(
            "import functools\n"
            "def deduplicate(send):\n"
            "    seen = set()\n"
            "    @functools.wraps(send)\n"
            "    def wrapped(path, *, idempotency_key=None):\n"
            "        _app(path, 'k:' + str(idempotency_key) + '\\n')\n"
            "        if idempotency_key is not None and idempotency_key in seen: return {'dup': True}\n"
            "        seen.add(idempotency_key)\n"
            "        return send(path)\n"
            "    return wrapped\n"
            "@deduplicate\n"
            "def publish(path):\n"
            "    _app(path, 'sent\\n')\n"
            "    if pathlib.Path(path).read_text().count('sent') == 1: raise RuntimeError('lost reply')\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:publish", "args": {"path": str(log)},
                       "idempotency_key": "k1", "dedupes": True, "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        key = self.state.steps("r1")["w"]["idem_key"]
        self.assertEqual(log.read_text().split(), [f"k:{key}", "sent", f"k:{key}"])

    def test_var_kwargs_is_not_a_declaration_of_the_key(self):
        log = self.dir / "kwargs.txt"
        self.delivery_mod("def send(path, **kw):\n    _app(path, repr(sorted(kw)))\n    return {'ok': True}\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "effect": "write", "idempotency_key": "k1"}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(log.read_text(), "[]")

    def test_uncached_read_step_gets_no_key(self):
        out = self.dir / "env.txt"
        program = (f"import os, pathlib; "
                   f"pathlib.Path({str(out)!r}).write_text(repr(os.environ.get('WORKFLOW_IDEMPOTENCY_KEY')))")
        wf = self.wf([{"id": "parse", "type": "python", "effect": "read", "target": "json:loads",
                       "args": {"s": "[1]"}},
                      {"id": "c", "type": "cmd", "effect": "read", "argv": [PY, "-B", "-c", program]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(self.state.outputs("r1")["parse"], [1])
        self.assertEqual(out.read_text(), "None")

    def test_dedupes_python_target_without_the_key_keeps_the_retry(self):
        """Audit d844713 row 3: run no longer refuses a dedupes target that does not declare the key; the
        brief says dedupes steps "keep today's retry", and today's (base) call is fn(**args)."""
        log = self.dir / "deliveries.txt"
        self.delivery_mod("def send(path, **kw):\n    _app(path, 'x')\n    raise RuntimeError('lost ack')\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "effect": "write", "idempotency_key": "k1", "dedupes": True, "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertEqual(log.read_text(), "xx")
        self.assertEqual(self.state.steps("r1")["w"]["attempts"], 2)

    def test_cmd_step_own_idempotency_key_env_is_passed_as_written(self):
        """Audit d844713 row 6 (db1d321 F2): a non-empty WORKFLOW_IDEMPOTENCY_KEY in the step's own env
        reaches the command unchanged in every run, as at the base; an empty one gets the runner's key."""
        program = "import os; print(os.environ['WORKFLOW_IDEMPOTENCY_KEY'])"
        wf = self.wf([{"id": "c", "type": "cmd", "env": {"WORKFLOW_IDEMPOTENCY_KEY": "order-{{params.order}}"},
                       "argv": [PY, "-B", "-c", program]},
                      {"id": "e", "type": "cmd", "env": {"WORKFLOW_IDEMPOTENCY_KEY": ""},
                       "argv": [PY, "-B", "-c", program]}], params={"order": "42"})
        for run in ("r1", "r2"):
            self.assertEqual(self.runner(wf).start(run_id=run), "succeeded")
            self.assertEqual(self.state.outputs(run)["c"]["stdout"].strip(), "order-42")
            self.assertEqual(self.state.outputs(run)["e"]["stdout"].strip(), self.state.steps(run)["e"]["idem_key"])

    def test_python_list_args_are_not_coerced_into_kwargs(self):
        """Audit d844713 row 7 (db1d321 F3): args that are a JSON list are refused as keyword arguments, as
        fn(**args) refused them at the base, instead of being turned into a dict and recorded as done."""
        wf = self.wf([{"id": "regions", "type": "python", "target": "builtins:dict", "args": ["US", "UK"],
                       "effect": "read", "idempotency_key": "regions-tue"}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertNotIn("regions", self.state.outputs("r1"))
        self.assertIn("TypeError", self.state.steps("r1")["regions"]["error"])

    def test_signal_killed_write_cmd_is_retried(self):
        """Regression: the brief says "A `cmd` non-zero exit is retried as now", and a negative return
        code is a non-zero exit. A write cmd killed on attempt 1 and fine on attempt 2 succeeds."""
        marker = self.dir / "tried"
        program = ("import os, signal, sys, pathlib\n"
                   "m = pathlib.Path(sys.argv[1])\n"
                   "if not m.exists():\n"
                   "    m.write_text('1'); os.kill(os.getpid(), signal.SIGKILL)\n"
                   "print('{\"done\": true}')\n")
        wf = self.wf([{"id": "w", "type": "cmd", "effect": "write", "idempotency_key": "k1", "retry": {"max": 1},
                       "argv": [PY, "-B", "-c", program, str(marker)]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(self.state.steps("r1")["w"]["attempts"], 2)
        self.assertEqual([r["status"] for r in self.state.q("SELECT status FROM effects")], ["done"])

    def test_signal_killed_read_cmd_fails(self):
        program = "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"
        wf = self.wf([{"id": "c", "type": "cmd", "effect": "read", "argv": [PY, "-B", "-c", program]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertIn("signal", self.state.steps("r1")["c"]["error"])

    def test_not_applied_retried_through_the_cli_script(self):
        import subprocess
        log = self.dir / "deliveries.txt"
        self.delivery_mod(
            "def send(path):\n"
            "    from workflow_runner import NotApplied\n"
            "    marker = pathlib.Path(path + '.tried')\n"
            "    if not marker.exists():\n"
            "        marker.write_text('1')\n"
            "        raise NotApplied('refused before send')\n"
            "    _app(path, 'x')\n"
            "    return {'ok': True}\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "effect": "write", "idempotency_key": "k1", "retry": {"max": 1}}])
        p = subprocess.run([PY, "-B", str(HERE / "workflow_runner.py"), "run", "--workflow", wf["_path"],
                            "--run-id", "r1", "--state-dir", str(self.dir / "clistate")],
                           capture_output=True, text=True, cwd=str(self.dir))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(log.read_text(), "x")

    def test_lookalike_not_applied_is_still_ambiguous(self):
        log = self.dir / "deliveries.txt"
        self.delivery_mod(
            "class NotApplied(RuntimeError):\n"
            "    pass\n"
            "NotApplied.__module__ = '__main__'\n"
            "def send(path):\n"
            "    _app(path, 'x')\n"
            "    raise NotApplied('reply lost')\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "idempotency_key": "k1", "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "needs_review")
        self.assertEqual(log.read_text(), "x")
        self.assertEqual([r["status"] for r in self.state.q("SELECT status FROM effects")], ["started"])

    def test_forced_handler_runs_after_upstream_recovers(self):
        log = self.dir / "deliveries.txt"
        flag = self.dir / "check.flag"
        self.delivery_mod(
            "def check(flag):\n"
            "    if not pathlib.Path(flag).exists():\n"
            "        pathlib.Path(flag).write_text('1')\n"
            "        raise RuntimeError('offline')\n"
            "def send(path):\n"
            "    first = not os.path.exists(path)\n"
            "    _app(path, 'x')\n"
            "    if first: raise RuntimeError('reply lost')\n"
            "    return {'ok': True}\n")
        wf = self.wf([{"id": "a", "type": "python", "target": f"{self.mod}:check", "args": {"flag": str(flag)},
                       "effect": "read", "on_fail": "goto:w"},
                      {"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "handler": True, "idempotency_key": "k1", "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "needs_review")
        self.assertEqual(self.runner(wf).resume("r1", force=["w"]), "succeeded")
        self.assertEqual(self.status("r1")["w"], "succeeded")
        self.assertEqual([r["status"] for r in self.state.q("SELECT status FROM effects")], ["done"])
        self.assertEqual(log.read_text(), "xx")

    def test_cmd_nonzero_exit_with_invalid_utf8_stderr_is_retried(self):
        program = "import sys; sys.stderr.buffer.write(bytes([255])); sys.exit(3)"
        wf = self.wf([{"id": "c", "type": "cmd", "effect": "write", "retry": {"max": 1},
                       "argv": [PY, "-B", "-c", program]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertEqual(self.state.steps("r1")["c"]["attempts"], 2)
        self.assertEqual(self.state.q("SELECT status FROM effects"), [])

    def rollback_wf(self, log):
        # 'a' fails only in run "one" and then triggers rollback 'w'; the first rollback loses its reply
        self.delivery_mod(
            "def check(run):\n"
            "    if run == 'one': raise RuntimeError('offline')\n"
            "def rollback(path):\n"
            "    first = not os.path.exists(path)\n"
            "    _app(path, 'x')\n"
            "    if first: raise workflow_runner_timeout('lost reply')\n"
            "def workflow_runner_timeout(msg):\n"
            "    import workflow_runner\n"
            "    return workflow_runner.StepTimeout(msg)\n")
        return self.wf([{"id": "a", "type": "python", "target": f"{self.mod}:check", "effect": "read",
                         "args": {"run": "{{run.id}}"}, "on_fail": "goto:w"},
                        {"id": "w", "type": "python", "target": f"{self.mod}:rollback",
                         "args": {"path": str(log)}, "handler": True}])

    def test_force_does_not_leak_into_a_later_run(self):
        log = self.dir / "rollbacks.txt"
        r = self.runner(self.rollback_wf(log))
        self.assertEqual(r.start(run_id="one"), "needs_review")
        r.resume("one", force=["w"])
        self.assertEqual(log.read_text(), "xx")
        self.assertEqual(r.start(run_id="two"), "succeeded")
        self.assertEqual(self.status("two")["w"], "skipped")
        self.assertEqual(log.read_text(), "xx")

    def test_guard_reused_runner_unforced_resume_does_not_run_an_earlier_forced_handler(self):
        """Guard, not a regression test: it passes at every earlier commit (resume always reset the force);
        it pins the round-4 ruling that a resume of another run never sees an earlier force."""
        log = self.dir / "rollbacks.txt"
        r = self.runner(self.rollback_wf(log))
        self.assertEqual(r.start(run_id="one"), "needs_review")
        self.assertEqual(r.start(run_id="two"), "succeeded")
        r.resume("one", force=["w"])
        self.state.set_run("two", "failed")  # make run "two" resumable
        self.assertEqual(r.resume("two"), "succeeded")
        self.assertEqual(self.status("two")["w"], "skipped")
        self.assertEqual(log.read_text(), "xx")

    def test_refused_force_does_not_leak_into_a_later_run(self):
        log = self.dir / "rollbacks.txt"
        wf = self.rollback_wf(log)
        r = self.runner(wf)
        self.assertEqual(r.start(run_id="one"), "needs_review")
        self.runner(wf).resume("one", force=["w"])  # another runner resolves the review
        with self.assertRaises(wr.WorkflowError):
            r.resume("one", force=["w"])  # refused: 'w' is no longer in needs_review
        self.assertEqual(r.start(run_id="two"), "succeeded")
        self.assertEqual(self.status("two")["w"], "skipped")
        self.assertEqual(log.read_text(), "xx")

    def test_cmd_undecodable_stdout_fails_and_is_not_passed_on(self):
        sent = self.dir / "sent.txt"
        self.delivery_mod("def write(path, value):\n    _app(path, repr(value))\n")
        program = "import sys; sys.stdout.buffer.write(bytes([34, 255, 34]))"
        wf = self.wf([{"id": "read", "type": "cmd", "effect": "read", "argv": [PY, "-B", "-c", program]},
                      {"id": "write", "type": "python", "needs": ["read"], "target": f"{self.mod}:write",
                       "args": {"path": str(sent), "value": "{{steps.read.output.json}}"}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertEqual(self.status("r1"), {"read": "failed", "write": "skipped"})
        self.assertIn("stdout", self.state.steps("r1")["read"]["error"])
        self.assertIsNone(self.state.outputs("r1").get("read"))
        self.assertFalse(sent.exists())

    def test_cmd_write_with_undecodable_stdout_needs_review(self):
        program = "import sys; sys.stdout.buffer.write(bytes([34, 255, 34]))"
        wf = self.wf([{"id": "c", "type": "cmd", "effect": "write", "retry": {"max": 1},
                       "argv": [PY, "-B", "-c", program]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "needs_review")
        self.assertEqual(self.state.steps("r1")["c"]["attempts"], 1)
        self.assertEqual([r["status"] for r in self.state.q("SELECT status FROM effects")], ["started"])

    def test_cmd_nonzero_exit_with_unparseable_stdout_is_retried(self):
        program = "print('[' * 1000000); raise SystemExit(3)"
        wf = self.wf([{"id": "c", "type": "cmd", "retry": {"max": 1}, "argv": [PY, "-B", "-c", program]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertEqual(self.state.steps("r1")["c"]["attempts"], 2)
        self.assertEqual(self.state.q("SELECT status FROM effects"), [])

    def test_cmd_success_with_parser_breaking_stdout_has_no_json(self):
        program = "print('[' * 1000000)"
        wf = self.wf([{"id": "c", "type": "cmd", "effect": "read", "argv": [PY, "-B", "-c", program]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertNotIn("json", self.state.outputs("r1")["c"])

    def bump_wf(self, counter, **extra):
        step = {"id": "w", "type": "python", "target": f"{self.mod}:bump", "args": {"path": counter},
                "effect": "write"}
        step.update(extra)
        return self.wf([step])

    def test_keyless_write_step_runs_every_run(self):
        counter = str(self.dir / "count.txt")
        wf = self.bump_wf(counter)
        for rid in ("r1", "r2", "r3"):
            self.assertEqual(self.runner(wf).start(run_id=rid), "succeeded")
        self.assertEqual(Path(counter).read_text(), "3")

    def test_explicit_key_still_dedupes_across_runs(self):
        counter = str(self.dir / "count.txt")
        wf = self.bump_wf(counter, idempotency_key="daily")
        self.runner(wf).start(run_id="r1")
        self.runner(wf).start(run_id="r2")
        self.assertEqual(Path(counter).read_text(), "1")
        self.assertEqual(self.state.outputs("r2")["w"]["count"], 1)

    def crash_before_done(self, wf, run_id="r1"):
        """Run `wf` with the effects 'done' update failing, as if the process died after dispatch."""
        real = self.state.x

        def x(sql, args=()):
            if sql.startswith("UPDATE effects"):
                raise sqlite3.OperationalError("disk gone")
            return real(sql, args)
        self.state.x = x
        try:
            with self.assertRaises(sqlite3.OperationalError):
                self.runner(wf).start(run_id=run_id)
        finally:
            self.state.x = real

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = wr.main(list(args) + ["--state-dir", str(self.dir / "state")])
        return code, out.getvalue(), err.getvalue()

    def test_crash_between_dispatch_and_record_needs_review(self):
        counter = str(self.dir / "count.txt")
        wf = self.bump_wf(counter)
        self.crash_before_done(wf)
        self.assertEqual(Path(counter).read_text(), "1")
        code, _, err = self.cli("resume", "--workflow", wf["_path"], "--run", "r1")
        self.assertEqual(code, 1)
        self.assertEqual(Path(counter).read_text(), "1")  # not silently re-run
        self.assertEqual(self.status("r1")["w"], "needs_review")
        self.assertIn("step w: side effect may have run; review then re-run with --force w", err)
        code, _, _ = self.cli("resume", "--workflow", wf["_path"], "--run", "r1")  # and not skipped either
        self.assertEqual(code, 1)
        self.assertEqual(Path(counter).read_text(), "1")

    def test_needs_review_survives_resume_when_step_not_reached(self):
        counter, flag = str(self.dir / "count.txt"), self.dir / "flag"
        (self.dir / f"{self.mod}.py").write_text(
            (self.dir / f"{self.mod}.py").read_text() +
            "def flip(flag):\n"
            "    p = pathlib.Path(flag)\n"
            "    if not p.exists():\n"
            "        p.write_text('1'); raise RuntimeError('first time')\n"
            "    return {'ok': True}\n", encoding="utf-8")
        wf = self.wf([{"id": "a", "type": "python", "target": f"{self.mod}:flip", "args": {"flag": str(flag)},
                       "effect": "read", "on_fail": "goto:h"},
                      {"id": "h", "type": "python", "target": f"{self.mod}:bump", "args": {"path": counter},
                       "handler": True}])
        self.crash_before_done(wf)
        self.assertEqual(Path(counter).read_text(), "1")
        code, _, err = self.cli("resume", "--workflow", wf["_path"], "--run", "r1")
        self.assertEqual(code, 1)  # a succeeds now, h is not reached, yet the run must not be clean
        self.assertEqual(self.status("r1")["h"], "needs_review")
        self.assertEqual(self.state.q("SELECT status FROM runs")[0]["status"], "needs_review")
        self.assertEqual(self.state.q("SELECT status FROM effects")[0]["status"], "started")
        self.assertIn("--force h", err)
        self.assertEqual(Path(counter).read_text(), "1")

    def test_python_timeout_needs_review_not_rerun(self):
        counter = str(self.dir / "count.txt")
        (self.dir / f"{self.mod}.py").write_text(
            (self.dir / f"{self.mod}.py").read_text() +
            "def slow(path):\n"
            "    import time; time.sleep(0.4); return bump(path)\n", encoding="utf-8")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:slow", "args": {"path": counter},
                       "timeout": 0.05, "retry": {"max": 2, "backoff": 0}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "needs_review")
        self.assertEqual(self.status("r1")["w"], "needs_review")
        self.assertEqual(self.state.q("SELECT status FROM effects")[0]["status"], "started")
        import time
        time.sleep(0.6)  # the abandoned thread finishes its effect
        code, _, err = self.cli("resume", "--workflow", wf["_path"], "--run", "r1")
        self.assertEqual(code, 1)
        self.assertIn("--force w", err)
        self.assertEqual(Path(counter).read_text(), "1")  # one execution, not retried or re-run

    def test_cmd_timeout_needs_review(self):
        wf = self.wf([{"id": "c", "type": "cmd", "argv": [PY, "-c", "import time; time.sleep(5)"],
                       "timeout": 0.2}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "needs_review")
        self.assertEqual(self.state.q("SELECT status FROM effects")[0]["status"], "started")

    def test_force_reruns_one_step(self):
        counter, other = str(self.dir / "count.txt"), str(self.dir / "other.txt")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:bump", "args": {"path": counter}},
                      {"id": "o", "type": "python", "target": f"{self.mod}:bump", "args": {"path": other},
                       "needs": ["w"]}])
        self.crash_before_done(wf)
        code, _, _ = self.cli("resume", "--workflow", wf["_path"], "--run", "r1", "--force", "w")
        self.assertEqual(code, 0)
        self.assertEqual(Path(counter).read_text(), "2")
        self.assertEqual(Path(other).read_text(), "1")
        self.assertEqual(self.status("r1"), {"w": "succeeded", "o": "succeeded"})
        self.assertEqual(self.state.q("SELECT status FROM effects")[0]["status"], "done")

    def test_force_refuses_a_step_not_in_review(self):
        wf = self.bump_wf(str(self.dir / "count.txt"))
        self.runner(wf).start(run_id="r1")
        code, _, err = self.cli("resume", "--workflow", wf["_path"], "--run", "r1", "--force", "w")
        self.assertEqual(code, 2)
        self.assertIn("no step is needs_review", err)

    def test_force_on_run_is_refused(self):
        counter = str(self.dir / "count.txt")
        wf = self.bump_wf(counter)
        code, _, err = self.cli("run", "--workflow", wf["_path"], "--run-id", "r1", "--force", "w")
        self.assertEqual(code, 2)
        self.assertIn("--force", err)
        self.assertIn("resume", err)
        self.assertFalse(Path(counter).exists())

    def test_explicit_idempotency_key(self):
        counter = str(self.dir / "c.txt")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:bump",
                       "args": {"path": counter, "tag": "{{params.noise}}"},
                       "idempotency_key": "daily-{{params.day}}"}], params={"day": "d1", "noise": "1"})
        self.runner(wf).start(run_id="r1")
        self.runner(wf).start({"noise": "2"}, run_id="r2")
        self.assertEqual(Path(counter).read_text(), "1")

    def test_read_steps_rerun(self):
        counter = str(self.dir / "c.txt")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:bump", "args": {"path": counter},
                       "effect": "read"}])
        self.runner(wf).start(run_id="r1")
        self.runner(wf).start(run_id="r2")
        self.assertEqual(Path(counter).read_text(), "2")

    def test_on_fail_continue(self):
        wf = self.wf([{"id": "bad", "type": "python", "target": f"{self.mod}:boom", "on_fail": "continue"},
                      {"id": "after_bad", "type": "cmd", "argv": [PY, "-c", "1"], "effect": "read", "needs": ["bad"]},
                      {"id": "other", "type": "cmd", "argv": [PY, "-c", "1"], "effect": "read"}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertEqual(self.status("r1"), {"bad": "failed", "after_bad": "skipped", "other": "succeeded"})

    def test_on_fail_stop(self):
        wf = self.wf([{"id": "bad", "type": "python", "target": f"{self.mod}:boom"},
                      {"id": "z_other", "type": "cmd", "argv": [PY, "-c", "1"], "effect": "read"}])
        self.runner(wf).start(run_id="r1")
        self.assertEqual(self.status("r1")["z_other"], "not_run")

    def test_goto_handler(self):
        steps = [{"id": "work", "type": "python", "target": f"{self.mod}:{{fn}}", "on_fail": "goto:rollback"},
                 {"id": "next", "type": "cmd", "argv": [PY, "-c", "1"], "effect": "read", "needs": ["work"]},
                 {"id": "rollback", "type": "cmd", "argv": [PY, "-c", "print('rolled back')"], "handler": True}]
        ok = json.loads(json.dumps(steps).replace("{fn}", "flaky"))
        ok[0]["args"] = {"fails": 0}
        wf = self.wf(ok)
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(self.status("r1")["rollback"], "skipped")
        wf = self.wf(json.loads(json.dumps(steps).replace("{fn}", "boom")))
        self.assertEqual(self.runner(wf).start(run_id="r2"), "failed")
        st = self.status("r2")
        self.assertEqual((st["work"], st["rollback"], st["next"]), ("failed", "succeeded", "skipped"))

    def test_resume_skips_completed(self):
        counter, flag = str(self.dir / "c.txt"), self.dir / "ready.flag"
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:bump", "args": {"path": counter},
                       "effect": "read"},
                      {"id": "g", "type": "python", "target": f"{self.mod}:gate", "args": {"path": str(flag)},
                       "needs": ["w"], "effect": "read"},
                      {"id": "after", "type": "cmd", "argv": [PY, "-c", "1"], "effect": "read", "needs": ["g"]}])
        r = self.runner(wf)
        self.assertEqual(r.start(run_id="r1"), "failed")
        self.assertEqual(self.status("r1")["after"], "skipped")
        flag.write_text("x")
        self.assertEqual(r.resume("r1"), "succeeded")
        self.assertEqual(Path(counter).read_text(), "1")  # w not re-run

    def test_resume_refuses_changed_workflow(self):
        wf = self.wf([{"id": "bad", "type": "python", "target": f"{self.mod}:boom"}])
        self.runner(wf).start(run_id="r1")
        wf2 = dict(wf, steps=[{"id": "bad", "type": "cmd", "argv": [PY, "-c", "1"]}], _sha256="other")
        with self.assertRaises(wr.WorkflowError):
            self.runner(wf2).resume("r1")
        self.assertEqual(self.runner(wf2).resume("r1", allow_changed=True), "succeeded")

    def test_branch(self):
        steps = [{"id": "p", "type": "cmd", "effect": "read", "argv": [PY, "-c", "print('{\"n\": %s}')" % "{n}"]},
                 {"id": "b", "type": "branch", "needs": ["p"], "expr": "steps.p.output.json.n > 5 and params.go == 'y'",
                  "then": ["big"], "else": ["small"]},
                 {"id": "big", "type": "cmd", "effect": "read", "argv": [PY, "-c", "1"], "needs": ["b"]},
                 {"id": "small", "type": "cmd", "effect": "read", "argv": [PY, "-c", "1"], "needs": ["b"]},
                 {"id": "after_big", "type": "cmd", "effect": "read", "argv": [PY, "-c", "1"], "needs": ["big"]}]
        wf = self.wf(json.loads(json.dumps(steps).replace("{n}", "9")), params={"go": "y"})
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(self.status("r1"), {"p": "succeeded", "b": "succeeded", "big": "succeeded",
                                             "small": "skipped", "after_big": "succeeded"})
        wf = self.wf(json.loads(json.dumps(steps).replace("{n}", "1")), params={"go": "y"})
        self.runner(wf).start(run_id="r2")
        self.assertEqual((self.status("r2")["big"], self.status("r2")["after_big"], self.status("r2")["small"]),
                         ("skipped", "skipped", "succeeded"))

    def test_llm_step_with_fake_client(self):
        fc = FakeClient()
        wf = self.wf([{"id": "n", "type": "llm", "model": "claude-haiku-5-5", "prompt": "Notes for {{params.v}}"}],
                     params={"v": "1.2"})
        self.assertEqual(self.runner(wf, client=fc).start(run_id="r1"), "succeeded")
        self.assertEqual(self.state.outputs("r1")["n"]["text"], "- bullet [ok]")
        req = fc.requests[0]
        msgs = req["messages"] if isinstance(req, dict) else req.messages
        self.assertEqual(msgs[0]["content"], "Notes for 1.2")

    def test_llm_without_client_fails(self):
        wf = self.wf([{"id": "n", "type": "llm", "prompt": "x"}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")


class TestApprovals(Base):
    def gated(self, **appr):
        counter = str(self.dir / "deploy.txt")
        a = {"id": "ok", "type": "approval", "needs": ["build"], "timeout": 3600,
             "message": "Deploy {{params.env}}?", "show": {"build": "{{steps.build.output.stdout}}"}}
        a.update(appr)
        return self.wf([{"id": "build", "type": "cmd", "effect": "read", "argv": [PY, "-c", "print('b1')"]}, a,
                        {"id": "deploy", "type": "python", "target": f"{self.mod}:bump", "args": {"path": counter},
                         "needs": ["ok"], "effect": "irreversible"}], params={"env": "staging"}), counter

    def test_pause_approve_resume(self):
        wf, counter = self.gated()
        clock = Clock()
        r = self.runner(wf, clock=clock)
        self.assertEqual(r.start(run_id="r1", by="requester"), "paused")
        req = json.loads((self.dir / "state" / "approvals" / "r1" / "ok.request.json").read_text())
        self.assertEqual(req["message"], "Deploy staging?")
        self.assertEqual(req["show"]["build"].strip(), "b1")
        self.assertEqual(req["on_timeout"], "REJECTED")
        self.assertIn("deploy", req["gates"])
        self.assertFalse(Path(counter).exists())
        self.assertEqual(r.resume("r1"), "paused")  # still pending
        wr.resolve_approval(self.state, "r1", "ok", "approved", "release-approver", "looks good", clock=clock)
        self.assertEqual(r.resume("r1"), "succeeded")
        self.assertEqual(Path(counter).read_text(), "1")
        self.assertEqual(self.state.outputs("r1")["ok"]["approved_by"], "release-approver")
        self.assertTrue((self.dir / "state" / "approvals" / "r1" / "ok.decision.json").exists())
        with self.assertRaises(wr.WorkflowError):  # cannot decide twice
            wr.resolve_approval(self.state, "r1", "ok", "rejected", "x", "", clock=clock)

    def test_reject(self):
        wf, counter = self.gated()
        r = self.runner(wf, clock=Clock())
        r.start(run_id="r1", by="requester")
        wr.resolve_approval(self.state, "r1", "ok", "rejected", "release-approver", "no", clock=Clock())
        self.assertEqual(r.resume("r1"), "rejected")
        self.assertEqual(self.status("r1")["deploy"], "skipped")
        self.assertFalse(Path(counter).exists())

    def test_timeout_rejects_never_approves(self):
        wf, counter = self.gated(timeout=60)
        clock = Clock()
        r = self.runner(wf, clock=clock)
        r.start(run_id="r1", by="requester")
        clock.t += 61
        self.assertEqual(r.resume("r1"), "rejected")
        self.assertEqual(self.state.approval("r1", "ok")["decided_by"], "timeout")
        self.assertFalse(Path(counter).exists())

    def test_late_approval_becomes_rejection(self):
        wf, counter = self.gated(timeout=60)
        clock = Clock()
        r = self.runner(wf, clock=clock)
        r.start(run_id="r1", by="requester")
        clock.t += 120
        got = wr.resolve_approval(self.state, "r1", "ok", "approved", "release-approver", "late", clock=clock)
        self.assertEqual(got, "rejected")
        self.assertEqual(r.resume("r1"), "rejected")

    def test_attribution_rules(self):
        wf, _ = self.gated(approvers=["release-approver"])
        self.runner(wf, clock=Clock()).start(run_id="r1", by="release-approver")
        with self.assertRaises(wr.WorkflowError):
            wr.resolve_approval(self.state, "r1", "ok", "approved", "", "x", clock=Clock())
        with self.assertRaises(wr.WorkflowError):
            wr.resolve_approval(self.state, "r1", "ok", "approved", "someone-else", "x", clock=Clock())
        with self.assertRaises(wr.WorkflowError):  # self-approval
            wr.resolve_approval(self.state, "r1", "ok", "approved", "release-approver", "x", clock=Clock())

    def test_cli_round_trip(self):
        wf, counter = self.gated()
        sd = str(self.dir / "cli")
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(wr.main(["run", "--workflow", wf["_path"], "--state-dir", sd, "--run-id", "c1",
                                      "--by", "requester"]), 0)
            self.assertIn("PAUSED", out.getvalue())
            self.assertEqual(wr.main(["approve", "--state-dir", sd, "--run", "c1", "--step", "ok",
                                      "--by", "release-approver", "--note", "ok"]), 0)
            self.assertEqual(wr.main(["resume", "--workflow", wf["_path"], "--state-dir", sd, "--run", "c1"]), 0)
            self.assertEqual(wr.main(["status", "--state-dir", sd, "--run", "c1"]), 0)
        self.assertIn("approved by release-approver", out.getvalue())
        self.assertEqual(Path(counter).read_text(), "1")


class TestPlanGraphExport(Base):
    def setUp(self):
        super().setUp()
        self.ex = wr.load_workflow(HERE / "workflow-runner.example.json")

    def test_plan_and_graph(self):
        lines = "\n".join(wr.plan_lines(self.ex, {"env": "staging"}))
        self.assertIn("gated by sign_off", lines)
        g = wr.mermaid(self.ex)
        self.assertIn('sign_off{{"sign_off<br/>approval"}}', g)
        self.assertIn("has_rows -->|then| sign_off", g)
        self.assertIn("class publish irreversible", g)
        self.assertIn("publish -. on_fail .-> rollback", g)

    def test_example_runs_until_approval(self):
        # The shipped example says `python`; run a copy that uses this interpreter.
        wf = json.loads(json.dumps(self.ex))
        for step in wf["steps"]:
            argv = step.get("argv")
            if argv and argv[0] == "python":
                argv[0] = sys.executable
        r = self.runner(wf, clock=Clock(), client=FakeClient())
        self.assertEqual(r.start(run_id="e1", by="requester"), "paused")
        st = self.status("e1")
        self.assertEqual((st["sign_off"], st["report_empty"], st["publish"]),
                         ("waiting_approval", "skipped", "pending"))

    def test_exports(self):
        asl = json.loads(wr.export(self.ex, "step-functions"))
        self.assertIn("NOT EXECUTED", asl["Comment"])
        self.assertEqual(asl["States"]["has_rows"]["Type"], "Choice")
        self.assertIn("waitForTaskToken", asl["States"]["sign_off"]["Resource"])
        self.assertEqual(asl["States"]["publish"]["Catch"][0]["Next"], "rollback")
        adf = json.loads(wr.export(self.ex, "azure-data-factory"))
        types = {a["name"]: a["type"] for a in adf["properties"]["activities"]}
        self.assertEqual((types["sign_off"], types["has_rows"], types["build"]), ("WebHook", "IfCondition", "Custom"))
        dag = wr.export(self.ex, "airflow")
        compile(dag, "dag.py", "exec")
        self.assertIn("t_build >> t_profile", dag)
        gha = wr.export(self.ex, "github-actions")
        self.assertIn("workflow_dispatch", gha)
        self.assertIn("environment: approval-sign_off", gha)
        self.assertIn("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1", gha)
        self.assertIn("timeout-minutes", gha)
        self.assertIn("needs.has_rows.outputs.take == 'then'", gha)
        self.assertNotIn("${{ github", gha)


class TestCoverageGaps(Base):
    """One test per gap found while verifying Task 8 that no earlier test pins."""

    delivery_mod, cli = TestRun.delivery_mod, TestRun.cli

    def effects(self):
        return [r["status"] for r in self.state.q("SELECT status FROM effects")]

    def extra_mod(self, body):
        name = f"{self.mod}_{uuid.uuid4().hex[:6]}"
        (self.dir / f"{name}.py").write_text(body, encoding="utf-8")
        return name

    # -- no dedupes preflight (audit d844713 row 3: removed; these were the tests pinning its costs)

    def test_dedupes_target_is_not_imported_before_its_approval(self):
        """A dedupes target module is imported only when its step runs, as every target was at the base."""
        marker = self.dir / "imported.txt"
        mod = self.extra_mod(f"import pathlib\npathlib.Path({str(marker)!r}).write_text('x')\n"
                             "def send(idempotency_key=None):\n    return {'ok': True}\n")
        wf = self.wf([{"id": "ok", "type": "approval", "timeout": 3600, "message": "go?"},
                      {"id": "w", "type": "python", "target": f"{mod}:send", "needs": ["ok"],
                       "idempotency_key": "k1", "dedupes": True}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "paused")
        self.assertEqual(self.status("r1")["w"], "pending")
        self.assertFalse(marker.exists())

    def test_unimportable_dedupes_target_on_a_branch_not_taken_does_not_stop_the_run(self):
        counter = self.dir / "count.txt"
        wf = self.wf([{"id": "b", "type": "branch", "expr": "params.go == 'y'", "then": ["a"], "else": ["w"]},
                      {"id": "a", "type": "python", "target": f"{self.mod}:bump", "args": {"path": str(counter)},
                       "needs": ["b"]},
                      {"id": "w", "type": "python", "target": f"{self.mod}_missing:send", "needs": ["b"],
                       "idempotency_key": "k1", "dedupes": True}], params={"go": "y"})
        code, _, err = self.cli("run", "--workflow", wf["_path"], "--run-id", "r1")
        self.assertEqual(code, 0, err)
        self.assertEqual(counter.read_text(), "1")
        self.assertEqual(self.status("r1")["w"], "skipped")

    def test_dedupes_module_that_an_earlier_step_generates_can_be_used(self):
        name = f"{self.mod}_generated"
        source = "def send(idempotency_key=None):\n    return {'ok': True}\n"
        program = f"import pathlib; pathlib.Path({str(self.dir / (name + '.py'))!r}).write_text({source!r})"
        wf = self.wf([{"id": "gen", "type": "cmd", "effect": "read", "argv": [PY, "-B", "-c", program]},
                      {"id": "w", "type": "python", "target": f"{name}:send", "needs": ["gen"],
                       "idempotency_key": "k1", "dedupes": True}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(self.state.outputs("r1")["w"], {"ok": True})

    def test_resume_calls_a_dedupes_target_as_loaded_without_a_check(self):
        mod = self.extra_mod("def send(idempotency_key=None):\n    return {'ok': True}\n")
        wf = self.wf([{"id": "ok", "type": "approval", "timeout": 3600, "message": "go?"},
                      {"id": "w", "type": "python", "target": f"{mod}:send", "needs": ["ok"],
                       "idempotency_key": "k1", "dedupes": True}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "paused")
        if str(self.dir) not in sys.path:
            sys.path.insert(0, str(self.dir))
        __import__(mod).send = lambda: {"ok": "replaced"}  # the target changes while the run is paused
        wr.resolve_approval(self.state, "r1", "ok", "approved", "release-approver", "go")
        self.assertEqual(self.runner(wf).resume("r1"), "succeeded")
        self.assertEqual(self.state.outputs("r1")["w"], {"ok": "replaced"})

    @unittest.expectedFailure
    def test_target_import_raising_system_exit_does_not_escape_open_gap(self):
        """Open gap, the same at 15a6e0f: a python target whose import raises SystemExit escapes run_step
        (it catches Exception only), so the CLI can exit with that code, even 0. It used to be pinned on the
        dedupes preflight, which audit d844713 removed; the escape is now from the step, as at the base."""
        mod = self.extra_mod("raise SystemExit(0)\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{mod}:send", "idempotency_key": "k1",
                       "dedupes": True}])
        got = None
        try:
            self.runner(wf).start(run_id="r1")
        except BaseException as exc:  # noqa: B902 - the point is what escapes
            got = exc
        self.assertIsNone(got)

    def test_target_import_lets_keyboard_interrupt_through(self):
        """Ctrl-C during a target import is the operator stopping the process; it is not caught."""
        mod = self.extra_mod("raise KeyboardInterrupt\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{mod}:send", "idempotency_key": "k1",
                       "dedupes": True}])
        with self.assertRaises(KeyboardInterrupt):
            self.runner(wf).start(run_id="r1")

    # -- key passing

    def test_cached_step_with_unsignaturable_builtin_gets_no_key(self):
        """Pins the key rule: a callable inspect cannot read (a builtin type) does not declare the key,
        so a cached step calls it without one and succeeds."""
        wf = self.wf([{"id": "w", "type": "python", "target": "builtins:dict", "args": {"a": 1},
                       "idempotency_key": "k1"}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(self.state.outputs("r1")["w"], {"a": 1})

    def test_cached_step_with_partial_target_gets_the_key_it_declares(self):
        """Pins the key rule for a functools.partial: its own signature (follow_wrapped=False) still
        shows idempotency_key from the function it binds, so the key is passed."""
        log = self.dir / "keys.txt"
        self.delivery_mod("import functools\n"
                          "def _send(path, tag, idempotency_key=None):\n"
                          "    _app(path, tag + ':' + str(idempotency_key))\n    return {'ok': True}\n"
                          "send_p = functools.partial(_send, tag='p')\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send_p", "args": {"path": str(log)},
                       "idempotency_key": "k1", "dedupes": True}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(log.read_text(), "p:" + self.state.steps("r1")["w"]["idem_key"])

    # -- return codes and output

    def test_signal_killed_cached_read_step_is_retried(self):
        """Pins the brief: the ambiguous-failure rule covers non-read effects only, so a read step with a
        declared idempotency_key (cached) is retried after a signal kill, then fails."""
        program = "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"
        wf = self.wf([{"id": "c", "type": "cmd", "effect": "read", "idempotency_key": "k1", "retry": {"max": 1},
                       "argv": [PY, "-B", "-c", program]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertEqual(self.state.steps("r1")["c"]["attempts"], 2)
        self.assertEqual(self.effects(), [])

    def test_signal_killed_dedupes_write_cmd_is_retried(self):
        """Pins the dedupes promise: the destination deduplicates on WORKFLOW_IDEMPOTENCY_KEY, so even an
        ambiguous signal kill of a write step is retried rather than sent to review."""
        program = "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"
        wf = self.wf([{"id": "w", "type": "cmd", "effect": "write", "idempotency_key": "k1", "dedupes": True,
                       "retry": {"max": 1}, "argv": [PY, "-B", "-c", program]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")
        self.assertEqual(self.state.steps("r1")["w"]["attempts"], 2)
        self.assertEqual(self.effects(), [])

    @unittest.expectedFailure
    def test_python_step_own_idempotency_key_argument_is_passed_as_written_open_gap(self):
        """Open gap: a step whose args hold a non-null idempotency_key should hand the target that value,
        not the runner's hash, so a destination that deduplicates on it sees one charge across two runs.
        Passing it was tried and broke the null case (see the next test), so it is reverted."""
        ledger = self.dir / "charges.json"
        self.delivery_mod(
            "import json\n"
            "def charge(order, ledger, idempotency_key):\n"
            "    p = pathlib.Path(ledger)\n"
            "    seen = json.loads(p.read_text()) if p.exists() else {}\n"
            "    seen.setdefault(idempotency_key, order)\n"
            "    p.write_text(json.dumps(seen))\n"
            "    return {'charged': order}\n")
        wf = self.wf([{"id": "c", "type": "python", "target": f"{self.mod}:charge", "effect": "write",
                       "args": {"order": "{{params.order}}", "ledger": str(ledger),
                                "idempotency_key": "order-{{params.order}}"}}], params={"order": "42"})
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(self.runner(wf).start(run_id="r2"), "succeeded")
        self.assertEqual(json.loads(ledger.read_text()), {"order-42": "42"})

    def test_null_idempotency_key_in_args_does_not_switch_dedupes_off(self):
        """Regression: with "dedupes": true and args {"idempotency_key": null}, the target still gets the
        runner's key, so a retry after a lost reply is deduplicated."""
        log = self.dir / "keys.txt"
        self.delivery_mod(
            "def dsend(path, idempotency_key=None):\n"
            "    _app(path, repr(idempotency_key) + '\\n')\n"
            "    if pathlib.Path(path).read_text().count('\\n') == 1: raise RuntimeError('lost reply')\n"
            "    return {'ok': True}\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:dsend", "idempotency_key": "order-42",
                       "dedupes": True, "retry": {"max": 1},
                       "args": {"path": str(log), "idempotency_key": None}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        key = self.state.steps("r1")["w"]["idem_key"]
        self.assertEqual(log.read_text().split(), [repr(key), repr(key)])

    @unittest.expectedFailure
    def test_key_reaches_target_behind_functools_wraps_decorator(self):
        """Open gap, pre-existing: the task text says the key goes to a python step "only when the
        target function accepts it (checked with inspect.signature)". inspect.signature follows
        functools.wraps and reports idempotency_key, but the runner uses follow_wrapped=False and
        ignores **kwargs, so the target gets no key and "dedupes": true is refused."""
        out = self.dir / "got.txt"
        self.delivery_mod(
            "import functools\n"
            "def logged(fn):\n"
            "    @functools.wraps(fn)\n"
            "    def wrapper(*args, **kwargs):\n"
            "        return fn(*args, **kwargs)\n"
            "    return wrapper\n"
            "@logged\n"
            "def wsend(path, idempotency_key=None):\n"
            "    pathlib.Path(path).write_text(repr(idempotency_key))\n"
            "    return {'sent': True}\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:wsend", "effect": "write",
                       "idempotency_key": "k1", "dedupes": True, "args": {"path": str(out)}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(out.read_text(), repr(self.state.steps("r1")["w"]["idem_key"]))

    @unittest.skipUnless(sys.version_info >= (3, 14), "annotations are evaluated at def time before 3.14")
    @unittest.expectedFailure
    def test_a_target_with_a_type_checking_only_annotation_still_runs(self):
        """Third pass at a01e308, Task 8 F3, REGRESSION against 15a6e0f (Python 3.14 only, where annotations
        are lazy). Wanted: a target whose annotation names a type imported under TYPE_CHECKING runs and the
        step succeeds. Now: the runner's inspect.signature call evaluates the annotation, raises NameError
        before the target is called, and the step goes to needs_review."""
        mod = self.extra_mod("import typing\n"
                             "if typing.TYPE_CHECKING:\n"
                             "    from collections.abc import Mapping\n"
                             "def publish(payload: Mapping[str, str]):\n"
                             "    return payload['id']\n")
        wf = self.wf([{"id": "publish", "type": "python", "target": f"{mod}:publish",
                       "args": {"payload": {"id": "42"}}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(self.state.outputs("r1")["publish"], "42")

    def test_write_cmd_with_invalid_utf8_stderr_at_exit_0_needs_review(self):
        """Pins the documented choice (same as before the task): on exit 0 stderr must decode too, as it
        is passed on; if it does not, a write step that did run goes to review."""
        program = "import sys; sys.stderr.buffer.write(bytes([255])); print('{}')"
        wf = self.wf([{"id": "w", "type": "cmd", "effect": "write", "argv": [PY, "-B", "-c", program]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "needs_review")
        self.assertIn("stderr", self.state.steps("r1")["w"]["error"])
        self.assertEqual(self.effects(), ["started"])

    # -- deterministic failures before any effect (deferred in review)

    @unittest.expectedFailure
    def test_write_step_with_missing_module_fails_without_review(self):
        """Open gap (deferred): an ImportError means the step never ran, yet a write step goes to
        needs_review because every non-NotApplied exception is treated as ambiguous."""
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}_absent:send", "effect": "write"}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")

    @unittest.expectedFailure
    def test_write_step_with_bad_arguments_fails_without_review(self):
        """Open gap (deferred): arguments the target does not accept fail before it runs, yet a write
        step goes to needs_review."""
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:bump", "args": {"nope": 1},
                       "effect": "write"}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")

    @unittest.expectedFailure
    def test_write_cmd_with_missing_binary_fails_without_review(self):
        """Open gap (deferred): a binary that does not exist never ran, yet a write cmd step goes to
        needs_review."""
        wf = self.wf([{"id": "w", "type": "cmd", "effect": "write", "argv": [str(self.dir / "no-such-binary")]}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "failed")

    # -- forced handlers

    def test_forced_handler_without_needs_runs_at_its_declaration_position(self):
        """Pins the documented --force behaviour: a forced handler runs although its trigger did not fire,
        in topological order, so one with no needs declared first runs before its trigger reruns."""
        log = self.dir / "order.txt"
        flag = self.dir / "check.flag"
        self.delivery_mod(
            "def check(path, flag):\n"
            "    _app(path, 'a ')\n"
            "    if not pathlib.Path(flag).exists():\n"
            "        pathlib.Path(flag).write_text('1')\n"
            "        raise RuntimeError('offline')\n"
            "def roll(path):\n"
            "    first = 'w' not in pathlib.Path(path).read_text()\n"
            "    _app(path, 'w ')\n"
            "    if first: raise RuntimeError('reply lost')\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:roll", "args": {"path": str(log)},
                       "handler": True, "idempotency_key": "k1"},
                      {"id": "a", "type": "python", "target": f"{self.mod}:check", "effect": "read",
                       "args": {"path": str(log), "flag": str(flag)}, "on_fail": "goto:w"}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "needs_review")
        self.assertEqual(self.runner(wf).resume("r1", force=["w"]), "succeeded")
        self.assertEqual(log.read_text().split(), ["a", "w", "w", "a"])

    # -- parked at the round cap (final adversary, eed54e7)

    def test_llm_dedupes_write_keeps_todays_retry(self):
        """Audit d844713 row 2: "dedupes": true on an llm step is accepted, as at the base, and the brief's
        rule applies to it: "The exceptions are "dedupes": true steps, which keep today's retry"."""
        calls = []

        class Client:
            def call(self, req):
                calls.append(req)
                if len(calls) == 1:
                    raise RuntimeError("lost reply")
                return {"text": "ok"}

        wf = self.wf([{"id": "w", "type": "llm", "effect": "write", "prompt": "submit", "dedupes": True,
                       "idempotency_key": "order42", "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf, client=Client()).start(run_id="r1"), "succeeded")
        self.assertEqual(len(calls), 2)

    def test_python_retry_calls_a_replacement_target_as_loaded(self):
        """Audit d844713 row 4: each attempt calls the target as loaded, with the key only if that callable
        declares it; a dedupes target is no longer refused per attempt."""
        log = self.dir / "keys.txt"
        self.delivery_mod(
            "def fallback(path):\n"
            "    _app(path, 'None\\n')\n"
            "def send(path, idempotency_key):\n"
            "    _app(path, idempotency_key + '\\n')\n"
            "    globals()['send'] = fallback\n"
            "    raise RuntimeError('lost reply')\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "dedupes": True, "idempotency_key": "order42", "retry": {"max": 1}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        key = self.state.steps("r1")["w"]["idem_key"]
        self.assertEqual(log.read_text().split(), [key, "None"])

    def test_dedupes_is_accepted_on_every_step_type(self):
        """Audit d844713 rows 1 and 2: validate does not check dedupes, as the base did not check unknown
        keys, whatever the step type or value."""
        steps = {"llm": {"prompt": "p"}, "approval": {}, "branch": {"expr": "True"},
                 "cmd": {"argv": ["true"]}, "python": {"target": f"{self.mod}:boom"}}
        for t, extra in steps.items():
            for value in (True, False, "yes", 1, None):
                with self.subTest(type=t, dedupes=value):
                    wf = self.wf([dict({"id": "w", "type": t, "dedupes": value}, **extra)])
                    self.assertEqual([e for e in wr.validate(wf) if "dedupes" in e], [])

    def test_dedupes_target_without_the_key_is_called(self):
        """Audit d844713 row 4: a dedupes target that does not declare the key is called with its args, as
        the base called it, and succeeds."""
        log = self.dir / "keys.txt"
        self.delivery_mod("def nokey(path):\n    _app(path, 'called\\n')\n")
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:nokey", "args": {"path": str(log)},
                       "effect": "write", "dedupes": True, "idempotency_key": "order42", "retry": {"max": 2}}])
        self.assertEqual(self.runner(wf).start(run_id="r1"), "succeeded")
        self.assertEqual(log.read_text(), "called\n")

    @unittest.expectedFailure
    def test_exception_with_undecodable_text_still_records_needs_review(self):
        """Parked gap (adversary eed54e7 F3): an exception whose message holds a lone surrogate makes SQLite
        refuse the needs_review error text, so the run and step stay 'running'. Parked at the round cap by a
        controller ruling."""
        self.delivery_mod(
            "def send(path):\n"
            "    _app(path, 'x')\n"
            "    raise RuntimeError(b'lost reply \\xff'.decode('utf-8', 'surrogateescape'))\n")
        log = self.dir / "deliveries.txt"
        wf = self.wf([{"id": "w", "type": "python", "target": f"{self.mod}:send", "args": {"path": str(log)},
                       "idempotency_key": "order42", "retry": {"max": 1}}])
        try:
            result = self.runner(wf).start(run_id="r1")
        except UnicodeEncodeError as exc:
            result = f"raised {type(exc).__name__}"
        got = (result, self.state.run("r1")["status"], self.status("r1")["w"], self.effects(), log.read_text())
        self.assertEqual(got, ("needs_review", "needs_review", "needs_review", ["started"], "x"))

    # -- documentation and hygiene findings

    def test_docstring_keeps_the_irreversible_rule_under_effect(self):
        """Regression (review, round 1): the irreversible-needs-approval line had drifted under dedupes."""
        doc = wr.__doc__
        self.assertLess(doc.index("An irreversible step must have an approval"), doc.index("    dedupes "))

    def test_docs_say_force_is_scoped_and_runs_an_untriggered_handler(self):
        """Regression (review, round 3): the docs did not say --force runs a handler whose trigger did not
        fire, nor that a force applies to one resume of one run."""
        for text in (wr.__doc__, (HERE / "README.md").read_text(encoding="utf-8")):
            flat = " ".join(text.split())
            self.assertIn("one resume of", flat)
            self.assertIn("trigger", flat)

    def test_docs_no_longer_describe_a_dedupes_preflight(self):
        """Audit d844713 row 3: the preflight is removed, so neither the README nor the docstring may still
        describe it."""
        for text in (wr.__doc__, (HERE / "README.md").read_text(encoding="utf-8")):
            flat = " ".join(text.split())
            for phrase in ("preflight", "before any step runs", "earlier step generates"):
                self.assertNotIn(phrase, flat)

    def test_this_suite_opens_no_file_without_closing_it(self):
        """Regression (checks, round 1): new tests leaked open files (ResourceWarning in the gate)."""
        src = Path(__file__).read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"\bopen\([^)]*\)\.(?:read|write)\(", src), [])


if __name__ == "__main__":
    unittest.main()
