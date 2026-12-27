import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import deploy_evidence as de  # noqa: E402

H = "a" * 64


def rec(**over):
    base = {"who": "ci-bot", "trigger": "dev-a", "committer": "dev-a", "commit": "c" * 40,
            "approvers": [{"name": "lead-b", "approved_at": "2026-01-15T09:00:00Z"}],
            "artifacts": [{"name": "app", "sha256": H}], "env": "prod", "tenant": "t1",
            "deployed_at": "2026-01-15T10:00:00Z", "change_ref": "CHG-1"}
    base.update(over)
    return base


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = de.main(list(argv))
    return code, out.getvalue() + err.getvalue()


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ledger = self.tmp / "ledger.jsonl"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write3(self):
        for i in range(3):
            de.append_record(self.ledger, rec(change_ref=f"CHG-{i + 1}"))

    def test_chain_verifies(self):
        self.write3()
        code, out = run("verify", "--ledger", str(self.ledger))
        self.assertEqual(code, 0, out)
        lines = self.ledger.read_text().splitlines()
        self.assertEqual(json.loads(lines[1])["prev_sha256"], json.loads(lines[0])["sha256"])

    def test_edit_detected(self):
        self.write3()
        lines = self.ledger.read_text().splitlines()
        lines[1] = lines[1].replace('"env":"prod"', '"env":"dev"')
        self.ledger.write_text("\n".join(lines) + "\n")
        code, out = run("verify", "--ledger", str(self.ledger))
        self.assertEqual(code, 1)
        self.assertIn("edited", out)

    def test_gap_and_reorder_detected(self):
        self.write3()
        lines = self.ledger.read_text().splitlines()
        self.ledger.write_text("\n".join([lines[0], lines[2]]) + "\n")
        code, out = run("verify", "--ledger", str(self.ledger))
        self.assertEqual(code, 1)
        self.assertIn("gap", out)
        self.ledger.write_text("\n".join([lines[0], lines[2], lines[1]]) + "\n")
        code, out = run("verify", "--ledger", str(self.ledger))
        self.assertEqual(code, 1)
        self.assertIn("reorder", out)

    def test_refuses_on_broken_chain(self):
        self.write3()
        self.ledger.write_text(self.ledger.read_text().replace('"tenant":"t1"', '"tenant":"t2"', 1))
        with self.assertRaises(de.Finding):
            de.append_record(self.ledger, rec())

    def test_secret_refused_and_not_printed(self):
        secret = "AKIA" + "ABCDEFGHIJKLMNOP"
        src = self.tmp / "d.json"
        src.write_text(json.dumps(rec(change_ref=f"CHG-1 key {secret}")))
        code, out = run("record", "--from-json", str(src), "--ledger", str(self.ledger))
        self.assertEqual(code, 1)
        self.assertIn("aws-access-key", out)
        self.assertNotIn(secret, out)
        self.assertFalse(self.ledger.exists())
        self.assertEqual(de.scan_secrets('{"note":"password=hunter2hunter2"}'), ["assigned-secret"])
        self.assertEqual(de.scan_secrets(de.canonical(rec())), [])

    def test_record_from_flags(self):
        art = self.tmp / "app.tar.gz"
        art.write_bytes(b"artifact")
        code, out = run("record", "--ledger", str(self.ledger), "--who", "ci", "--commit", "c" * 40,
                        "--env", "dev", "--approver", "lead@2026-01-01T00:00:00Z",
                        "--artifact-file", str(art), "--plan-file", str(art),
                        "--deployed-at", "2026-01-02T00:00:00Z")
        self.assertEqual(code, 0, out)
        e = json.loads(self.ledger.read_text())
        self.assertEqual(e["artifacts"][0]["sha256"], de.sha256_file(art))
        self.assertEqual(e["plan_sha256"], de.sha256_file(art))

    def test_bad_input(self):
        src = self.tmp / "d.json"
        src.write_text(json.dumps(rec(deployed_at="2026-01-15 10:00")))
        self.assertEqual(run("record", "--from-json", str(src), "--ledger", str(self.ledger))[0], 2)
        src.write_text(json.dumps(rec(bogus=1)))
        self.assertEqual(run("record", "--from-json", str(src), "--ledger", str(self.ledger))[0], 2)

    def test_approver_without_approved_at_is_accepted(self):
        src = self.tmp / "d.json"
        src.write_text(json.dumps(rec(approvers=[{"name": "lead-b", "checked_at": "2026-01-15T09:00:00Z"}])))
        self.assertEqual(run("record", "--from-json", str(src), "--ledger", str(self.ledger))[0], 0)
        self.assertEqual(run("sod", "--ledger", str(self.ledger))[0], 0)
        de.append_record(self.ledger, rec(change_ref="CHG-9", approvers=[
            {"name": "lead-b", "checked_at": "2026-01-15T11:00:00Z"}]))
        code, out = run("sod", "--ledger", str(self.ledger), "--change-ref", "CHG-9")
        self.assertEqual(code, 1)
        self.assertIn("after the deploy", out)

    def test_sod(self):
        de.append_record(self.ledger, rec())
        self.assertEqual(run("sod", "--ledger", str(self.ledger))[0], 0)
        de.append_record(self.ledger, rec(change_ref="CHG-2", approvers=[
            {"name": "DEV-A", "approved_at": "2026-01-15T09:00:00Z"}]))
        code, out = run("sod", "--ledger", str(self.ledger))
        self.assertEqual(code, 1)
        self.assertIn("committer", out)
        de.append_record(self.ledger, rec(change_ref="CHG-3", approvers=[
            {"name": "lead-b", "approved_at": "2026-01-15T11:00:00Z"}]))
        code, out = run("sod", "--ledger", str(self.ledger), "--change-ref", "CHG-3")
        self.assertEqual(code, 1)
        self.assertIn("after the deploy", out)
        self.assertEqual(run("sod", "--ledger", str(self.ledger), "--change-ref", "CHG-1",
                             "--min-approvers", "2")[0], 1)

    def test_export(self):
        self.write3()
        de.append_record(self.ledger, rec(deployed_at="2026-03-01T00:00:00Z"))
        out = self.tmp / "exp"
        code, msg = run("export", "--ledger", str(self.ledger), "--from", "2026-01-01", "--to",
                        "2026-01-31", "--out", str(out))
        self.assertEqual(code, 0, msg)
        md = (out / "evidence.md").read_text()
        self.assertIn("Entries in range: 3 of 4", md)
        self.assertIn("VERIFIED", md)
        self.assertEqual(len((out / "evidence.csv").read_text().strip().splitlines()), 4)

    def test_render_change_matches_record(self):
        self.write3()
        ch = self.tmp / "change.json"
        ch.write_text((HERE.parent / "change.example.json").read_text())
        code, text = run("render-change", "--ledger", str(self.ledger), "--change-ref", "CHG-2",
                         "--change", str(ch))
        self.assertEqual(code, 0, text)
        entry = json.loads(self.ledger.read_text().splitlines()[1])
        self.assertIn(entry["sha256"], text)
        self.assertIn("lead-b @ 2026-01-15T09:00:00Z", text)
        self.assertIn("Rollback:", text)

    def test_collect_platforms(self):
        env = {"GITHUB_ACTOR": "bot", "GITHUB_TRIGGERING_ACTOR": "dev-a", "GITHUB_SHA": "c" * 40,
               "GITHUB_EVENT_NAME": "workflow_dispatch", "DEPLOY_ENV": "prod", "GITHUB_RUN_ID": "9"}
        r = de.collect_platform("github-actions", env)
        self.assertEqual((r["who"], r["trigger"], r["commit"], r["env"]), ("bot", "dev-a", "c" * 40, "prod"))
        r = de.collect_platform("gitlab", {"GITLAB_USER_LOGIN": "u", "CI_COMMIT_SHA": "d" * 40,
                                           "CI_ENVIRONMENT_NAME": "stage"})
        self.assertEqual(r["env"], "stage")
        r = de.collect_platform("azure-devops", {"BUILD_REQUESTEDFOR": "u", "BUILD_SOURCEVERSION": "e" * 40})
        self.assertEqual(r["commit"], "e" * 40)
        with self.assertRaises(de.BadInput):
            de.collect_platform("nope", {})


class PacketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.change = json.loads((HERE.parent / "change.example.json").read_text())
        self.change.update(id="chg-1001", ticket_id="CHG-1001")
        self.cf = self.tmp / "change.json"
        self.cf.write_text(json.dumps(self.change))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_check_requires_rollback(self):
        self.assertEqual(run("check", "--change", str(self.cf))[0], 0)
        bad = dict(self.change, rollback="  ")
        self.cf.write_text(json.dumps(bad))
        code, out = run("check", "--change", str(self.cf))
        self.assertEqual(code, 1)
        self.assertIn("rollback", out)
        self.assertEqual(run("packet", "--change", str(self.cf), "--out", str(self.tmp / "ev"))[0], 1)

    def test_packet_seal_and_tamper(self):
        junit = self.tmp / "junit.xml"
        junit.write_text('<testsuite tests="5" failures="1" errors="0">'
                         + '<testcase name="a"/>' * 4 + '<testcase name="b"><failure/></testcase></testsuite>')
        att = self.tmp / "att"
        att.mkdir()
        (att / "app.intoto.jsonl").write_text("{}\n")
        (att / "ignore.txt").write_text("x")
        out = self.tmp / "ev"
        code, msg = run("packet", "--change", str(self.cf), "--ci", str(junit), "--attest-dir", str(att),
                        "--out", str(out))
        self.assertEqual(code, 0, msg)
        folder = out / self.change["id"]
        md = (folder / "CHANGE.md").read_text()
        self.assertIn("5 tests, 1 failed", md)
        self.assertIn("app.intoto.jsonl", md)
        self.assertNotIn("ignore.txt", md)
        html_text = (folder / "CHANGE.html").read_text()
        self.assertIn("<h2>Rollback plan</h2>", html_text)
        self.assertNotIn("<script", html_text)
        self.assertEqual(run("packet", "--verify", str(folder))[0], 0)
        # re-sealing is refused
        self.assertEqual(run("packet", "--change", str(self.cf), "--out", str(out))[0], 2)
        (folder / "CHANGE.md").write_text(md + "tampered\n")
        code, msg = run("packet", "--verify", str(folder))
        self.assertEqual(code, 1)
        self.assertIn("changed file: CHANGE.md", msg)
        (folder / "CHANGE.md").write_text(md)
        (folder / "extra.txt").write_text("x")
        self.assertIn("unlisted", run("packet", "--verify", str(folder))[1])

    def test_packet_git_log(self):
        log = "".join(f"{str(i) * 40}\ttester\t2026-01-0{i + 1}T00:00:00+00:00\tchange {i}\n" for i in (2, 1))
        calls = []
        orig = de.git_log
        de.git_log = lambda repo, base, head: (calls.append((base, head)) or (log, None))
        try:
            code, msg = run("packet", "--change", str(self.cf), "--base", "v1", "--head", "HEAD",
                            "--out", str(self.tmp / "ev"))
        finally:
            de.git_log = orig
        self.assertEqual(code, 0, msg)
        self.assertEqual(calls, [("v1", "HEAD")])
        folder = self.tmp / "ev" / self.change["id"]
        self.assertIn("change 2", (folder / "CHANGE.md").read_text())
        self.assertEqual((folder / "git-log.txt").read_text(), log)

    @unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen not available")
    def test_packet_sign_and_verify(self):
        key = self.tmp / "k"
        r = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                           capture_output=True)
        if r.returncode != 0:
            self.skipTest("ssh-keygen cannot generate keys here")
        out = self.tmp / "ev"
        code, msg = run("packet", "--change", str(self.cf), "--out", str(out), "--sign-key", str(key))
        self.assertEqual(code, 0, msg)
        folder = out / self.change["id"]
        if not (folder / "manifest.json.sig").exists():
            self.skipTest("signing not supported by this ssh-keygen: " + msg)
        signers = self.tmp / "allowed_signers"
        signers.write_text("signer@example.com " + (self.tmp / "k.pub").read_text())
        self.assertEqual(run("packet", "--verify", str(folder), "--allowed-signers", str(signers),
                             "--signer-identity", "signer@example.com")[0], 0)

    def test_missing_sign_key_degrades(self):
        code, msg = run("packet", "--change", str(self.cf), "--out", str(self.tmp / "ev"),
                        "--sign-key", str(self.tmp / "nokey"))
        self.assertEqual(code, 0)
        self.assertIn("not signed", msg)


class JunitSummaryTests(unittest.TestCase):
    """ci_summary reads JUnit through testgate `junit`, the one parser."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def summary(self, xml):
        p = self.tmp / "r.xml"
        p.write_text(xml, encoding="utf-8")
        return de.ci_summary(p)

    def test_plain_report_unchanged(self):
        # golden, recorded from 15d100a before the switch
        self.assertEqual(self.summary('<testsuite tests="2" failures="1" errors="0"><testcase name="a"/>'
                                      '<testcase name="b"><failure/></testcase></testsuite>'), "2 tests, 1 failed")
        self.assertEqual(self.summary('<testsuite tests="2" failures="0" errors="1"><testcase name="a"/>'
                                      '<testcase name="b"><error/></testcase></testsuite>'), "2 tests, 1 failed")
        self.assertEqual(self.summary('<testsuites><testsuite tests="1"><testcase/></testsuite><testsuite tests="2" '
                                      'failures="1"><testcase/><testcase><failure/></testcase></testsuite></testsuites>'),
                         "3 tests, 1 failed")
        self.assertEqual(self.summary("<testsuites/>"), "0 tests, 0 failed")
        self.assertEqual(self.summary("<testsuite"), "not parseable as XML")

    def test_nested_suites_counted_once(self):
        # Regression test: the old code did not double-count either; this fixture has no suite
        # attributes, with which the old code reported "0 tests".
        self.assertEqual(self.summary("<testsuites><testsuite><testsuite><testcase/><testcase/><testcase/>"
                                      "</testsuite></testsuite></testsuites>"), "3 tests, 0 failed")

    def test_doctype_refused(self):
        xml = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><testsuite><testcase/></testsuite>'
        self.assertEqual(self.summary(xml), "JUnit report not read: DOCTYPE/ENTITY declarations are refused")

    def test_nested_testcase_refused(self):
        self.assertEqual(self.summary("<testsuite><testcase><testcase/></testcase></testsuite>"),
                         "JUnit report not read: a testcase nested in a testcase is refused")

    def test_declared_failures_without_failure_elements_is_not_zero_failed(self):
        # The old reader printed "3 tests, 3 failed" here; counting the cases alone would print "0 failed".
        out = self.summary('<testsuite tests="3" failures="3"><testcase/><testcase/><testcase/></testsuite>')
        self.assertNotIn("0 failed", out)
        self.assertIn("contradict", out)
        self.assertIn("failures=3", out)   # testgate's declared-vs-counted detail is carried

    def test_summary_comes_from_testgate_junit(self):
        junit = de._junit()
        with mock.patch.object(junit, "counts_of",
                               return_value=junit.Counts(passed=6, failed=1, errors=1, skipped=0, collected=8)) as m:
            self.assertEqual(self.summary("<testsuite/>"), "8 tests, 2 failed")
        m.assert_called_once()


class ConcurrentAppendTests(unittest.TestCase):
    def test_concurrent_appends_keep_one_chain(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        ledger = tmp / "ledger.jsonl"
        code = ("import sys, json\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "import deploy_evidence as de\n"
                "from pathlib import Path\n"
                "base = json.loads(sys.argv[4])\n"
                "for i in range(25):\n"
                "    r = dict(base, change_ref='CHG-%s-%d' % (sys.argv[3], i))\n"
                "    for _ in range(200):\n"
                "        try:\n"
                "            de.append_record(Path(sys.argv[2]), r); break\n"
                "        except de.Finding:\n"
                "            pass\n")
        procs = [subprocess.Popen([sys.executable, "-B", "-c", code, str(HERE.parent), str(ledger),
                                   str(n), json.dumps(rec())]) for n in range(8)]
        for p in procs:
            self.assertEqual(p.wait(), 0)
        entries = de.read_ledger(ledger)
        self.assertEqual(de.chain_problems(entries), [])
        self.assertEqual(len(entries), 200)


class HeldLockTests(unittest.TestCase):
    def test_held_ledger_lock_is_exit_2_naming_the_lock(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        ledger, src = tmp / "ledger.jsonl", tmp / "rec.json"
        src.write_text(json.dumps(rec()))
        sys.path.insert(0, str(de.resolve("holder-lock", start=HERE)))
        from holder_lock.lock import HolderLock
        real = de._ledger_lock
        de._ledger_lock = lambda path: HolderLock(path.with_name(path.name + ".lock"), timeout=0.2)
        self.addCleanup(setattr, de, "_ledger_lock", real)
        with HolderLock(tmp / "ledger.jsonl.lock"):          # another recorder holds it (this live pid)
            code, out = run("record", "--from-json", str(src), "--ledger", str(ledger))
        self.assertEqual(code, 2, out)
        self.assertIn("ledger.jsonl.lock", out)
        self.assertNotIn("Traceback", out)
        self.assertFalse(ledger.exists())

def _chain_verify_lib():
    from _kitpath import resolve
    lib = str(resolve("content-pins", start=HERE))
    if lib not in sys.path:
        sys.path.insert(0, lib)
    from content_pins import chain_verify
    return chain_verify


GOLDEN = json.loads("[" + ",".join((HERE / "golden_ledger.jsonl").read_text(encoding="utf-8").splitlines()) + "]")


def _mut(entries, index, **changes):
    out = json.loads(json.dumps(entries))
    for key, value in changes.items():
        if value is DROP:
            del out[index][key]
        else:
            out[index][key] = value
    return out


DROP = object()


class ChainVerifyTests(unittest.TestCase):
    """The golden ledger was written by the pre-chain_verify code (ce8613f); the expected problem lists
    are what that code printed for the same tampered copies."""

    def cases(self):
        g = GOLDEN
        return {
            "clean": (g, []),
            "empty": ([], []),
            "edited": (_mut(g, 1, env="dev"),
                       ["line 2: break - entry content does not match its sha256 (edited)"]),
            "gap": ([g[0], g[2], g[3]],
                    ["line 2: gap - seq 3, expected 2",
                     "line 2: break - prev_sha256 does not match the previous entry"]),
            "swap": ([g[0], g[2], g[1], g[3]],
                     ["line 2: gap - seq 3, expected 2",
                      "line 2: break - prev_sha256 does not match the previous entry",
                      "line 3: reorder - seq 2, expected 4",
                      "line 3: break - prev_sha256 does not match the previous entry",
                      "line 4: gap - seq 4, expected 3",
                      "line 4: break - prev_sha256 does not match the previous entry"]),
            "bad link": (_mut(g, 2, prev_sha256="f" * 64),
                         ["line 3: break - prev_sha256 does not match the previous entry",
                          "line 3: break - entry content does not match its sha256 (edited)"]),
            "bad genesis": (_mut(g, 0, prev_sha256="f" * 64),
                            ["line 1: break - prev_sha256 does not match the previous entry",
                             "line 1: break - entry content does not match its sha256 (edited)"]),
            "head cut": (g[1:],
                         ["line 1: gap - seq 2, expected 1",
                          "line 1: break - prev_sha256 does not match the previous entry"]),
            "duplicate": ([g[0], g[1], g[1], g[2]],
                          ["line 3: reorder - seq 2, expected 3",
                           "line 3: break - prev_sha256 does not match the previous entry"]),
            "string seq": (_mut(g, 3, seq="x"),
                           ["line 4: gap - seq x, expected 4",
                            "line 4: break - entry content does not match its sha256 (edited)"]),
            "sha dropped, next link dropped": (
                _mut(_mut(g, 1, sha256=DROP), 2, prev_sha256=DROP),
                ["line 2: break - entry content does not match its sha256 (edited)",
                 "line 3: break - entry content does not match its sha256 (edited)"]),
        }

    def test_existing_chain_still_verifies(self):
        self.assertEqual(de.chain_problems(GOLDEN), [])
        self.assertEqual([e["sha256"] for e in GOLDEN], [de.entry_hash(e) for e in GOLDEN])
        self.assertEqual(GOLDEN[0]["sha256"],
                         "52a96b077fbb31800d255da27ca0bab5e33d9e6d1e2ae24d5b8382aa03723e0b")

    def test_golden_ledger_verifies_through_the_cli(self):
        ledger = Path(tempfile.mkdtemp()) / "ledger.jsonl"
        self.addCleanup(shutil.rmtree, ledger.parent, ignore_errors=True)
        shutil.copy(HERE / "golden_ledger.jsonl", ledger)
        code, out = run("verify", "--ledger", str(ledger))
        self.assertEqual(code, 0, out)
        self.assertIn("ok - 4 entries, head 7cd54927", out)

    def test_edited_entry_is_reported_as_before(self):
        for name, (entries, expected) in self.cases().items():
            with self.subTest(name):
                self.assertEqual(de.chain_problems(entries), expected)

    def test_empty_ledger_verifies_clean_as_before(self):
        self.assertEqual(de.chain_problems([]), [])
        ledger = Path(tempfile.mkdtemp()) / "none.jsonl"
        self.addCleanup(shutil.rmtree, ledger.parent, ignore_errors=True)
        code, out = run("verify", "--ledger", str(ledger))
        self.assertEqual(code, 0, out)
        self.assertIn("ok - 0 entries", out)

    def test_uses_content_pins(self):
        cv = _chain_verify_lib()
        seen = []
        real = cv.verify

        def spy(records, **kw):
            seen.append([r.index for r in records])
            return real(records, **kw)

        with mock.patch.object(cv, "verify", spy):
            self.assertEqual(de.chain_problems(GOLDEN), [])
        self.assertEqual(seen, [[0, 1, 2, 3]])

    def test_a_break_the_library_reports_is_reported(self):
        cv = _chain_verify_lib()
        stub = cv.Report(cv.BROKEN, (cv.Break(2, "stubbed"),), 0, 3)
        with mock.patch.object(cv, "verify", return_value=stub):
            self.assertEqual(de.chain_problems(GOLDEN),
                             ["line 3: break - prev_sha256 does not match the previous entry"])

    def test_the_module_keeps_no_walk_of_its_own(self):
        source = (HERE.parent / "deploy_evidence.py").read_text(encoding="utf-8")
        self.assertNotIn("entry_hash(e) != ", source)
        self.assertNotIn('e.get("prev_sha256") != prev', source)


if __name__ == "__main__":
    unittest.main()
