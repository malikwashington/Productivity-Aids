import _libpath  # noqa: F401  (puts outbound-privacy and redact on sys.path)

import json
import tempfile
import unittest
from pathlib import Path

import outbound_privacy as op

FIX = Path(__file__).resolve().parent / "fixtures"
POLICY = FIX / "policy.json"
EMAIL = "alice.synthetic@example.test"


def load(spec, sends=True):
    return op.load(spec, sends=sends, base_dir=FIX, who="mode live")


class Load(unittest.TestCase):
    def test_sending_without_spec_refused(self):
        with self.assertRaises(op.PrivacyConfigError) as cm:
            load(None)
        message = str(cm.exception)
        self.assertTrue(message.startswith('mode live sends prompts to a provider, but "privacy" is not set.'),
                        message)
        self.assertIn("(fail closed)", message)

    def test_opt_out_passes_text_through(self):
        gate = load({"policy": None, "approval_ref": "D-7"})
        self.assertEqual(gate.redact_text(f"mail {EMAIL}"), f"mail {EMAIL}")
        self.assertFalse(gate.changes(f"mail {EMAIL}"))
        self.assertEqual(gate.approval_ref, "D-7")
        self.assertEqual(gate.profile(), "opt-out (D-7)")

    def test_blank_approval_ref_refused(self):
        for spec in ({"policy": None, "approval_ref": "  "}, {"policy": str(POLICY), "approval_ref": "  "}):
            with self.subTest(spec=spec), self.assertRaises(op.PrivacyConfigError) as cm:
                load(spec)
            self.assertIn("privacy.approval_ref must name the decision", str(cm.exception))

    def test_policy_redacts_synthetic_email(self):
        gate = load({"policy": "policy.json", "approval_ref": "D-1"})    # relative to base_dir
        self.assertEqual(gate.redact_text(f"mail {EMAIL} today"), "mail [EMAIL] today")
        self.assertTrue(gate.changes(f"mail {EMAIL}"))
        self.assertFalse(gate.changes("nothing personal here"))
        self.assertEqual(gate.profile(), f"policy outbound-privacy-test.1 {gate.policy.sha256}")

    def test_redaction_spans_place_each_replacement_on_the_text(self):
        gate = load({"policy": "policy.json", "approval_ref": "D-1"})
        text = f"mail {EMAIL} today"
        self.assertEqual(gate.redaction_spans(text), [(5, 5 + len(EMAIL), "[EMAIL]")])
        self.assertEqual(load({"policy": None, "approval_ref": "D-7"}).redaction_spans(text), [])

    def test_redaction_spans_are_ordered_disjoint_and_rebuild_redact_text(self):
        """The contract llm-eval's `retained` relies on: spans in order, non-overlapping, each placed on the
        text it was given, and replaying them over that text gives exactly redact_text."""
        gate = load({"policy": "policy.json", "approval_ref": "D-1"})
        text = (f"{EMAIL},{EMAIL} card 4111111111111111 4111-1111-1111-1111 "
                f"https://u:p@h.example.test/{EMAIL} +44 20 7946 0958 {EMAIL}")
        spans = gate.redaction_spans(text)
        self.assertGreaterEqual(len(spans), 6)
        out, pos = [], 0
        for start, end, replacement in spans:
            self.assertLessEqual(pos, start)
            self.assertLess(start, end)
            self.assertNotEqual(text[start:end], replacement)
            out += [text[pos:start], replacement]
            pos = end
        self.assertEqual("".join(out) + text[pos:], gate.redact_text(text))

    @unittest.expectedFailure
    def test_hmac_policy_without_a_key_is_refused_at_load(self):
        """Gap: a policy whose llm rule is hmac loads, because load checks the rules on empty text only, and
        the gate raises RedactError on the first value it redacts, since redact's default profile names no
        key. Wanted: refused when the gate is loaded, naming the missing key. Open: the Gate has no way to
        name a key yet."""
        doc = json.loads(POLICY.read_text(encoding="utf-8"))
        doc["classes"]["person_identifier"]["rules"] = {"llm": "hmac"}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "hmac-policy.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            with self.assertRaises(op.PrivacyConfigError) as cm:
                load({"policy": str(path), "approval_ref": "D-1"})
        self.assertIn("key", str(cm.exception))

    def test_unknown_key_refused(self):
        for spec in ({"policy": None, "approval_ref": "D-1", "polcy": "x"}, {"approval_ref": "D-1"}, "off"):
            with self.subTest(spec=spec), self.assertRaises(op.PrivacyConfigError) as cm:
                load(spec)
            self.assertIn('privacy must be {"policy": <path or null>, "approval_ref": "<decision id>"}',
                          str(cm.exception))

    def test_mock_needs_nothing(self):
        self.assertIsNone(load(None, sends=False))


if __name__ == "__main__":
    unittest.main()
