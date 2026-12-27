import io
import json
import sys
import unittest
from pathlib import Path

MOD = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(MOD))
from _kitpath import resolve  # noqa: E402
from engine_attestation import (  # noqa: E402
    FINDING,
    NO_METADATA,
    NO_RESULT,
    PROVEN,
    audit_engine,
    served_engine,
    verdict,
)
from ground_rules.errors import InputError, LoneString  # noqa: E402
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS  # noqa: E402


RESULT_A = {"type": "result", "billed_model": "engine-a"}


def lines(*events):
    return [json.dumps(event) for event in events]


class WhereItLives(unittest.TestCase):
    def test_engine_attestation_lives_in_llm_eval(self):
        path = resolve("llm-eval", "engine_attestation", start=MOD)
        self.assertTrue(path.is_file())
        self.assertIn("def audit_engine", path.read_text(encoding="utf-8"))
        with self.assertRaises(LookupError):
            resolve("evidence", "engine_attestation", start=MOD)


class AbsentMetadataIsNotAPass(unittest.TestCase):
    def test_no_init_record_is_its_own_exit_code(self):
        code, problems = audit_engine([], want_model="engine-a")
        self.assertEqual(code, NO_METADATA)
        self.assertIn("never recorded starting", problems[0])

    def test_only_a_result_record_still_has_no_init(self):
        code, _ = audit_engine(lines({"type": "result", "billed_model": "engine-a"}))
        self.assertEqual(code, NO_METADATA)

    def test_a_missing_engine_field_is_a_finding_not_a_pass(self):
        code, problems = audit_engine(
            lines({"type": "init", "plugins": [], "commands": []}, {"type": "result"}), want_model="engine-a"
        )
        self.assertEqual(code, FINDING)
        self.assertTrue(any("engine not reported" in p and "unverified" in p for p in problems))


class RecordSelection(unittest.TestCase):
    def test_first_init_wins_and_last_result_wins(self):
        code, problems = audit_engine(
            lines(
                {"type": "init", "model": "engine-a"},
                {"type": "init", "model": "engine-b"},
                {"type": "result", "billed_model": "engine-a"},
                {"type": "result", "billed_model": "engine-b"},
            ),
            want_model="engine-b",
        )
        # The last result is what was billed, so engine-b is proven even though
        # the first init said engine-a.
        self.assertEqual((code, problems), (PROVEN, []))

    def test_a_truncated_tail_does_not_erase_a_good_init_record(self):
        raw = lines({"type": "init", "model": "engine-a", "plugins": [{"name": "p"}]})
        raw.append('{"type": "resu')  # killed mid-write
        code, problems = audit_engine(raw, want_model="engine-a", want_plugins=("p",))
        # b1 D16: the init record survives (no plugin or engine finding), but a run whose result
        # record was lost is not proven; the only finding is the missing result.
        self.assertEqual(code, FINDING)
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith(NO_RESULT))

    def test_blank_lines_are_skipped(self):
        raw = ["", "  "] + lines({"type": "init", "model": "engine-a"}, {"type": "result", "billed_model": "engine-a"})
        self.assertEqual(audit_engine(raw, want_model="engine-a")[0], PROVEN)


class WhatIsChecked(unittest.TestCase):
    def test_a_plugin_that_did_not_load_is_reported_by_name(self):
        code, problems = audit_engine(
            lines({"type": "init", "model": "engine-a", "plugins": [{"name": "alpha"}]}, RESULT_A),
            want_plugins=("alpha", "beta"),
        )
        self.assertEqual(code, FINDING)
        self.assertEqual(len(problems), 1)
        self.assertIn("beta", problems[0])

    def test_a_command_that_did_not_resolve_is_an_unguided_run(self):
        code, problems = audit_engine(
            lines({"type": "init", "model": "engine-a", "commands": ["/other"]}, RESULT_A),
            want_command="/wanted",
        )
        self.assertEqual(code, FINDING)
        self.assertIn("/wanted", problems[0])

    def test_a_different_engine_is_reported_with_both_names(self):
        code, problems = audit_engine(
            lines(
                {"type": "init", "model": "engine-a"},
                {"type": "result", "billed_model": "engine-z"},
            ),
            want_model="engine-a",
        )
        self.assertEqual(code, FINDING)
        self.assertIn("engine-a", problems[0])
        self.assertIn("engine-z", problems[0])

    def test_a_version_suffix_on_the_served_engine_still_matches(self):
        code, _ = audit_engine(
            lines({"type": "init", "model": "engine-a-20260501"}, {"type": "result"}), want_model="engine-a"
        )
        self.assertEqual(code, PROVEN)

    def test_a_self_reported_error_is_a_finding_even_when_everything_matches(self):
        code, problems = audit_engine(
            lines(
                {"type": "init", "model": "engine-a"},
                {"type": "result", "billed_model": "engine-a", "is_error": True},
            ),
            want_model="engine-a",
        )
        self.assertEqual(code, FINDING)
        self.assertIn("self-reported an error", problems[0])


class TheReplyIsNeverEvidence(unittest.TestCase):
    def test_a_reply_denying_the_sentinel_cannot_make_the_run_pass(self):
        # The defining property: the text of the reply is not read at all, so the
        # classic "I was not given any sentinel value SENTINEL-7" answer -- which
        # contains the sentinel it denies -- has no effect on the verdict.
        denial = {
            "type": "result",
            "billed_model": "engine-z",
            "text": "I have no sentinel named SENTINEL-7.",
        }
        code, problems = audit_engine(
            lines({"type": "init", "model": "engine-z"}, denial), want_model="engine-a"
        )
        self.assertEqual(code, FINDING)
        self.assertTrue(all("SENTINEL-7" not in p for p in problems))


class ServedEngine(unittest.TestCase):
    def test_none_when_the_records_do_not_carry_it(self):
        self.assertIsNone(served_engine(lines({"type": "init", "plugins": []})))

    def test_the_billed_engine_wins_over_the_requested_one(self):
        self.assertEqual(
            served_engine(
                lines(
                    {"type": "init", "model": "engine-a"},
                    {"type": "result", "billed_model": "engine-z"},
                )
            ),
            "engine-z",
        )


class Defects(unittest.TestCase):
    def test_b1_D16_a_missing_result_record_is_inconclusive(self):
        code, problems = audit_engine(lines({"type": "init", "model": "engine-a"}), want_model="engine-a")
        self.assertEqual(code, FINDING)
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith(NO_RESULT + ":"))
        self.assertEqual(verdict(code, problems), INCONCLUSIVE)

    def test_b1_D16_a_missing_result_with_no_expectations_is_still_not_proven(self):
        code, _ = audit_engine(lines({"type": "init", "model": "engine-a"}))
        self.assertEqual(code, FINDING)

    def test_guard_a_result_record_with_everything_matching_is_proven(self):
        raw = lines({"type": "init", "model": "engine-a"}, RESULT_A)
        code, problems = audit_engine(raw, want_model="engine-a")
        self.assertEqual((code, problems), (PROVEN, []))
        self.assertEqual(verdict(code, problems), PASS)

    def test_b1_D16_another_finding_outranks_the_missing_result(self):
        code, problems = audit_engine(lines({"type": "init", "model": "engine-z"}), want_model="engine-a")
        self.assertEqual(code, FINDING)
        self.assertEqual(len(problems), 2)
        self.assertEqual(verdict(code, problems), FAIL)


class Verdicts(unittest.TestCase):
    def test_no_metadata_is_inconclusive_and_no_lines_is_no_metadata(self):
        self.assertEqual(audit_engine([])[0], NO_METADATA)
        self.assertEqual(verdict(NO_METADATA, ["x"]), INCONCLUSIVE)

    def test_an_exit_code_that_is_not_an_exit_code_is_input_error(self):
        for code in (True, 3, "0", None, 0.0):
            with self.subTest(code=code):
                with self.assertRaises(InputError):
                    verdict(code, [])


class Inputs(unittest.TestCase):
    def test_a_lone_string_of_lines_is_refused(self):
        with self.assertRaises(LoneString):
            audit_engine('{"type": "init"}')
        with self.assertRaises(LoneString):
            served_engine(b'{"type": "init"}')

    def test_a_mapping_or_a_number_of_lines_is_input_error(self):
        for bad in ({"type": "init"}, 5, None):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    audit_engine(bad)

    def test_a_line_that_is_not_text_is_input_error(self):
        with self.assertRaises(InputError):
            audit_engine([5])

    def test_a_lone_string_of_plugin_names_is_refused(self):
        with self.assertRaises(LoneString):
            audit_engine(lines({"type": "init"}), want_plugins="alpha")

    def test_wanted_names_must_be_text(self):
        for kwargs in ({"want_model": 5}, {"want_command": ""}, {"want_model": ["a"]}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(InputError):
                    audit_engine(lines({"type": "init"}), **kwargs)

    def test_a_stream_is_read_line_by_line_from_a_file_and_a_generator(self):
        text = "\n".join(lines({"type": "init", "model": "engine-a"}, RESULT_A)) + "\n"
        self.assertEqual(audit_engine(io.StringIO(text), want_model="engine-a")[0], PROVEN)
        self.assertEqual(audit_engine((line for line in text.splitlines()), want_model="engine-a")[0], PROVEN)

    def test_a_deeply_nested_line_is_skipped_not_fatal(self):
        deep = "[" * 100000
        raw = [deep] + lines({"type": "init", "model": "engine-a"}, RESULT_A)
        self.assertEqual(audit_engine(raw, want_model="engine-a")[0], PROVEN)

    def test_R93_plugins_that_are_not_a_list_are_a_malformed_record_finding(self):
        for plugins in ("alpha", 5, {"name": "alpha"}):
            with self.subTest(plugins=plugins):
                # Even when nothing about plugins was asked for, a malformed record is a finding.
                code, problems = audit_engine(lines({"type": "init", "model": "engine-a", "plugins": plugins},
                                                    RESULT_A))
                self.assertEqual(code, FINDING)
                self.assertTrue(any("malformed" in p and "plugins" in p for p in problems))
                self.assertEqual(verdict(code, problems), FAIL)

    def test_R93_a_missing_or_null_plugins_field_is_not_malformed(self):
        for init in ({"type": "init", "model": "engine-a"}, {"type": "init", "model": "engine-a", "plugins": None}):
            with self.subTest(init=init):
                self.assertEqual(audit_engine(lines(init, RESULT_A))[0], PROVEN)

    def test_R92_a_version_or_variant_suffix_after_a_separator_matches(self):
        pairs = [("claude-sonnet-4-5", "claude-sonnet-4-5@20250929"), ("claude-sonnet-4-5", "claude-sonnet-4-5[1m]"),
                 ("claude-sonnet-4-5", "claude-sonnet-4-5_20250929"), ("gpt-4", "gpt-4:0613"),
                 ("llama3", "llama3.1:8b"), ("engine-a", "engine-a-20260501"), ("engine-a", "engine-a")]
        for wanted, served in pairs:
            with self.subTest(wanted=wanted, served=served):
                code, problems = audit_engine(lines({"type": "init", "model": served}, {"type": "result"}),
                                              want_model=wanted)
                self.assertEqual((code, problems), (PROVEN, []))

    def test_R92_a_longer_name_without_a_separator_is_a_different_engine(self):
        for wanted, served in (("engine-a", "engine-ab"), ("gpt-4", "gpt-4o"), ("claude-sonnet-4", "claude-sonnet-45")):
            with self.subTest(served=served):
                code, _ = audit_engine(lines({"type": "init", "model": served}, {"type": "result"}), want_model=wanted)
                self.assertEqual(code, FINDING)

    def test_a_longer_engine_name_sharing_a_prefix_is_a_different_engine(self):
        for served in ("engine-ab", "engine-a2", "enginex"):
            with self.subTest(served=served):
                code, _ = audit_engine(lines({"type": "init", "model": served}, {"type": "result"}),
                                       want_model="engine-a")
                self.assertEqual(code, FINDING)


if __name__ == "__main__":
    unittest.main()
