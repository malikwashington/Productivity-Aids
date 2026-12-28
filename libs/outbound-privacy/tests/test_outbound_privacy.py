import _libpath  # noqa: F401  (puts outbound-privacy and redact on sys.path)

import sys
import unittest
from unittest import mock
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

    def test_unknown_key_refused(self):
        for spec in ({"policy": None, "approval_ref": "D-1", "polcy": "x"}, {"approval_ref": "D-1"}, "off"):
            with self.subTest(spec=spec), self.assertRaises(op.PrivacyConfigError) as cm:
                load(spec)
            self.assertIn('privacy must be {"policy": <path or null>, "approval_ref": "<decision id>"}',
                          str(cm.exception))

    def test_mock_needs_nothing(self):
        self.assertIsNone(load(None, sends=False))


class RedactModule(unittest.TestCase):
    """redact is found through `resolver`; what it names must be a readable module file."""
    SPEC = {"policy": str(POLICY), "approval_ref": "D-1"}

    def test_resolver_keyword_is_used(self):
        names = []
        real = op.resolve

        def spy(name, export):
            names.append(name)
            return real(name, export, start=op.HERE)
        gate = op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=spy)
        self.assertEqual(names, ["redact"])
        self.assertTrue(gate.changes(EMAIL))

    def test_a_folder_is_refused(self):
        with self.assertRaises(op.PrivacyConfigError) as cm:
            op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=lambda name, export: FIX)
        self.assertIn("module file not found", str(cm.exception))

    def test_a_missing_file_is_refused(self):
        missing = FIX / "no-such-redact.py"
        with self.assertRaises(op.PrivacyConfigError) as cm:
            op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=lambda name, export: missing)
        self.assertIn("module file not found", str(cm.exception))

    def test_an_unreadable_file_is_refused(self):
        real = op.resolve("redact", "redact", start=op.HERE)
        with mock.patch.dict(op._REDACT, clear=True), \
                mock.patch("importlib.machinery.SourceFileLoader.get_data", side_effect=PermissionError("denied")):
            with self.assertRaises(op.PrivacyConfigError) as cm:
                op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=lambda name, export: real)
        self.assertIn("cannot read module file", str(cm.exception))

    def test_the_resolver_decides_where_redact_comes_from(self):
        def no_redact(name, export):
            raise LookupError("unknown module 'redact'")
        with self.assertRaisesRegex(LookupError, "unknown module 'redact'"):
            op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=no_redact)

    def test_validation_runs_on_every_load(self):
        real = op.resolve("redact", "redact", start=op.HERE).resolve()
        load(self.SPEC)                                   # imported and cached
        is_file = Path.is_file
        with mock.patch.object(Path, "is_file", lambda p: False if p == real else is_file(p)):
            with self.assertRaisesRegex(op.PrivacyConfigError, "module file not found"):
                load(self.SPEC)
        with mock.patch("os.access", return_value=False):
            with self.assertRaisesRegex(op.PrivacyConfigError, "cannot read module file"):
                load(self.SPEC)

    def test_a_redact_that_fails_at_import_is_refused_and_not_cached(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "redact.py"
            for body, error in (("def broken(:\n", "SyntaxError"), ("raise RuntimeError('boom')\n", "boom")):
                bad.write_text(body, encoding="utf-8")
                with self.subTest(error=error), self.assertRaisesRegex(op.PrivacyConfigError, error):
                    op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=lambda n, e: bad)
                self.assertFalse("outbound_privacy_redact" in sys.modules, "half-built module left behind")
            bad.write_text("class PolicyError(Exception): pass\nclass RedactError(Exception): pass\n"
                           "def load_policy(path): return 'P'\n"
                           "def redact_for(text, policy, destination): return text.upper(), {}\n",
                           encoding="utf-8")
            gate = op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=lambda n, e: bad)
            self.assertEqual(gate.redact_text("ok"), "OK")                      # repaired, loaded

    def test_one_gate_class_and_redact_loaded_once(self):
        a = load(self.SPEC)
        b = load(self.SPEC)
        self.assertIs(type(a), type(b))
        self.assertIs(a._redact, b._redact)


if __name__ == "__main__":
    unittest.main()
