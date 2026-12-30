import _libpath  # noqa: F401  (puts outbound-privacy and redact on sys.path)

import json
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

    def test_a_bytecode_export_loads(self):
        """Audit d844713, row 9: at 15a6e0f a redact export compiled to .pyc loaded with Python's
        bytecode loader; it loads again."""
        import py_compile
        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / "redact.py"
            source.write_text("class PolicyError(Exception): pass\nclass RedactError(Exception): pass\n"
                              "def load_policy(path): return 'P'\n"
                              "def redact_for(text, policy, destination): return text.upper(), {}\n",
                              encoding="utf-8")
            compiled = Path(d) / "redact.pyc"
            py_compile.compile(str(source), cfile=str(compiled), doraise=True)
            gate = op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live",
                           resolver=lambda name, export: compiled)
            self.assertEqual(gate.redact_text("ok"), "OK")
        load(self.SPEC)                 # the real redact holds the name again for later tests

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


class PolicyValue(unittest.TestCase):
    """The rules for `privacy.policy` itself; the review of the first commit found none tested here."""

    def refused(self, spec, base=FIX):
        with self.assertRaises(op.PrivacyConfigError) as cm:
            op.load(spec, sends=True, base_dir=base, who="mode live")
        return str(cm.exception)

    def test_a_policy_that_is_not_a_non_empty_string_is_refused(self):
        for value in (5, [], True, {}, ""):
            with self.subTest(value=value):
                self.assertEqual(self.refused({"policy": value, "approval_ref": "D-1"}),
                                 f"privacy.policy must be a policy file path or null, got {value!r}")

    def test_a_policy_file_that_cannot_be_used_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "not-json.json").write_text("{", encoding="utf-8")
            (base / "not-an-object.json").write_text("[]", encoding="utf-8")
            (base / "not-utf8.json").write_bytes(b"\xff\xfe\x00")
            (base / "folder.json").mkdir()
            for name in ("not-json.json", "not-an-object.json", "not-utf8.json", "folder.json", "missing.json"):
                with self.subTest(policy=name):
                    self.assertTrue(self.refused({"policy": name, "approval_ref": "D-1"}, base)
                                    .startswith("privacy.policy: "))

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "needs a file its owner cannot read")
    def test_an_unreadable_policy_file_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            policy = Path(d) / "policy.json"
            policy.write_text(POLICY.read_text(encoding="utf-8"), encoding="utf-8")
            os.chmod(policy, 0)
            try:
                message = self.refused({"policy": "policy.json", "approval_ref": "D-1"}, Path(d))
            finally:
                os.chmod(policy, 0o600)
            self.assertTrue(message.startswith("privacy.policy: cannot read policy"), message)

    def test_a_policy_without_a_rule_for_a_detected_class_is_refused(self):
        import json
        policy = {"version": "1", "classes": {}}
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "policy.json").write_text(json.dumps(policy), encoding="utf-8")
            self.assertTrue(self.refused({"policy": "policy.json", "approval_ref": "D-1"}, Path(d))
                            .startswith("privacy.policy: "))


class Rulings(unittest.TestCase):
    """Behaviour a review questioned and a ruling kept. Each test says which, and why."""
    SPEC = {"policy": str(POLICY), "approval_ref": "D-1"}

    def test_redact_counts_is_the_one_redaction_path(self):
        """Ruled after the first adversarial pass (its F3): `redact_counts` stays, because audit
        metadata needs the per-label counts, and `redact_text` and `changes` go through it."""
        gate = load(self.SPEC)
        self.assertEqual(gate.redact_counts(f"mail {EMAIL}"), ("mail [EMAIL]", {"EMAIL": 1}))
        with mock.patch.object(op.Gate, "redact_counts", return_value=("REWRITTEN", {})) as counts:
            self.assertEqual(gate.redact_text("a"), "REWRITTEN")
            self.assertTrue(gate.changes("b"))
        self.assertEqual([c.args for c in counts.call_args_list], [("a",), ("b",)])
        self.assertEqual(load({"policy": None, "approval_ref": "D-1"}).redact_counts(EMAIL), (EMAIL, {}))

    def test_a_gate_reads_like_the_dict_it_replaced_for_two_keys_only(self):
        """`gate["policy"]` and `gate["approval_ref"]` are kept (first review, minor) so that llm-client's
        existing tests pass unchanged; a gate is not a dict otherwise, and `_redact` is not reachable."""
        gate = load(self.SPEC)
        self.assertIs(gate["policy"], gate.policy)
        self.assertEqual(gate["approval_ref"], "D-1")
        for key in ("redact", "_redact", "profile", 0):
            with self.subTest(key=key), self.assertRaises(KeyError):
                gate[key]

    def test_each_gate_keeps_the_redact_it_was_loaded_with(self):
        """One name, `sys.modules["outbound_privacy_redact"]`, is shared by every redact file and holds the
        latest load (re-reviews of rounds 1 and 3, minor): as at 15a6e0f, where it was
        `llm_client_redact`. A gate does not read that name, so an earlier gate is unaffected."""
        stub = ("class PolicyError(Exception): pass\nclass RedactError(Exception): pass\n"
                "def load_policy(path): return 'P'\n"
                "def redact_for(text, policy, destination): return text + %r, {}\n")
        with tempfile.TemporaryDirectory() as d:
            gates = []
            for mark in ("-one", "-two"):
                (Path(d) / mark).mkdir()
                path = Path(d) / mark / "redact.py"
                path.write_text(stub % mark, encoding="utf-8")
                gates.append(op.load(self.SPEC, sends=True, base_dir=FIX, who="mode live",
                                     resolver=lambda name, export, path=path: path))
            self.assertIs(sys.modules[op.REDACT_MODULE], gates[1]._redact)
            self.assertEqual([g.redact_text("x") for g in gates], ["x-one", "x-two"])
        load(self.SPEC)                 # the real redact holds the name again for later tests

    def test_an_opt_out_gate_pickles_and_copies(self):
        """Audit d844713, row 7: at 15a6e0f the opt-out decision (then a dict) pickled and deep-copied,
        so the gate no longer refuses it. A policy gate holds the redact module and cannot be pickled,
        as the dict holding it could not."""
        import copy
        import pickle
        gate = load({"policy": None, "approval_ref": "D-1"})
        for send in (lambda g: pickle.loads(pickle.dumps(g)), copy.copy, copy.deepcopy):
            self.assertEqual(send(gate), gate)
        with self.assertRaises(TypeError):
            pickle.dumps(load(self.SPEC))

    def test_source_sha256_is_this_files_content(self):
        """Round 4: a caller that finds the lib already imported compares this with the file's bytes."""
        import hashlib
        self.assertEqual(op.SOURCE_SHA256, hashlib.sha256(Path(op.__file__).read_bytes()).hexdigest())


class OpenGaps(unittest.TestCase):
    @unittest.expectedFailure
    def test_the_lib_uses_its_own_copy_of_kitpath(self):
        """Open: the lib imports `_kitpath` by bare name, so it gets whichever copy the process imported
        first (round-4 concern 2). It is the kit-wide bootstrap pattern, the copies are held identical by
        a drift check, and it only matters for `load` without a resolver; left for a kit-wide change."""
        import importlib.util
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "another-kit").mkdir()
            theirs = Path(d) / "another-kit" / "_kitpath.py"
            theirs.write_text("def resolve(name, export=None, *, start, **kw):\n    return None\n", encoding="utf-8")
            other_spec = importlib.util.spec_from_file_location("_kitpath", str(theirs))
            other = importlib.util.module_from_spec(other_spec)
            other_spec.loader.exec_module(other)          # another kit's copy, imported first
            spec = importlib.util.spec_from_file_location("outbound_privacy_second_copy", op.__file__)
            copy = importlib.util.module_from_spec(spec)
            with mock.patch.dict(sys.modules, {"_kitpath": other, spec.name: copy}):
                spec.loader.exec_module(copy)
            used = Path(copy.resolve.__code__.co_filename)
        self.assertEqual((used.parent.name, used.name), (op.HERE.name, "_kitpath.py"),
                         "the lib resolves through another kit's _kitpath")


if __name__ == "__main__":
    unittest.main()
