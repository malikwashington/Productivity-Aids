import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import _kitpath  # noqa: E402
from _kitpath import resolve  # noqa: E402


class ResolveTests(unittest.TestCase):
    def setUp(self):
        _kitpath._NOTED.clear()
        _kitpath._NOTED_MISSING.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "group" / "redact" / "src" / "deep").mkdir(parents=True)
        (self.root / "group" / "redact" / "redact.py").write_text("", encoding="utf-8")
        registry = {"version": 1, "modules": {"redact": {
            "path": "group/redact", "exports": {"main": "redact.py", "gone": "nope.py"},
            "depends_on": [], "optional_depends_on": []}}}
        (self.root / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
        self.start = self.root / "group" / "redact" / "src" / "deep"

    def test_resolves_module_and_export_from_nested_start(self):
        self.assertEqual(resolve("redact", start=self.start), self.root / "group" / "redact")
        self.assertEqual(resolve("redact", "main", start=self.start),
                         self.root / "group" / "redact" / "redact.py")

    def test_unknown_name_raises_lookup_error(self):
        with self.assertRaises(LookupError):
            resolve("nope", start=self.start)

    def test_missing_export_raises_lookup_error(self):
        with self.assertRaises(LookupError):
            resolve("redact", "absent", start=self.start)
        with self.assertRaises(LookupError):
            resolve("redact", "gone", start=self.start)

    def test_optional_missing_warns_once_and_returns_none(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = resolve("nope", start=self.start, optional=True, fallback="using plain text")
        self.assertIsNone(result)
        lines = err.getvalue().splitlines()
        self.assertEqual(lines, ["note: optional module 'nope' not found (unknown module 'nope'); "
                                 "using plain text"])

    def test_optional_note_is_printed_once_per_name(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            resolve("nope", start=self.start, optional=True, fallback="x")
            resolve("nope", "main", start=self.start, optional=True, fallback="x")
            resolve("other", start=self.start, optional=True, fallback="y")
        lines = err.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("'nope'", lines[0])
        self.assertIn("'other'", lines[1])

    def test_missing_module_folder_raises_lookup_error(self):
        registry = json.loads((self.root / "registry.json").read_text(encoding="utf-8"))
        registry["modules"]["ghost"] = {"path": "group/ghost", "exports": {},
                                        "depends_on": [], "optional_depends_on": []}
        (self.root / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
        with self.assertRaises(LookupError) as ctx:
            resolve("ghost", start=self.start)
        self.assertIn("folder is missing", str(ctx.exception))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(resolve("ghost", start=self.start, optional=True, fallback="skipped"))
        self.assertIn("folder is missing", err.getvalue())

    def test_optional_note_names_each_reason(self):
        reasons = {}
        with tempfile.TemporaryDirectory() as other:
            for label, name, export, start in (
                    ("no registry", "redact", None, Path(other)),
                    ("has no export", "redact", "absent", self.start),
                    ("is missing", "redact", "gone", self.start)):
                _kitpath._NOTED_MISSING.clear()
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    resolve(name, export, start=start, optional=True, fallback="f")
                reasons[label] = err.getvalue()
        for label, text in reasons.items():
            self.assertIn(label, text)

    def test_no_registry_above_start_raises(self):
        with tempfile.TemporaryDirectory() as other:
            with self.assertRaises(LookupError):
                resolve("redact", start=Path(other))

    def test_alias_resolves_with_deprecation_note(self):
        registry = json.loads((self.root / "registry.json").read_text(encoding="utf-8"))
        registry["aliases"] = {"old-redact": "redact"}
        (self.root / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            first = resolve("old-redact", start=self.start)
            second = resolve("old-redact", "main", start=self.start)
        self.assertEqual(first, self.root / "group" / "redact")
        self.assertEqual(second, self.root / "group" / "redact" / "redact.py")
        self.assertEqual(err.getvalue().splitlines(),
                         ["note: 'old-redact' is a deprecated name for 'redact'"])


if __name__ == "__main__":
    unittest.main()
