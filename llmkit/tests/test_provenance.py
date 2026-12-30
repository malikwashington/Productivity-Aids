import io
import subprocess
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from llmkit import untrusted
from llmkit._kit import structured_output
from llmkit.provenance import cli, core, judge

SOURCES_A = ["Built the nightly Spark ETL for the claims warehouse.",
             "Reduced warehouse cost by 40% in 2024."]
SOURCES_B = ["Led a team of three analysts."]


def statements():
    return [
        {"ref": "answer-1", "text": "Built the nightly Spark ETL.", "sources": SOURCES_A},
        {"ref": "answer-2", "text": "Single-handedly cut cost by 60%.", "sources": SOURCES_A},
        {"ref": "answer-3", "text": "Built the nightly Spark ETL.", "sources": SOURCES_A},
        {"ref": "answer-4", "text": "Led a team of three.", "sources": SOURCES_B},
    ]


IDENTITY = lambda text: text  # tests with a fake runner pass the redactor explicitly


def fake_judge(prompt, *, label=""):
    """Marks any statement mentioning 60% unsupported, everything else supported."""
    # The fence description quotes the markers too; the block itself starts a line.
    body = untrusted.unfence(prompt[prompt.rindex("\n<<<U:") + 1:].strip())
    stmts = json.loads(body)["statements"]
    out = {}
    for sid, text in stmts.items():
        bad = "60%" in text
        status = "unsupported" if bad else "supported"
        out[sid] = {"verdict": status,
                    "claims": [{"claim": text, "status": status, "source": None}],
                    "information_lost": None}
    return "Here you go:\n```json\n" + json.dumps({"responses": out}) + "\n```"



class EmptyClaimsTest(unittest.TestCase):
    def test_a_verdict_with_no_claims_is_valid_but_an_empty_verdict_is_not(self):
        so = structured_output()
        self.assertEqual(so.validate({"verdict": "supported", "claims": []}, core.VERDICT_SCHEMA), [])
        self.assertEqual([e["message"] for e in so.validate({"verdict": "", "claims": []}, core.VERDICT_SCHEMA)],
                         ["missing required property 'verdict'"])


class CoreTest(unittest.TestCase):
    def test_hash_ignores_source_order(self):
        self.assertEqual(core.content_hash("x", ["a", "b"]), core.content_hash("x", ["b", "a"]))

    def test_cache_excludes_unchanged_statements(self):
        st = statements()
        cached = {core.content_hash(st[3]["text"], st[3]["sources"]): {"verdict": "supported"}}
        items, mapping, carried = core.build_worklist(st, cached)
        self.assertEqual(len(mapping), 4)
        self.assertEqual(list(carried), ["item-0004"])
        self.assertEqual(len(items), 3)
        self.assertNotIn("answer-1", json.dumps(items))

    def test_statement_without_sources_is_an_error(self):
        with self.assertRaises(ValueError):
            core.build_worklist([{"ref": 1, "text": "x", "sources": []}], {})

    def test_worst_verdict_wins(self):
        merged = core.merge_runs([
            {"responses": {"i": {"verdict": "supported", "claims": []}}},
            {"responses": {"i": {"verdict": "stretch", "claims": [{"claim": "c"}]}}},
            {"responses": {"i": {"verdict": "nonsense"}}},
        ])
        self.assertEqual(merged["i"]["verdict"], "stretch")

    def test_blind_terms(self):
        self.assertEqual(core.leaked_terms({"t": "Prepared for ACME Corp"}, ["acme", "zeta"]),
                         ["acme"])


class JudgeTest(unittest.TestCase):
    def test_dedupes_batches_by_source_and_fans_out(self):
        items, _, _ = core.build_worklist(statements(), {})
        batches, groups = judge.plan_batches(items, chunk=20)
        self.assertEqual(len(groups), 3)
        self.assertEqual(len(batches), 2)

        calls = []

        def counting(prompt, *, label=""):
            calls.append(label)
            return fake_judge(prompt)

        out, failures = judge.judge_items(items, counting, log=lambda *_: None, redact=IDENTITY)
        self.assertEqual(failures, [])
        self.assertEqual(len(calls), 2)
        self.assertEqual(set(out["responses"]), {"item-0001", "item-0002", "item-0003",
                                                 "item-0004"})
        self.assertEqual(out["responses"]["item-0002"]["verdict"], "unsupported")

    def test_garbage_reply_is_retried_then_reported(self):
        items, _, _ = core.build_worklist(statements()[3:], {})
        out, failures = judge.judge_items(items, lambda p, *, label="": "no json here", redact=IDENTITY,
                                          attempts=2, log=lambda *_: None)
        self.assertEqual(out["responses"], {})
        self.assertEqual(len(failures), 1)


class CliTest(unittest.TestCase):
    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(list(argv))
        return code, buf.getvalue()

    def test_emit_respond_ingest_then_cache(self):
        out_dir = tempfile.mkdtemp()
        st_path = os.path.join(out_dir, "statements.json")
        with open(st_path, "w") as fh:
            json.dump(statements(), fh)

        code, _ = self.run_cli("emit", "--statements", st_path, "--out-dir", out_dir)
        self.assertEqual(code, 0)
        with open(os.path.join(out_dir, "requests.json")) as fh:
            items = json.load(fh)["items"]
        responses, _ = judge.judge_items(items, fake_judge, log=lambda *_: None, redact=IDENTITY)
        with open(os.path.join(out_dir, "responses_1.json"), "w") as fh:
            json.dump(responses, fh)

        code, report = self.run_cli("ingest", "--out-dir", out_dir)
        self.assertEqual(code, 1)
        self.assertIn("[answer-2] UNSUPPORTED", report)
        code, _ = self.run_cli("ingest", "--out-dir", out_dir, "--fail-on", "never")
        self.assertEqual(code, 0)

        # Second pass: everything is cached, nothing left to judge.
        os.remove(os.path.join(out_dir, "responses_1.json"))
        _, msg = self.run_cli("emit", "--statements", st_path, "--out-dir", out_dir)
        self.assertIn("0 to judge, 4 from cache", msg)
        code, report = self.run_cli("ingest", "--out-dir", out_dir, "--fail-on", "stretch")
        self.assertEqual(code, 1)
        self.assertIn("1 unsupported", report)

    def test_judge_redacts_values_before_serializing(self):
        from functools import partial
        from unittest import mock
        from llmkit import runners, untrusted
        from llmkit.tests.test_runners import FakeRun, POLICY
        source = ("Call:\n415-555-0123\nBank:\nGB82 WEST 1234 5698 7654 32\n"
                  "Mail:\nalice.synthetic@example.test")
        item = {"id": "item-0001", "text": "Contact us", "sources": [source]}
        run = FakeRun(stdout='{"responses":{"item-0001":{"verdict":"supported","claims":[]}}}')
        factory = partial(runners.claude_cli, cwd=".", run=run)
        with mock.patch.object(runners, "claude_cli", factory), \
             mock.patch.object(cli, "_load", return_value={"items": [item]}), \
             mock.patch.object(cli.fsio, "atomic_write_json"):
            code, _ = self.run_cli("judge", "--out-dir", ".", "--approval-ref", "D",
                                   "--privacy-policy", POLICY)
        self.assertEqual(code, 0)
        sent = run.calls[0][1]["input"]
        body = untrusted.unfence(sent[sent.rindex("\n<<<U:") + 1:].strip())
        self.assertEqual(json.loads(body)["sources"],
                         ["Call:\n[PHONE]\nBank:\n[IBAN]\nMail:\n[EMAIL]"])

    def test_public_judge_items_redacts_through_the_gated_runner(self):
        from llmkit.runners import claude_cli
        from llmkit.tests.test_runners import FakeRun, POLICY
        run = FakeRun(stdout=json.dumps({"responses": {"item-0001": {"verdict": "supported",
                                                                       "claims": []}}}))
        runner = claude_cli(cwd=".", run=run, privacy={"policy": POLICY, "approval_ref": "D"})
        items = core.build_worklist([{"ref": "a", "text": "Contact us",
                                      "sources": ["Call:\n415-555-0123"]}], {})[0]
        judge.judge_items(items, runner, log=lambda *_: None)
        self.assertNotIn("415-555-0123", run.calls[0][1]["input"])

    def test_item_ids_and_non_string_sources_are_redacted(self):
        from llmkit.runners import claude_cli
        from llmkit.tests.test_runners import FakeRun, POLICY, SECRET
        sent = []

        def run(argv, **kw):
            sent.append(kw["input"])
            return subprocess.CompletedProcess(argv, 0, REPLY[0], "")

        REPLY = [""]
        runner = claude_cli(cwd=".", run=run, privacy={"policy": POLICY, "approval_ref": "D"})
        item = {"id": f"item-{SECRET}", "text": "t", "sources": [12345, f"mail {SECRET}"]}
        redacted_id = runner.redact(item["id"])
        REPLY[0] = json.dumps({"responses": {redacted_id: {"verdict": "supported", "claims": []}}})
        out, failures = judge.judge_items([item], runner, attempts=1, log=lambda *_: None)
        self.assertNotIn(SECRET, sent[0])
        self.assertIn("12345", sent[0])
        self.assertEqual(failures, [])
        self.assertEqual(list(out["responses"]), [item["id"]])

    def test_nested_non_string_source_is_redacted_before_it_is_text(self):
        # F3 at 80c3c00: a dict source was str()-ed first; the escaped newline moved the
        # detector's boundary and the phone number went out.
        from llmkit.runners import claude_cli
        from llmkit.tests.test_runners import FakeRun, POLICY
        run = FakeRun(stdout="{}")
        runner = claude_cli(cwd=".", run=run, privacy={"policy": POLICY, "approval_ref": "D"})
        source = "Call:\n415-555-0123"
        self.assertNotIn("415-555-0123", runner.redact(source))
        items = core.build_worklist([{"text": "Contact us", "sources": [{"note": source}]}], {})[0]
        judge.judge_items(items, runner, attempts=1, log=lambda *_: None)
        sent = run.calls[0][1]["input"]
        self.assertNotIn("415-555-0123", sent)
        body = untrusted.unfence(sent[sent.rindex("\n<<<U:") + 1:].strip())
        self.assertEqual(json.loads(body)["sources"], [{"note": "Call:\n[PHONE]"}])

    def test_nested_non_string_statement_and_keys_are_redacted(self):
        from llmkit.runners import claude_cli
        from llmkit.tests.test_runners import FakeRun, POLICY, SECRET, PHONE, IBAN
        run = FakeRun(stdout="{}")
        runner = claude_cli(cwd=".", run=run, privacy={"policy": POLICY, "approval_ref": "D"})
        text = {"claim": "Reach us", "contact": {SECRET: [f"Call:\n{PHONE}"]}}
        sources = [[{"bank": f"Bank:\n{IBAN}"}], 7]
        items, mapping, _ = core.build_worklist([{"ref": "r", "text": text, "sources": sources}], {})
        self.assertEqual(items[0]["text"], text)
        self.assertEqual(items[0]["sources"], sources)
        judge.judge_items(items, runner, attempts=1, log=lambda *_: None)
        sent = run.calls[0][1]["input"]
        for secret in (SECRET, PHONE, IBAN):
            self.assertNotIn(secret, sent)
        body = json.loads(untrusted.unfence(sent[sent.rindex("\n<<<U:") + 1:].strip()))
        self.assertEqual(body["statements"]["item-0001"],
                         {"claim": "Reach us", "contact": {"[EMAIL]": ["Call:\n[PHONE]"]}})
        self.assertEqual(body["sources"], [[{"bank": "Bank:\n[IBAN]"}], 7])

    def test_sources_that_are_not_json_are_kept_as_text_at_emit(self):
        """Audit row 22: the base str()-ed every source; what JSON cannot hold becomes its
        str() again instead of being refused. A text JSON cannot hold is still refused (the
        base took only a str text; row 29)."""
        items = core.build_worklist([{"text": "t", "sources": [{"a": {1, 2}}]}], {})[0]
        self.assertEqual(items[0]["sources"], [{"a": "{1, 2}"}])
        for text in ({1: "x"}.keys(), float("nan")):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    core.build_worklist([{"text": text, "sources": ["s"]}], {})

    def test_cache_key_of_string_statements_is_unchanged(self):
        # Keeping values structured must not invalidate caches built from plain strings.
        import hashlib
        old = hashlib.sha256(core._PROMPT_VERSION.encode("ascii") + b"\x00")
        old.update(b"Built it.\x00")
        for s in ("s1", "s2"):
            old.update(s.encode("utf-8") + b"\x01")
        self.assertEqual(core.content_hash(" Built it. ", ["s2 ", " s1"]), old.hexdigest())

    def test_statement_ids_that_redact_alike_fail_the_whole_batch(self):
        """Pins a ruling: two ids that redact to the same placeholder are refused (ValueError
        in the gate), so the batch fails and nothing is sent, rather than one verdict being
        given to the wrong statement."""
        from llmkit.runners import claude_cli
        from llmkit.tests.test_runners import FakeRun, POLICY, SECRET
        run = FakeRun(stdout="{}")
        runner = claude_cli(cwd=".", run=run, privacy={"policy": POLICY, "approval_ref": "D"})
        items = [{"id": f"item-{SECRET}", "text": "a", "sources": ["s"]},
                 {"id": "item-bob.synthetic@example.test", "text": "b", "sources": ["s"]}]
        from unittest import mock
        with mock.patch.object(judge.time, "sleep"):
            out, failures = judge.judge_items(items, runner, attempts=2, log=lambda *_: None)
        self.assertEqual(run.calls, [])
        self.assertEqual(out["responses"], {})
        self.assertEqual(len(failures), 1)
        self.assertIn("same after redaction", failures[0][1])

    def test_approval_ref_without_policy_is_an_explicit_opt_out(self):
        """Pins a ruling: `--approval-ref` alone opts out under that approval and sends text
        unredacted; it is a recorded decision, not a missing one."""
        from functools import partial
        from unittest import mock
        from llmkit import runners
        from llmkit.tests.test_runners import FakeRun, SECRET
        item = {"id": "item-0001", "text": "Contact us", "sources": [SECRET]}
        run = FakeRun(stdout='{"responses":{"item-0001":{"verdict":"supported","claims":[]}}}')
        with mock.patch.object(runners, "claude_cli", partial(runners.claude_cli, cwd=".", run=run)), \
             mock.patch.object(cli, "_load", return_value={"items": [item]}), \
             mock.patch.object(cli.fsio, "atomic_write_json"):
            code, _ = self.run_cli("judge", "--out-dir", ".", "--approval-ref", "D")
        self.assertEqual(code, 0)
        self.assertIn(SECRET, run.calls[0][1]["input"])

    def test_a_numeric_source_is_redacted(self):
        """A source held as a number passes the gate like any other leaf: a card number
        given as a number is sent as [CARD], never as digits."""
        from llmkit.runners import claude_cli
        from llmkit.tests.test_runners import FakeRun, POLICY
        run = FakeRun(stdout="{}")
        runner = claude_cli(cwd=".", run=run, privacy={"policy": POLICY, "approval_ref": "D"})
        items = core.build_worklist([{"ref": "a", "text": "Paid by card",
                                      "sources": [4111111111111111]}], {})[0]
        judge.judge_items(items, runner, attempts=1, log=lambda *_: None)
        self.assertNotIn("4111111111111111", run.calls[0][1]["input"])

    def test_build_prompt_returns_an_encodable_string(self):
        """Regression: the public build_prompt returned a string holding the fenced sources
        at the base; the parts the judge sends come from build_parts."""
        prompt = judge.build_prompt(["Sales rose 5%."], [{"id": "item-0001", "text": "Sales rose."}])
        self.assertIn(b"Sales rose 5%.", prompt.encode("utf-8"))

    def test_a_duplicate_or_non_string_id_is_judged(self):
        """Audit row 20: the base build_prompt took a repeated id (the last text wins) and an
        int id (json writes it as a string); the judge maps the verdict back to the id."""
        for ids in (["item-1", "item-1"], [7]):
            items = [{"id": i, "text": f"t{n}", "sources": ["s"]} for n, i in enumerate(ids)]
            with self.subTest(ids=ids):
                out, failures = judge.judge_items(items, fake_judge, attempts=1,
                                                  log=lambda *_: None)
                self.assertEqual(failures, [])
                self.assertEqual(set(out["responses"]), set(ids))

    def test_instructions_pass_through_text_redaction(self):
        """Pins current behaviour: the judge's instruction text is a text part, so the gate
        redacts it like any text; it holds no protected value, so it arrives unchanged."""
        from llmkit.runners import gated
        from llmkit.tests.test_runners import POLICY
        seen = []
        runner = gated(lambda p, *, label="": seen.append(p) or "{}",
                       privacy={"policy": POLICY, "approval_ref": "D"}, who="x")
        items = core.build_worklist([{"ref": "a", "text": "t", "sources": ["s"]}], {})[0]
        judge.judge_items(items, runner, attempts=1, log=lambda *_: None)
        self.assertTrue(seen[0].startswith(core.INSTRUCTIONS))
        self.assertEqual(runner.redact(core.INSTRUCTIONS), core.INSTRUCTIONS)

    def test_ungated_runner_without_redact_is_accepted(self):
        """Audit row 21: as at the base, any runner callable is accepted."""
        items = core.build_worklist([{"ref": "a", "text": "t", "sources": ["s"]}], {})[0]
        out, failures = judge.judge_items(items, fake_judge, log=lambda *_: None)
        self.assertEqual((list(out["responses"]), failures), (["item-0001"], []))

    def test_serialized_prompt_is_redacted_as_a_whole_too(self):
        """Fix round 2 (db1d321 F1): the assembled prompt passes the gate after the values,
        as the brief says, so text that only the whole-prompt pass changes is changed."""
        from llmkit.runners import gated
        from llmkit.tests.test_runners import POLICY
        items = core.build_worklist([{"ref": "a", "text": "Contact us",
                                      "sources": ["Suffix:\n@example.test"]}], {})[0]
        seen = []
        runner = gated(lambda p, *, label="": seen.append(p) or "{}",
                       privacy={"policy": POLICY, "approval_ref": "D"}, who="x")
        judge.judge_items(items, runner, attempts=1, log=lambda *_: None)
        self.assertNotIn("@example.test", seen[0])
        self.assertIn('"Suffix:\\[EMAIL]"', seen[0])

    def test_a_date_of_birth_under_its_key_is_redacted(self):
        """Fix round 2, proof db1d321 F1: a DOB detector needs the key; the whole-prompt
        pass sees it, so the date is not sent."""
        from llmkit.runners import claude_cli
        from llmkit.tests.test_runners import FakeRun, POLICY
        records = json.loads('[{"text":"The applicant is an adult.",'
                             '"sources":[{"DOB":"1990-04-17"}]}]')
        items, _, _ = core.build_worklist(records, {})
        capture = FakeRun(stdout='{"responses":{"item-0001":{"verdict":"supported","claims":[]}}}')
        runner = claude_cli(cwd=".", run=capture, privacy={"policy": POLICY, "approval_ref": "D-1"})
        judge.judge_items(items, runner, attempts=1, log=lambda *_: None)
        sent = capture.calls[0][1]["input"]
        self.assertNotIn("1990-04-17", sent)
        self.assertIn('"DOB": "[DOB]"', sent)

    def test_judge_without_flags_prints_the_outbound_privacy_message(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code, _ = self.run_cli("judge", "--out-dir", ".")
        self.assertEqual(code, 2)
        self.assertIn('"privacy" is not set', err.getvalue())
        self.assertIn("(fail closed)", err.getvalue())

    def test_judge_without_privacy_decision_exits_2(self):
        out_dir = tempfile.mkdtemp()
        with open(os.path.join(out_dir, "requests.json"), "w") as fh:
            json.dump({"items": []}, fh)
        err = io.StringIO()
        with redirect_stderr(err):
            code, _ = self.run_cli("judge", "--out-dir", out_dir)
        self.assertEqual(code, 2)
        self.assertIn("\"privacy\" is not set", err.getvalue())
        self.assertFalse(os.path.exists(os.path.join(out_dir, "responses_1.json")))

    def test_blind_term_blocks_emit(self):
        out_dir = tempfile.mkdtemp()
        st_path = os.path.join(out_dir, "statements.json")
        terms = os.path.join(out_dir, "blind.txt")
        with open(st_path, "w") as fh:
            json.dump(statements(), fh)
        with open(terms, "w") as fh:
            fh.write("claims warehouse\n")
        code, _ = self.run_cli("emit", "--statements", st_path, "--out-dir", out_dir,
                               "--blind-terms", terms)
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(os.path.join(out_dir, "requests.json")))


class AuditRegressionTest(unittest.TestCase):
    """Audit of d844713: inputs the base accepted that the branch had started to refuse.
    Each test names its inventory row (audit-d844713/inventory-t6.md)."""

    def test_empty_model_still_gives_the_privacy_message(self):
        """Row 4, from proof db1d321 F3: `--model ""` no longer fails model validation
        first, so the missing decision is what is reported."""
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            code = cli.main(["judge", "--out-dir", ".", "--model", ""])
        self.assertEqual(code, 2)
        self.assertIn('"privacy" is not set', err.getvalue())

    def test_repeated_and_int_ids_are_accepted_again(self):
        """Row 20: build_prompt returns a prompt for ids the base took."""
        prompt = judge.build_prompt(["s"], [{"id": "a", "text": "t1"}, {"id": "a", "text": "t2"},
                                            {"id": 7, "text": "t3"}])
        body = json.loads(untrusted.unfence(prompt[prompt.rindex("\n<<<U:") + 1:].strip()))
        self.assertEqual(body["statements"], {"a": "t2", "7": "t3"})
        verdicts, problem = judge.judge_batch(["s"], [{"id": "a", "text": "x"},
                                                      {"id": "b", "text": "y"},
                                                      {"id": "a", "text": "x"}],
                                              fake_judge, attempts=1)
        self.assertEqual((set(verdicts), problem), ({"a", "b"}, None))

    @unittest.expectedFailure
    def test_a_string_and_an_int_id_that_print_alike_do_not_replace_each_others_verdict(self):
        """Third pass at a01e308, Task 6 F1, REGRESSION against 15a6e0f. Wanted: statements "7" (unsupported)
        and 7 (supported) either keep separate verdicts or are refused, so the merged run still says "7" is
        unsupported. Now: both are keyed as "7" in the prompt, the later supported verdict wins, and the
        merged run reports "7" supported."""
        from llmkit.provenance import merge_runs
        items = json.loads("""[
          {"id":"7","text":"Sales rose 60%.","sources":["Sales rose 5%."]},
          {"id":7,"text":"Costs fell 10%.","sources":["Costs fell 10%."]},
          {"id":"8","text":"Costs fell.","sources":["Costs fell 10%."]}]""")
        out, failures = judge.judge_items(items, fake_judge, attempts=1, log=lambda *_: None)
        if not failures:
            self.assertEqual(merge_runs([json.loads(json.dumps(out))])["7"]["verdict"], "unsupported")

    def test_an_ungated_runner_is_accepted_again(self):
        """Row 21: the base judge_items took any runner callable and sent the prompt as
        build_prompt renders it."""
        sent = []
        items = core.build_worklist([{"ref": "a", "text": "t", "sources": ["s"]}], {})[0]

        def runner(prompt, *, label=""):
            sent.append(prompt)
            return fake_judge(prompt)
        out, failures = judge.judge_items(items, runner, attempts=1, log=lambda *_: None)
        self.assertEqual(failures, [])
        self.assertEqual(sent, [judge.build_prompt(["s"], items)])

    def test_nan_source_is_accepted_again(self):
        """Rows 14 and 22: a statements file with NaN parses; the base took it."""
        records = json.loads('[{"text": "Rate unknown.", "sources": [NaN, {"rate": Infinity}]}]')
        items, _, _ = core.build_worklist(records, {})
        self.assertEqual(len(items), 1)
        prompt = judge.build_prompt(items[0]["sources"], items)
        self.assertIn("NaN", prompt)
        out, failures = judge.judge_items(items, fake_judge, attempts=1, log=lambda *_: None)
        self.assertEqual(failures, [])

    def test_sources_that_are_not_a_list_are_sent_as_given(self):
        """Row 30: an item's sources come from requests.json; the base build_prompt
        serialized them as given (a string, a dict, a number, null)."""
        for src in ("see the report", {"k": "v"}, 5, None):
            with self.subTest(src=src):
                prompt = judge.build_prompt(src, [{"id": "item-0001", "text": "t"}])
                body = json.loads(untrusted.unfence(prompt[prompt.rindex("\n<<<U:") + 1:].strip()))
                self.assertEqual(body["sources"], src)
                verdicts, problem = judge.judge_batch(src, [{"id": "item-0001", "text": "t"}],
                                                      fake_judge, attempts=1)
                self.assertEqual((list(verdicts), problem), (["item-0001"], None))

    def test_a_string_source_is_redacted_as_a_whole(self):
        """Row 30: a string source passes the gate as one string, so an email in it is
        redacted (split into characters it went out in clear)."""
        from llmkit.runners import claude_cli
        from llmkit.tests.test_runners import FakeRun, POLICY, SECRET
        run = FakeRun(stdout="{}")
        runner = claude_cli(cwd=".", run=run, privacy={"policy": POLICY, "approval_ref": "D"})
        judge.judge_batch(f"see {SECRET}", [{"id": "item-0001", "text": "t"}], runner, attempts=1)
        sent = run.calls[0][1]["input"]
        self.assertNotIn(SECRET, sent)
        body = json.loads(untrusted.unfence(sent[sent.rindex("\n<<<U:") + 1:].strip()))
        self.assertEqual(body["sources"], "see [EMAIL]")

    def test_non_json_sources_are_accepted_again(self):
        """Row 22: the base str()-ed any source; what JSON cannot copy becomes str(source)."""
        from decimal import Decimal
        from pathlib import PurePosixPath
        loop = []
        loop.append(loop)
        sources = [Decimal("1.5"), PurePosixPath("a/b"), {(1, 2): "x"}, loop]
        items, _, _ = core.build_worklist([{"text": "t", "sources": sources}], {})
        self.assertEqual(items[0]["sources"], ["1.5", "a/b", "{(1, 2): 'x'}", "[[...]]"])


if __name__ == "__main__":
    unittest.main()
