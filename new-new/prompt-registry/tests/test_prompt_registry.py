import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import prompt_registry as pr  # noqa: E402

VARS = {"ticket_text": "disk full on node-3", "audience": "on-call"}


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        shutil.copytree(HERE.parent / "prompts", self.d / "prompts")
        self.lock = self.d / "prompts.lock.json"

    def tearDown(self):
        self.tmp.cleanup()

    def reg(self):
        return pr.Registry(self.d / "prompts", self.lock)

    def cli(self, *args):
        return pr.main(["--dir", str(self.d / "prompts"), "--lock", str(self.lock), *args])

    def run_dir(self, cases, name="run"):
        """An llm-eval output folder: results.jsonl plus run.json pinning its sha256.

        Cases without prompt_sha256 get the prompt's current sha, as llm-eval writes them."""
        d = self.d / name
        d.mkdir(exist_ok=True)
        reg = self.reg()
        cases = [dict(c, prompt_sha256=reg.get(c["prompt_id"]).sha256)
                 if "prompt_sha256" not in c and c.get("prompt_id") in reg.prompts else c for c in cases]
        body = "".join(json.dumps(c, sort_keys=True) + "\n" for c in cases)
        (d / "results.jsonl").write_text(body, encoding="utf-8")
        sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
        (d / "run.json").write_text(json.dumps({"results_sha256": sha, "n": len(cases)}), encoding="utf-8")
        return d, sha

    def mark(self, d, pid="triage-summary", by="eval-bot"):
        return self.cli("mark-evaluated", "--id", pid, "--by", by, "--eval-run", str(d))

    def edit(self, old, new, name="triage-summary.md"):
        p = self.d / "prompts" / name
        p.write_text(p.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")

    def test_render_strict(self):
        r = self.reg()
        out = r.render("triage-summary", VARS)
        self.assertIn("disk full on node-3", out)
        self.assertIn("for on-call.", out)
        self.assertNotIn("---", out.splitlines()[0])
        with self.assertRaisesRegex(pr.PromptError, "missing vars: audience"):
            r.render("triage-summary", {"ticket_text": "x"})
        with self.assertRaisesRegex(pr.PromptError, "unexpected vars: zzz"):
            r.render("triage-summary", dict(VARS, zzz=1))
        with self.assertRaises(pr.PromptError):
            r.render("nope", {})

    def test_values_not_re_rendered(self):
        out = self.reg().render("triage-summary", dict(VARS, ticket_text="{{audience}}"))
        self.assertIn("<ticket>\n{{audience}}\n</ticket>", out)

    def test_lint_undeclared_and_unused(self):
        self.edit("{{audience}}", "{{reader}}")
        errs = self.reg().get("triage-summary").lint()
        self.assertTrue(any("reader" in e and "not declared" in e for e in errs))
        self.assertTrue(any("audience" in e and "never used" in e for e in errs))

    def test_front_matter_errors(self):
        (self.d / "prompts" / "bad.md").write_text("---\nid: bad\ncolour: red\n---\nhi", encoding="utf-8")
        with self.assertRaisesRegex(pr.PromptError, "unknown front matter key"):
            self.reg()
        (self.d / "prompts" / "bad.md").write_text("no front matter", encoding="utf-8")
        with self.assertRaises(pr.PromptError):
            self.reg()
        (self.d / "prompts" / "bad.md").write_text("---\nid: cited-answer\nversion: 1\n---\nx", encoding="utf-8")
        with self.assertRaisesRegex(pr.PromptError, "duplicate prompt id"):
            self.reg()

    def test_crlf_does_not_change_sha(self):
        p = self.d / "prompts" / "cited-answer.md"
        before = self.reg().get("cited-answer").sha256
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.assertEqual(self.reg().get("cited-answer").sha256, before)

    def test_lifecycle_lock_evaluate_verify_drift_diff(self):
        self.assertEqual(self.cli("lock"), 0)
        self.assertEqual(self.reg().status("triage-summary"), "never-evaluated")
        self.assertEqual(self.cli("verify"), 1)
        d, _ = self.run_dir([{"id": "a", "pass": True, "prompt_id": "triage-summary"},
                             {"id": "b", "pass": True, "prompt_id": "cited-answer"}])
        self.assertEqual(self.cli("mark-evaluated", "--id", "triage-summary", "--id", "cited-answer",
                                  "--by", "eval-bot", "--eval-run", str(d)), 0)
        self.assertEqual(self.cli("verify"), 0)
        entry = json.loads(self.lock.read_text())["prompts"]["triage-summary"]
        self.assertEqual(entry["evaluated_by"], "eval-bot")
        self.assertEqual(entry["evaluated_sha256"], entry["sha256"])
        self.assertTrue(entry["evaluated_at"])
        self.edit("one or two sentences", "three sentences")
        r = self.reg()
        self.assertEqual(r.status("triage-summary"), "lock-stale")
        self.assertEqual(self.cli("verify"), 1)
        self.assertEqual(self.cli("lock"), 0)
        r = self.reg()
        self.assertEqual(r.status("triage-summary"), "changed-since-evaluation")   # lock never re-certifies
        probs = r.verify()
        self.assertTrue(any("changed since evaluation" in p and "eval-bot" in p for p in probs))
        d = r.diff("triage-summary")
        self.assertIn('-- "summary": one or two sentences, plain language', d)
        self.assertIn('+- "summary": three sentences, plain language', d)

    def test_mark_refuses_wrong_sha_and_needs_by(self):
        self.cli("lock")
        d, _ = self.run_dir([{"id": "a", "pass": True, "prompt_id": "triage-summary"}])
        er = ("--eval-run", str(d))
        self.assertEqual(self.cli("mark-evaluated", "--id", "triage-summary", "--by", "x", "--sha", "deadbeef", *er), 1)
        self.assertEqual(self.cli("mark-evaluated", "--id", "triage-summary", "--by", "  ", *er), 2)
        sha = self.reg().get("triage-summary").sha256
        self.assertEqual(self.cli("mark-evaluated", "--id", "triage-summary", "--by", "x", "--sha", sha[:12], *er), 0)

    def test_mark_evaluated_without_eval_run_is_refused(self):
        self.cli("lock")
        with self.assertRaises(SystemExit):
            self.cli("mark-evaluated", "--id", "triage-summary", "--by", "x")
        self.assertIsNone(self.reg().lock["prompts"]["triage-summary"]["evaluated_at"])

    def test_mark_evaluated_with_tampered_results_is_refused(self):
        self.cli("lock")
        d, _ = self.run_dir([{"id": "a", "pass": False, "prompt_id": "triage-summary"}])
        run = json.loads((d / "run.json").read_text())
        (d / "results.jsonl").write_text(json.dumps({"id": "a", "pass": True, "prompt_id": "triage-summary"}) + "\n")
        self.assertEqual(self.mark(d), 1)
        self.assertIsNone(self.reg().lock["prompts"]["triage-summary"]["evaluated_at"])
        (d / "run.json").unlink()
        self.assertEqual(self.mark(d), 1)
        self.assertIn("results_sha256", run)

    def test_mark_evaluated_with_failing_case_is_refused(self):
        self.cli("lock")
        d, _ = self.run_dir([{"id": "a", "pass": True, "prompt_id": "triage-summary"},
                             {"id": "b", "pass": False, "prompt_id": "triage-summary"}])
        self.assertEqual(self.mark(d), 1)
        d, _ = self.run_dir([{"id": "c", "pass": True, "prompt_id": "cited-answer"}], name="other")
        self.assertEqual(self.mark(d), 1)           # no case for this prompt at all
        self.assertIsNone(self.reg().lock["prompts"]["triage-summary"]["evaluated_at"])

    def test_mark_evaluated_with_passing_run_records_ref(self):
        self.cli("lock")
        d, sha = self.run_dir([{"id": "a", "pass": True, "prompt_id": "triage-summary"},
                               {"id": "b", "pass": True, "prompt_id": "cited-answer"}])
        self.assertEqual(self.mark(d), 0)
        entry = self.reg().lock["prompts"]["triage-summary"]
        self.assertEqual(entry["evaluation_ref"], f"llm-eval:{sha}")
        self.assertEqual(self.cli("verify"), 1)     # cited-answer is still unevaluated
        entry["evaluation_ref"] = "EVAL-1"
        self.lock.write_text(json.dumps({"prompts": {"triage-summary": entry}}))
        self.assertTrue(any("evaluation_ref" in p for p in self.reg().verify()))

    def test_mark_evaluated_refuses_run_of_an_older_prompt(self):
        self.cli("lock")
        d, _ = self.run_dir([{"id": "a", "pass": True, "prompt_id": "triage-summary"}])
        old = self.reg().get("triage-summary").sha256
        p = self.d / "prompts" / "triage-summary.md"
        p.write_text(p.read_text(encoding="utf-8") + "\nAlso say thank you.\n", encoding="utf-8")
        new = self.reg().get("triage-summary").sha256
        with self.assertRaisesRegex(RuntimeError, old[:12] + ".*" + new[:12] + "|" + new[:12] + ".*" + old[:12]):
            self.reg().mark_evaluated("triage-summary", "eval-bot", d)
        self.assertEqual(self.mark(d), 1)
        self.assertIsNone(self.reg().lock["prompts"]["triage-summary"]["evaluated_at"])

    def test_mark_evaluated_refuses_case_without_prompt_sha(self):
        self.cli("lock")
        d, _ = self.run_dir([{"id": "a", "pass": True, "prompt_id": "triage-summary", "prompt_sha256": None}])
        self.assertEqual(self.mark(d), 1)

    def test_removed_prompt_flagged(self):
        self.cli("lock")
        d, _ = self.run_dir([{"id": "a", "pass": True, "prompt_id": "triage-summary"},
                             {"id": "b", "pass": True, "prompt_id": "cited-answer"}])
        self.cli("mark-evaluated", "--id", "triage-summary", "--id", "cited-answer", "--by", "x", "--eval-run", str(d))
        (self.d / "prompts" / "cited-answer.md").unlink()
        self.assertTrue(any("file is gone" in p for p in self.reg().verify()))

    def test_cli_render_and_bad_vars(self):
        self.assertEqual(self.cli("render", "--id", "triage-summary", "--var", "ticket_text=x",
                                  "--var", "audience=y", "--json"), 0)
        self.assertEqual(self.cli("render", "--id", "triage-summary", "--var", "ticket_text=x"), 2)
        self.assertEqual(self.cli("render", "--id", "triage-summary", "--var", "novalue"), 2)
        self.assertEqual(self.cli("list"), 0)



GOLDEN = HERE / "golden"
# Written by prompt_registry at a189b27 (lock, then mark-evaluated for golden-alpha), before verify went
# through version_lock. The digests are literals so a change to the hashed bytes shows up here.
GOLDEN_SHA = {"golden-alpha": "0e7b3c45c93b15b94e0b3cb32167c88ab20f6b0854a5abf20c1ba43c2b340454",
              "golden-beta": "e72b2a34cff3570941951e285aba8874afb317919e215c28d972d46c7d01357c"}


class LockThroughVersionLock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        shutil.copytree(GOLDEN, self.d / "g")
        self.prompts = self.d / "g" / "prompts"
        self.lock = self.d / "g" / "prompts.lock.json"

    def tearDown(self):
        self.tmp.cleanup()

    def reg(self):
        return pr.Registry(self.prompts, self.lock)

    def test_existing_lockfile_verifies(self):
        # a lock written by the code before this change: same digests, same statuses, same problems
        r = self.reg()
        self.assertEqual({k: v.sha256 for k, v in r.prompts.items()}, GOLDEN_SHA)
        self.assertEqual({k: r.status(k) for k in r.prompts},
                         {"golden-alpha": "evaluated", "golden-beta": "never-evaluated"})
        self.assertEqual(r.verify(), ["golden-beta: never evaluated"])

    def test_relock_of_existing_lockfile_is_byte_identical(self):
        before = self.lock.read_bytes()
        r = self.reg()
        self.assertEqual(r.lock_all(), [])
        self.assertEqual(self.lock.read_bytes(), before)
        self.assertEqual({k: v["sha256"] for k, v in json.loads(before)["prompts"].items()}, GOLDEN_SHA)

    def test_lockfile_keeps_its_own_shape(self):
        self.lock.unlink()
        self.reg().lock_all()
        data = json.loads(self.lock.read_text(encoding="utf-8"))
        self.assertEqual(sorted(data), ["prompts", "version"])
        self.assertEqual(sorted(data["prompts"]["golden-beta"]),
                         ["evaluated_at", "evaluated_by", "evaluated_sha256", "evaluation_ref",
                          "file", "locked_at", "sha256", "version"])
        self.assertEqual({k: v["sha256"] for k, v in data["prompts"].items()}, GOLDEN_SHA)
        self.assertEqual(data["prompts"]["golden-beta"]["version"], "2")

    def test_empty_current_with_lock_is_not_clean(self):
        # regression: already true before the change (b3 13). Every locked prompt reads as gone.
        for f in self.prompts.glob("*.md"):
            f.unlink()
        probs = self.reg().verify()
        self.assertEqual(sorted(p.split(":")[0] for p in probs), ["golden-alpha", "golden-beta"])
        self.assertTrue(all("file is gone" in p for p in probs))

    def test_empty_registry_with_empty_lock_stays_ok(self):
        # version_lock reads an empty current as inconclusive; this registry keeps its answer for it
        for f in self.prompts.glob("*.md"):
            f.unlink()
        self.lock.unlink()
        self.assertEqual(self.reg().verify(), [])
        self.assertEqual(pr.main(["--dir", str(self.prompts), "--lock", str(self.lock), "verify"]), 0)

    def test_edit_in_place_is_lock_stale(self):
        p = self.prompts / "golden-alpha.md"
        p.write_text(p.read_text(encoding="utf-8").replace("Hello", "Hi"), encoding="utf-8")
        r = self.reg()
        self.assertEqual(r.status("golden-alpha"), "lock-stale")
        self.assertTrue(any(x.startswith("golden-alpha: file sha") for x in r.verify()))

    def test_version_bump_with_edit_is_lock_stale_not_missing(self):
        # version is part of the lib's identity, so this is one removed and one added entry for the id
        p = self.prompts / "golden-alpha.md"
        p.write_text(p.read_text(encoding="utf-8").replace("1.0.0", "1.0.1").replace("Hello", "Hi"), encoding="utf-8")
        probs = self.reg().verify()
        self.assertTrue(any(x.startswith("golden-alpha: file sha") and "differs from lock" in x for x in probs), probs)
        self.assertFalse(any("file is gone" in x or "not in the lock file" in x for x in probs), probs)

    def test_new_prompt_is_unlocked_and_removed_one_is_gone(self):
        (self.prompts / "golden-beta.md").rename(self.prompts / "golden-gamma.md")
        text = (self.prompts / "golden-gamma.md").read_text(encoding="utf-8").replace("golden-beta", "golden-gamma")
        (self.prompts / "golden-gamma.md").write_text(text, encoding="utf-8")
        probs = self.reg().verify()
        self.assertIn("golden-gamma: not in the lock file (run lock, then evaluate)", probs)
        self.assertIn("golden-beta: in the lock file but the prompt file is gone", probs)

    def test_uses_version_lock(self):
        # the changed-in-place check and the digest build are version_lock's: replace both and the registry follows
        vl = pr._version_lock()
        r = self.reg()
        calls = []
        real_check, real_entries = vl.check, vl.lock_entries

        def check(current, locked):
            calls.append(("check", dict(current), dict(locked)))
            return real_check(current, locked)

        def entries(items, *, digest_of):
            calls.append(("lock_entries", [i.key for i in items]))
            return real_entries(items, digest_of=digest_of)

        with mock.patch.object(vl, "check", check), mock.patch.object(vl, "lock_entries", entries):
            r.verify()
            r.lock_all()
        kinds = [c[0] for c in calls]
        self.assertEqual(kinds, ["check", "lock_entries"])
        key = vl.Item("golden-alpha", "1.0.0", None).entry_id
        self.assertEqual(calls[0][1][key], GOLDEN_SHA["golden-alpha"])
        self.assertEqual(calls[0][2][key], GOLDEN_SHA["golden-alpha"])

        # and its verdict decides: a lib that finds a change makes verify report lock-stale
        fake = vl.Report((vl.Change(vl.CHANGED_IN_PLACE, key, "a" * 64, "b" * 64, "x"),), 1)
        with mock.patch.object(vl, "check", lambda current, locked: fake):
            self.assertTrue(any(x.startswith("golden-alpha: file sha") for x in self.reg().verify()))

    def test_duplicate_refusal_comes_from_version_lock(self):
        vl = pr._version_lock()
        boom = vl.DuplicateName("golden-alpha@1.0.0 appears twice", names=["x"])
        with mock.patch.object(vl, "lock_entries", side_effect=boom):
            with self.assertRaisesRegex(pr.PromptError, "appears twice"):
                self.reg().lock_all()
        self.assertEqual(pr.main(["--dir", str(self.prompts), "--lock", str(self.lock), "lock"]), 0)


if __name__ == "__main__":
    unittest.main()
