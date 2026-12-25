import json
import unittest

from engine_attestation import (
    FINDING,
    NO_METADATA,
    PROVEN,
    audit_engine,
    served_engine,
)


def lines(*events):
    return [json.dumps(event) for event in events]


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
            lines({"type": "init", "plugins": [], "commands": []}), want_model="engine-a"
        )
        self.assertEqual(code, FINDING)
        self.assertTrue(any("unverified" in p for p in problems))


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
        self.assertEqual((code, problems), (PROVEN, []))

    def test_blank_lines_are_skipped(self):
        raw = ["", "  "] + lines({"type": "init", "model": "engine-a"})
        self.assertEqual(audit_engine(raw, want_model="engine-a")[0], PROVEN)


class WhatIsChecked(unittest.TestCase):
    def test_a_plugin_that_did_not_load_is_reported_by_name(self):
        code, problems = audit_engine(
            lines({"type": "init", "model": "engine-a", "plugins": [{"name": "alpha"}]}),
            want_plugins=("alpha", "beta"),
        )
        self.assertEqual(code, FINDING)
        self.assertEqual(len(problems), 1)
        self.assertIn("beta", problems[0])

    def test_a_command_that_did_not_resolve_is_an_unguided_run(self):
        code, problems = audit_engine(
            lines({"type": "init", "model": "engine-a", "commands": ["/other"]}),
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
            lines({"type": "init", "model": "engine-a-20260501"}), want_model="engine-a"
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


if __name__ == "__main__":
    unittest.main()
