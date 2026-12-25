import datetime as dt
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_audit as la  # noqa: E402
from _kitpath import resolve  # noqa: E402

spec = importlib.util.spec_from_file_location("cef", str(HERE.parent / "siem" / "cef.py"))
cef = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cef)


def ev(i=0, **kw):
    e = {"actor": f"svc-{i % 2}", "purpose": "triage", "provider": "anthropic", "model": "claude-sonnet-5-5",
         "params": {"max_tokens": 100}, "tokens": {"input_tokens": 10, "output_tokens": 5},
         "cost": 0.001, "tool_calls": ["lookup"] if i % 3 == 0 else [],
         "prompt": f"contact a.person@example.com about item {i}", "response": "ok"}
    e.update(kw)
    return e


class Clock:
    def __init__(self, start):
        self.t = start

    def __call__(self):
        return self.t


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.log = self.d / "llm.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def lines(self, p=None):
        return (p or self.log).read_text(encoding="utf-8").splitlines()

    def write(self, lines, p=None):
        (p or self.log).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_chain_and_fields(self):
        log = la.AuditLog(self.log)
        recs = [log.append(ev(i)) for i in range(4)]
        self.assertEqual([r["seq"] for r in recs], [1, 2, 3, 4])
        self.assertEqual(recs[0]["prev_sha256"], la.GENESIS)
        self.assertEqual(recs[1]["prev_sha256"], recs[0]["sha256"])
        for f in la.FIELDS:
            self.assertIn(f, recs[0])
        self.assertEqual(la.verify(self.log), [])
        text = self.log.read_text(encoding="utf-8")
        self.assertNotIn("a.person@example.com", text)          # hash mode stores no content
        self.assertEqual(recs[0]["prompt_sha256"], la.sha256_text(ev(0)["prompt"]))

    def test_detects_edit(self):
        log = la.AuditLog(self.log)
        for i in range(3):
            log.append(ev(i))
        ls = self.lines()
        r = json.loads(ls[1])
        r["cost"] = 0.0
        ls[1] = la.canonical(r)
        self.write(ls)
        probs = la.verify(self.log)
        self.assertTrue(any("edited" in p for p in probs), probs)
        self.assertEqual(la.main(["verify", "--log", str(self.log)]), 1)

    def test_detects_rehashed_edit_via_chain(self):
        log = la.AuditLog(self.log)
        for i in range(3):
            log.append(ev(i))
        ls = self.lines()
        r = json.loads(ls[1])
        r["actor"] = "someone-else"
        r["sha256"] = la.record_hash(r)          # attacker recomputes the record's own hash
        ls[1] = la.canonical(r)
        self.write(ls)
        self.assertTrue(any("does not link" in p for p in la.verify(self.log)))

    def test_detects_gap_and_reorder(self):
        log = la.AuditLog(self.log)
        for i in range(4):
            log.append(ev(i))
        ls = self.lines()
        self.write([ls[0], ls[1], ls[3]])
        self.assertTrue(any("gap" in p for p in la.verify(self.log)))
        self.write([ls[0], ls[2], ls[1], ls[3]])
        probs = la.verify(self.log)
        self.assertTrue(any("reordered" in p for p in probs), probs)
        self.write(ls[1:])
        self.assertTrue(any("head truncated" in p for p in la.verify(self.log)))
        self.assertEqual(la.verify(self.log, allow_truncated_head=True), [])

    def test_redacted_mode(self):
        rec = la.AuditLog(self.log, content="redacted").append(ev(0))
        self.assertIn("[EMAIL]", rec["content"]["prompt"])
        self.assertEqual(rec["redaction_profile"], "builtin-basic")
        rec2 = la.AuditLog(self.log, content="redacted", redact=lambda s: "X").append(ev(1))
        self.assertEqual(rec2["content"]["prompt"], "X")
        self.assertEqual(la.verify(self.log), [])

    def test_full_mode_separate_file(self):
        rec = la.AuditLog(self.log, content="full").append(ev(0))
        self.assertNotIn("a.person@example.com", self.log.read_text(encoding="utf-8"))
        cf = self.d / "llm.content.jsonl"
        self.assertIn("a.person@example.com", cf.read_text(encoding="utf-8"))
        self.assertTrue(rec["content_ref"])
        self.assertEqual(la.verify_content(self.log), [])
        cf.write_text(cf.read_text(encoding="utf-8").replace("item 0", "item 9"), encoding="utf-8")
        self.assertEqual(len(la.verify_content(self.log)), 1)
        self.assertEqual(la.log_files(self.log), [self.log])      # content file is not a log file

    def test_daily_rotation_carries_chain(self):
        clock = Clock(dt.datetime(2026, 1, 1, 23, 59, tzinfo=dt.timezone.utc))
        log = la.AuditLog(self.log, rotate="daily", clock=clock)
        a = log.append(ev(0))
        log.append(ev(1))
        clock.t = dt.datetime(2026, 1, 2, 0, 1, tzinfo=dt.timezone.utc)
        c = log.append(ev(2))
        files = la.log_files(self.log)
        self.assertEqual([f.name for f in files], ["llm-2026-01-01.jsonl", "llm-2026-01-02.jsonl"])
        self.assertEqual(c["seq"], 3)
        self.assertEqual(c["prev_sha256"], json.loads(self.lines(files[0])[-1])["sha256"])
        self.assertEqual(a["seq"], 1)
        self.assertEqual(la.verify(self.log), [])
        files[0].unlink()                                           # remove a whole day
        self.assertTrue(la.verify(self.log))

    def test_unknown_keys_kept_in_extra(self):
        rec = la.AuditLog(self.log).append(ev(0, mode="mock", ticket="CHG-1"))
        self.assertEqual(rec["extra"], {"mode": "mock", "ticket": "CHG-1"})

    def test_report_and_csv(self):
        log = la.AuditLog(self.log)
        for i in range(5):
            log.append(ev(i, approval_ref="APR-1" if i == 4 else None))
        md = la.report(self.log)
        self.assertIn("## By actor", md)
        self.assertIn("| svc-0 | 3 |", md)
        self.assertIn("Chain: OK", md)
        self.assertIn("Records with an approval_ref: 1", md)
        out = self.d / "out.csv"
        self.assertEqual(la.main(["export", "--log", str(self.log), "--csv", str(out)]), 0)
        rows = out.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), 6)
        self.assertTrue(rows[0].startswith("seq,ts,actor"))

    def test_cli_append_and_bad_input(self):
        self.assertEqual(la.main(["append", "--log", str(self.log), "--event", json.dumps(ev(0))]), 0)
        self.assertEqual(la.main(["verify", "--log", str(self.log)]), 0)
        self.assertEqual(la.main(["append", "--log", str(self.log), "--event", "[1]"]), 2)
        self.assertEqual(la.main(["append", "--log", str(self.log), "--event", "{bad"]), 2)
        with self.assertRaises(ValueError):
            la.AuditLog(self.log, content="everything")

    def test_cef(self):
        rec = la.AuditLog(self.log).append(ev(0, purpose="a=b|c", approval_ref="APR-9"))
        line = cef.format_cef(rec)
        self.assertTrue(line.startswith("CEF:0|<vendor>|llm-audit|0.1.0|llm.call|LLM call|8|"))
        self.assertIn("act=a\\=b|c", line)
        self.assertIn("cs6=APR-9", line)
        self.assertTrue(cef.format_syslog(rec, host="h1").startswith("<108>1 "))
        self.assertEqual(cef.esc_header("a|b"), "a\\|b")


class ClientIntegration(unittest.TestCase):
    def test_llm_client_audit_hook_if_sibling_present(self):
        client = resolve("llm-client", start=HERE, optional=True, fallback="skipping the client integration test")
        if client is None:
            self.skipTest("llm-client not found through the registry")
        client_py = client / "llm_client.py"
        s = importlib.util.spec_from_file_location("llm_client_sib", str(client_py))
        lc = importlib.util.module_from_spec(s)
        sys.modules["llm_client_sib"] = lc          # dataclasses need the module registered
        s.loader.exec_module(lc)
        with tempfile.TemporaryDirectory() as d:
            c = lc.Client({"mode": "mock", "audit": {"path": str(Path(d) / "a.jsonl")}},
                          mock_responder=lambda r, sha: "fine")
            c.call(lc.Request(model="claude-haiku-5-5", messages=[{"role": "user", "content": "x"}],
                              metadata={"actor": "svc-x", "purpose": "test"}))
            recs = la.records(Path(d) / "a.jsonl")
            self.assertEqual(recs[0]["actor"], "svc-x")
            self.assertEqual(la.verify(Path(d) / "a.jsonl"), [])


class LockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "x.lock"

    def tearDown(self):
        self.tmp.cleanup()

    def plant(self, pid, host=None, token="other-token", age=0):
        self.path.write_text(json.dumps({"pid": pid, "host": host or socket.gethostname(), "token": token}))
        if age:
            t = self.path.stat().st_mtime - age
            os.utime(self.path, (t, t))

    def test_old_lock_of_live_process_is_not_stolen(self):
        self.plant(os.getpid(), age=61)
        with self.assertRaises(TimeoutError):
            with la._Lock(self.path, timeout=0.2):
                pass
        self.assertTrue(self.path.exists())

    def test_lock_of_other_host_is_not_broken(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        self.plant(proc.pid, host="some-other-host", age=61)
        with self.assertRaises(TimeoutError):
            with la._Lock(self.path, timeout=0.2):
                pass

    def test_lock_of_dead_process_is_broken(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        self.plant(proc.pid)
        with la._Lock(self.path, timeout=1.0):
            self.assertEqual(json.loads(self.path.read_text())["pid"], os.getpid())
        self.assertFalse(self.path.exists())

    def test_release_does_not_remove_another_holders_lock(self):
        with la._Lock(self.path):
            self.plant(os.getpid(), token="someone-else")
        self.assertTrue(self.path.exists())
        self.assertEqual(json.loads(self.path.read_text())["token"], "someone-else")

    def test_single_writer_reacquires_after_release(self):
        for _ in range(3):
            with la._Lock(self.path, timeout=0.5):
                self.assertTrue(self.path.exists())
            self.assertFalse(self.path.exists())

    def test_empty_lock_is_held_until_grace_then_broken(self):
        self.path.write_text("")
        with self.assertRaises(TimeoutError):          # fresh and unreadable: a writer may be mid-create
            with la._Lock(self.path, timeout=0.2):
                pass
        t = self.path.stat().st_mtime - 60
        os.utime(self.path, (t, t))
        with la._Lock(self.path, timeout=1.0):
            pass

    def test_unparseable_lock_is_broken_after_grace(self):
        self.path.write_text("{not json")
        t = self.path.stat().st_mtime - 60
        os.utime(self.path, (t, t))
        with la._Lock(self.path, timeout=1.0):
            pass

    def test_break_aborts_if_lock_was_replaced_since_observed(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        self.plant(proc.pid)
        b = la._Lock(self.path, timeout=0.2)
        observed = b._observe()
        self.assertIsNotNone(observed)
        a = la._Lock(self.path, timeout=0.2)
        a.__enter__()                          # A breaks the dead holder and takes the lock
        self.assertFalse(b._break(observed))   # B must not delete A's live lock
        self.assertEqual(json.loads(self.path.read_text())["token"], a.token)
        with self.assertRaises(TimeoutError):
            with b:
                pass
        a.__exit__(None, None, None)

    def test_young_guard_is_not_broken(self):
        guard = self.path.with_name(self.path.name + ".break")
        guard.write_text("other-breaker")
        t = guard.stat().st_mtime - 30            # older than GRACE, younger than GUARD_GRACE
        os.utime(guard, (t, t))
        self.plant(self._dead_pid())
        b = la._Lock(self.path, timeout=0.1)
        self.assertFalse(b._break(b._observe()))
        self.assertTrue(guard.exists())
        self.assertEqual(guard.read_text(), "other-breaker")

    def test_abandoned_guard_is_broken_after_guard_grace(self):
        guard = self.path.with_name(self.path.name + ".break")
        guard.write_text("dead-breaker")
        t = guard.stat().st_mtime - 120
        os.utime(guard, (t, t))
        self.plant(self._dead_pid())
        with la._Lock(self.path, timeout=1.0):
            pass

    def test_breaker_does_not_remove_another_breakers_guard(self):
        guard = self.path.with_name(self.path.name + ".break")
        self.plant(self._dead_pid())
        b = la._Lock(self.path, timeout=0.1)
        observed = b._observe()
        real = b._observe

        def stalled():
            guard.write_text("successor-token")   # guard was reclaimed while B stalled
            return real()
        b._observe = stalled
        b._break(observed)
        self.assertTrue(guard.exists())
        self.assertEqual(guard.read_text(), "successor-token")

    def _dead_pid(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        return proc.pid

    def test_windows_dispatch_uses_helper_not_os_kill(self):
        # Cannot run Windows here: only the dispatch is checked, with os.name and the helper stubbed.
        import unittest.mock as mock
        calls = []
        with mock.patch.object(os, "name", "nt"), \
                mock.patch.object(la._Lock, "_pid_alive_windows", staticmethod(lambda p: calls.append(p) or False)), \
                mock.patch.object(os, "kill", side_effect=AssertionError("os.kill used on nt")):
            self.assertFalse(la._Lock._pid_alive(4242))
        self.assertEqual(calls, [4242])

    def test_posix_pid_alive(self):
        self.assertTrue(la._Lock._pid_alive(os.getpid()))
        self.assertFalse(la._Lock._pid_alive(self._dead_pid()))
        self.assertTrue(la._Lock._pid_alive(0))

    def test_timeout_message_names_holder(self):
        self.plant(os.getpid())
        with self.assertRaises(TimeoutError) as cm:
            with la._Lock(self.path, timeout=0.1):
                pass
        self.assertIn(f"pid {os.getpid()}", str(cm.exception))

    def test_failed_write_removes_lock_file(self):
        real = os.write
        os.write = lambda fd, data: (_ for _ in ()).throw(OSError("disk full"))
        try:
            with self.assertRaises(OSError):
                la._Lock(self.path).__enter__()
        finally:
            os.write = real
        self.assertFalse(self.path.exists())

    def test_concurrent_processes_do_not_fork_the_chain(self):
        log = Path(self.tmp.name) / "c.jsonl"
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import llm_audit as la\n"
                "l = la.AuditLog(sys.argv[2])\n"
                "for i in range(25):\n"
                "    l.append({'actor': 'w', 'purpose': 'p', 'model': 'm', 'prompt': str(i)})\n")
        procs = [subprocess.Popen([sys.executable, "-B", "-c", code, str(HERE.parent), str(log)])
                 for _ in range(4)]
        for p in procs:
            self.assertEqual(p.wait(), 0)
        self.assertEqual(la.verify(log), [])
        self.assertEqual([r["seq"] for r in la.records(log)], list(range(1, 101)))


if __name__ == "__main__":
    unittest.main()
