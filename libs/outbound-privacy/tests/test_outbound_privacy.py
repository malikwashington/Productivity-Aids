import _libpath  # noqa: F401  (puts outbound-privacy and redact on sys.path)

import os
import sys
import tempfile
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
        with mock.patch("importlib.machinery.SourceFileLoader.get_data", side_effect=PermissionError("denied")):
            with self.assertRaises(op.PrivacyConfigError) as cm:
                op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=lambda name, export: real)
        self.assertIn("cannot read module file", str(cm.exception))

    def test_the_resolver_decides_where_redact_comes_from(self):
        def no_redact(name, export):
            raise LookupError("unknown module 'redact'")
        with self.assertRaisesRegex(LookupError, "unknown module 'redact'"):
            op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=no_redact)

    def test_validation_runs_on_every_load(self):
        real = op.resolve("redact", "redact", start=op.HERE)
        load(self.SPEC)
        is_file = Path.is_file
        with mock.patch.object(Path, "is_file", lambda p: False if p == real else is_file(p)):
            with self.assertRaisesRegex(op.PrivacyConfigError, "module file not found"):
                load(self.SPEC)
        with mock.patch("os.access", return_value=False):
            with self.assertRaisesRegex(op.PrivacyConfigError, "cannot read module file"):
                load(self.SPEC)

    def test_a_redact_that_fails_at_import_is_refused_and_not_cached(self):
        load(self.SPEC)
        before = sys.modules["outbound_privacy_redact"]
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "redact.py"
            for body, error in (("def broken(:\n", "SyntaxError"), ("raise RuntimeError('boom')\n", "boom")):
                bad.write_text(body, encoding="utf-8")
                with self.subTest(error=error), self.assertRaisesRegex(op.PrivacyConfigError, error):
                    op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=lambda n, e: bad)
                self.assertIs(sys.modules["outbound_privacy_redact"], before, "half-built module left behind")
            bad.write_text("class PolicyError(Exception): pass\nclass RedactError(Exception): pass\n"
                           "def load_policy(path): return 'P'\n"
                           "def redact_for(text, policy, destination): return text.upper(), {}\n",
                           encoding="utf-8")
            gate = op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=lambda n, e: bad)
            self.assertEqual(gate.redact_text("ok"), "OK")                      # repaired, loaded

    def test_one_gate_class(self):
        self.assertIs(type(load(self.SPEC)), type(load(self.SPEC)))

    STUB = ("from pathlib import Path\n"
            "if not (Path(__file__).parent / 'dependency').exists():\n"
            "    raise LookupError(\"unknown module 'dependency'\")\n"
            "class PolicyError(Exception): pass\nclass RedactError(Exception): pass\n"
            "def load_policy(path): return 'P'\n"
            "def redact_for(text, policy, destination): return text.upper(), {}\n")

    def stub(self, folder, name="redact.py"):
        (folder / name).write_text(self.STUB, encoding="utf-8")
        (folder / "dependency").write_text("", encoding="utf-8")
        return folder / name

    def load_from(self, path):
        return op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live", resolver=lambda n, e: path)

    def test_redact_is_executed_on_every_load(self):
        """What redact checks while it is imported (its own dependencies) is checked by every load."""
        with tempfile.TemporaryDirectory() as d:
            redact = self.stub(Path(d))
            first = self.load_from(redact)
            self.assertIsNot(self.load_from(redact)._redact, first._redact)
            (Path(d) / "dependency").unlink()
            with self.assertRaisesRegex(LookupError, "unknown module 'dependency'"):
                self.load_from(redact)
            redact.write_text("def load_policy(path): raise RuntimeError('changed')\n"
                              "class PolicyError(Exception): pass\nclass RedactError(Exception): pass\n",
                              encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "changed"):      # the file as it is now, not a kept import
                self.load_from(redact)

    def test_a_lookup_error_while_redact_imports_is_passed_on(self):
        with tempfile.TemporaryDirectory() as d:
            redact = self.stub(Path(d))
            (Path(d) / "dependency").unlink()
            with self.assertRaises(LookupError) as cm:
                self.load_from(redact)
            self.assertNotIsInstance(cm.exception, op.PrivacyConfigError)
            self.assertEqual(cm.exception.args, ("unknown module 'dependency'",))

    def test_a_symlinked_export_loads_under_its_registered_name(self):
        """redact.py -> redact.v1: the loader is chosen for the registered name, not the link's target."""
        with tempfile.TemporaryDirectory() as d:
            self.stub(Path(d), "redact.v1")
            link = Path(d) / "redact.py"
            try:
                os.symlink("redact.v1", link)
            except (OSError, NotImplementedError) as e:
                self.skipTest(f"no symlinks here: {e}")
            gate = self.load_from(link)
            self.assertEqual(gate.redact_text("ok"), "OK")
            self.assertEqual(gate._redact.__file__, str(link))

    def test_an_export_without_a_py_suffix_is_loaded_as_source(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.load_from(self.stub(Path(d), "redact.v1")).redact_text("ok"), "OK")


if __name__ == "__main__":
    unittest.main()
