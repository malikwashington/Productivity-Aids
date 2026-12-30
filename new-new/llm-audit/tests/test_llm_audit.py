import contextlib
import datetime as dt
import io
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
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


class ConcurrentWriters(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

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


def _chain_verify_lib():
    from _kitpath import resolve
    lib = str(resolve("content-pins", start=HERE))
    if lib not in sys.path:
        sys.path.insert(0, lib)
    from content_pins import chain_verify
    return chain_verify


GOLDEN = (HERE / "golden_log.jsonl").read_text(encoding="utf-8").splitlines()


def _edit(line, **changes):
    rec = json.loads(line)
    for key, value in changes.items():
        if value is None:
            del rec[key]
        else:
            rec[key] = value
    return la.canonical(rec)


class ChainVerifyTests(unittest.TestCase):
    """GOLDEN was written by the pre-chain_verify code (ce8613f); the expected problems are what that
    code printed for the same tampered copies."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, name, lines, **kw):
        path = self.d / (name + ".jsonl")
        path.write_text("".join(x + "\n" for x in lines), encoding="utf-8")
        return la.verify(path, **kw)

    def test_existing_chain_still_verifies(self):
        self.assertEqual(self.check("clean", GOLDEN), [])
        self.assertEqual([json.loads(x)["sha256"] for x in GOLDEN],
                         [la.record_hash(json.loads(x)) for x in GOLDEN])
        self.assertEqual(json.loads(GOLDEN[0])["sha256"],
                         "1db7c0ae844ccb152be00a50a666de2765468b8085dd37d38e4e3b8c038a52dc")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(la.main(["verify", "--log", str(self.d / "clean.jsonl")]), 0)

    def test_edited_entry_is_reported_as_before(self):
        g = GOLDEN
        cases = {
            "edited": ([g[0], _edit(g[1], cost=0.0), g[2], g[3]], {},
                       ["edited.jsonl:2: seq 2 edited (sha256 does not match its content)"]),
            "rehashed": ([g[0], self.rehashed(g[1], actor="x"), g[2], g[3]], {},
                         ["rehashed.jsonl:3: seq 3 prev_sha256 does not link to the record before it"]),
            "gap": ([g[0], g[1], g[3]], {},
                    ["gap.jsonl:3: gap, seq 3..3 missing",
                     "gap.jsonl:3: seq 4 prev_sha256 does not link to the record before it"]),
            "swap": ([g[0], g[2], g[1], g[3]], {},
                     ["swap.jsonl:2: gap, seq 2..2 missing",
                      "swap.jsonl:2: seq 3 prev_sha256 does not link to the record before it",
                      "swap.jsonl:3: seq 2 after 3 (reordered or duplicated)",
                      "swap.jsonl:3: seq 2 prev_sha256 does not link to the record before it",
                      "swap.jsonl:4: gap, seq 3..3 missing",
                      "swap.jsonl:4: seq 4 prev_sha256 does not link to the record before it"]),
            "headcut": (g[1:], {},
                        ["headcut.jsonl:1: log does not start at seq 1 / genesis (head truncated?)"]),
            "headcut_allowed": (g[1:], {"allow_truncated_head": True}, []),
            "badjson": ([g[0], "{nope", g[2], g[3]], {}, ["badjson.jsonl:2: not valid JSON"]),
            "nosha": ([g[0], _edit(g[1], sha256=None), g[2], g[3]], {},
                      ["nosha.jsonl:2: seq 2 edited (sha256 does not match its content)"]),
            "noprev": ([g[0], _edit(g[1], prev_sha256=None), g[2], g[3]], {},
                       ["noprev.jsonl:2: seq 2 edited (sha256 does not match its content)",
                        "noprev.jsonl:2: seq 2 prev_sha256 does not link to the record before it"]),
            "badgenesis": ([_edit(g[0], prev_sha256="f" * 64), g[1], g[2], g[3]], {},
                           ["badgenesis.jsonl:1: seq 1 edited (sha256 does not match its content)",
                            "badgenesis.jsonl:1: log does not start at seq 1 / genesis (head truncated?)"]),
            "badgenesis_allowed": ([_edit(g[0], prev_sha256="f" * 64), g[1], g[2], g[3]],
                                   {"allow_truncated_head": True},
                                   ["badgenesis_allowed.jsonl:1: seq 1 edited (sha256 does not match its content)"]),
            "dup": ([g[0], g[1], g[1], g[2]], {},
                    ["dup.jsonl:3: seq 2 after 2 (reordered or duplicated)",
                     "dup.jsonl:3: seq 2 prev_sha256 does not link to the record before it"]),
            "badjson_first": (["{nope"] + g[1:], {}, ["badjson_first.jsonl:1: not valid JSON"]),
        }
        for name, (lines, kw, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.check(name, lines, **kw), expected)

    @staticmethod
    def rehashed(line, **changes):
        rec = json.loads(line)
        rec.update(changes)
        rec["sha256"] = la.record_hash(rec)
        return la.canonical(rec)

    def test_empty_log_reports_no_records_as_before(self):
        path = self.d / "empty.jsonl"
        path.write_text("", encoding="utf-8")
        self.assertEqual(la.verify(path), ["no records found at %s" % path])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(la.main(["verify", "--log", str(path)]), 1)

    def test_uses_content_pins(self):
        cv = _chain_verify_lib()
        seen = []
        real = cv.verify

        def spy(records, **kw):
            seen.append(([r.index for r in records], kw.get("from_checkpoint")))
            return real(records, **kw)

        with mock.patch.object(cv, "verify", spy):
            self.assertEqual(self.check("clean", GOLDEN), [])
            self.assertEqual(self.check("cut", GOLDEN[1:], allow_truncated_head=True), [])
        self.assertEqual(seen, [([0, 1, 2, 3], 0), ([0, 1, 2], 0)])

    def test_a_break_the_library_reports_is_reported(self):
        cv = _chain_verify_lib()
        stub = cv.Report(cv.BROKEN, (cv.Break(2, "stubbed"),), 0, 3)
        with mock.patch.object(cv, "verify", return_value=stub):
            self.assertEqual(self.check("stub", GOLDEN),
                             ["stub.jsonl:3: seq 3 prev_sha256 does not link to the record before it"])

    def test_the_module_keeps_no_walk_of_its_own(self):
        source = (HERE.parent / "llm_audit.py").read_text(encoding="utf-8")
        self.assertNotIn('rec.get("sha256") != record_hash(rec)', source)
        self.assertNotIn('rec.get("prev_sha256") != prev_sha', source)



class RecordKinds(unittest.TestCase):
    """The report counts every record, whatever its kind, as at 15a6e0f (audit d844713 removed the
    exclusion of kind approval and dispatch, which agent-loop no longer writes)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / "a.jsonl"

    def agent_run(self, extra_kinds=()):
        """One approved call as agent-loop writes it: model, approval, tool, model."""
        log = la.AuditLog(self.log)
        base = {"actor": "agent-loop", "purpose": "agent-task", "model": "m"}
        log.append(dict(base, kind="model", tool_calls=["t"], step=1))
        log.append(dict(base, kind="approval", tool_calls=["t"], approval_ref="CHG-7", decision="approved"))
        for k in extra_kinds:
            log.append(dict(base, kind=k, tool_calls=["t"], approval_ref="CHG-8"))
        log.append(dict(base, kind="tool", tool_calls=["t"], approval_ref="CHG-7", decision="approved"))
        log.append(dict(base, kind="model", tool_calls=[], step=2))

    def test_report_counts_a_record_of_kind_approval(self):
        self.agent_run()
        md = la.report(self.log)
        self.assertIn("records: 4", md)
        self.assertIn("| agent-loop | 4 |", md)             # model, approval, tool, model
        self.assertIn("| t | 3 |", md)
        self.assertIn("Records with an approval_ref: 2", md)
        self.assertNotIn("Not counted as calls", md)

    def test_report_counts_every_kind(self):
        self.agent_run(extra_kinds=("dispatch", "something-new"))
        md = la.report(self.log)
        self.assertIn("| agent-loop | 6 |", md)             # model, approval, dispatch, something-new, tool, model
        self.assertIn("| t | 5 |", md)
        self.assertIn("Records with an approval_ref: 4", md)

    def test_priced_call_with_a_custom_kind_is_in_the_totals(self):
        # Recheck task 14 F2: a caller's own kind ("embedding") was dropped from every total at 1152f21.
        la.AuditLog(self.log).append({"actor": "search", "kind": "embedding", "model": "embed-v1",
                                      "tokens": {"input_tokens": 500, "output_tokens": 0}, "cost": 0.0125})
        self.assertFalse(la.verify(self.log))
        md = la.report(self.log)
        self.assertIn("Total cost: $0.0125", md)
        self.assertIn("| search | 1 | 500 | 0 |", md)
        self.assertNotIn("Not counted as calls", md)

    def test_kind_is_read_at_the_top_level_or_under_extra(self):
        self.assertEqual(la.record_kind({"kind": "approval"}), "approval")     # agent-loop's fallback writer
        self.assertEqual(la.record_kind({"extra": {"kind": "tool"}}), "tool")  # AuditLog puts it in extra
        self.assertIsNone(la.record_kind({"extra": "x"}))
        self.assertIsNone(la.record_kind({}))

    def test_export_and_cef_tell_the_approval_record_from_the_tool_record(self):
        self.agent_run()
        out = Path(self.tmp.name) / "out.csv"
        la.export_csv(self.log, out)
        import csv as _csv
        with out.open(encoding="utf-8", newline="") as fh:
            rows = list(_csv.DictReader(fh))
        self.assertEqual([r["kind"] for r in rows], ["model", "approval", "tool", "model"])
        lines = [cef.format_cef(r) for r in la.records(self.log)]
        self.assertIn("cat=approval", lines[1])
        self.assertIn("cat=tool", lines[2])
        self.assertIn("cat=approval", cef.format_cef({"kind": "approval", "seq": 1}))
        self.assertNotIn("cat=", cef.format_cef({"seq": 1}))             # an llm-client record has no kind


class ExportCsvFormulas(unittest.TestCase):
    @unittest.expectedFailure
    def test_a_cell_beginning_with_a_formula_character_is_not_evaluated_by_a_spreadsheet(self):
        """Open gap (re-review, minor, parked): export_csv writes approval_ref and the other free-text
        columns as they are, and an approval reference may now begin with `=`, `+`, `-` or `@`, so a
        spreadsheet that opens the export evaluates it as a formula. Wanted: such a cell is written so it
        is not evaluated (for example prefixed with a single quote), and still holds the reference."""
        import csv as _csv
        refs = ["=HYPERLINK(1)", "+1", "-2", "@SUM(1)"]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.jsonl"
            log = la.AuditLog(path)
            for ref in refs:
                log.append(ev(approval_ref=ref))
            out = Path(d) / "out.csv"
            la.export_csv(path, out)
            with out.open(encoding="utf-8", newline="") as fh:
                cells = [r["approval_ref"] for r in _csv.DictReader(fh)]
        self.assertEqual(len(cells), len(refs))
        for ref, cell in zip(refs, cells):
            self.assertNotIn(cell[:1], ("=", "+", "-", "@"), f"{ref!r} written as {cell!r}")
            self.assertIn(ref, cell)


class CefKinds(unittest.TestCase):
    """As at 15a6e0f, every record is an llm.call event whose severity comes from its approval_ref and
    tool calls, whatever its kind (audit d844713; recheck db1d321 task 14 F3)."""

    def test_severity_and_event_do_not_depend_on_the_kind(self):
        with tempfile.TemporaryDirectory() as d:
            log = la.AuditLog(Path(d) / "a.jsonl")
            base = {"actor": "agent-loop", "purpose": "p", "model": "m", "tool_calls": ["t"]}
            log.append(dict(base, kind="approval", approval_ref="CHG-7"))
            log.append(dict(base, kind="dispatch"))
            log.append(dict(base, kind="tool", approval_ref="CHG-7"))
            lines = [cef.format_cef(r) for r in la.records(Path(d) / "a.jsonl")]
        self.assertEqual([l.split("|")[6] for l in lines], ["8", "6", "8"])
        self.assertEqual([l.split("|")[4] for l in lines], ["llm.call"] * 3)
        self.assertTrue(cef.format_syslog({"kind": "approval", "ts": "t"}).startswith("<110>1 t - llm-audit - llm.call "))

    def test_a_model_call_tagged_dispatch_is_an_llm_call(self):
        rec = {"seq": 1, "actor": "ops", "purpose": "route tickets", "model": "router",
               "tokens": {"input_tokens": 120, "output_tokens": 30}, "cost": 0.01, "approval_ref": "CHG-17",
               "extra": {"kind": "dispatch"}}
        self.assertEqual(cef.format_cef(rec).split("|")[4:7], ["llm.call", "LLM call", "8"])


if __name__ == "__main__":
    unittest.main()
