import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from path_lint import lint, main  # noqa: E402


def mod(path):
    return {"path": path, "exports": {}, "depends_on": [], "optional_depends_on": []}


class PathLintTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.registry = {"version": 1, "modules": {
            "alpha": mod("group/alpha"), "redact": mod("group/redact"),
            "outer": mod("outer"), "inner": mod("outer/kit/inner")}}
        for p in ("group/alpha", "group/redact", "outer/kit/inner", "docs"):
            (self.root / p).mkdir(parents=True)

    def write(self, rel, text):
        f = self.root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")

    def reasons(self, rel, text):
        self.write(rel, text)
        return [f for f in lint(self.root, self.registry) if f.path == rel]

    def test_string_path_into_another_module_is_flagged(self):
        found = self.reasons("group/alpha/a.py", 'p = "../../Gates and Hooks/x.py"\n')  # path-lint: allow fixture text under test
        self.assertTrue(found)
        self.assertEqual(found[0].line, 1)
        found = self.reasons("group/alpha/b.py", 'p = KIT / "redact"\n')  # path-lint: allow fixture text under test
        self.assertEqual(len(found), 1)

    def test_climb_out_via_dotdot_is_flagged_but_inside_is_not(self):
        self.assertTrue(self.reasons("group/alpha/sub/c.py", 'p = "../../redact/r.py"\n'))
        self.assertFalse(self.reasons("group/alpha/sub/d.py", 'p = "../data/x.json"\n'))

    def test_path_inside_own_module_is_allowed(self):
        text = 'a = HERE / "templates"\nb = HERE.parent / "tests"\n'
        self.assertEqual(self.reasons("group/alpha/e.py", text), [])

    def test_top_level_folder_name_is_flagged(self):
        self.assertTrue(self.reasons("group/alpha/f.py", 'p = ROOT / "docs" / "x.md"\n'))  # path-lint: allow fixture text under test

    def test_old_layout_name_is_flagged(self):
        for name in ("Gates and Hooks", "Lineage/", "Reports/", "Utilities/", "Investigation Tools"):  # path-lint: allow fixture text under test
            self.assertTrue(self.reasons("group/alpha/g.sh", "echo %s\n" % name), name)

    def test_templates_folder_is_skipped(self):
        self.assertEqual(self.reasons("group/alpha/templates/x/t.py", 'p = ROOT / "redact"\n'), [])  # path-lint: allow fixture text under test
        self.assertTrue(self.reasons("group/alpha/tmpl/t.py", 'p = ROOT / "redact"\n'))  # path-lint: allow fixture text under test

    def test_nested_module_belongs_to_deepest_owner(self):
        self.assertTrue(self.reasons("outer/o.py", 'q = "../outer/kit/inner/y"\n'))
        self.assertEqual(self.reasons("outer/kit/inner/i.py", 'p = "../inner/x.py"\n'), [])

    def test_skips_other_extensions_kitpath_and_unowned_files(self):
        self.assertEqual(self.reasons("group/alpha/h.md", "Gates and Hooks\n"), [])  # path-lint: allow fixture text under test
        self.assertEqual(self.reasons("group/alpha/_kitpath.py", "x = 'Gates and Hooks'\n"), [])  # path-lint: allow fixture text under test
        self.assertEqual(self.reasons("docs/z.py", "x = 'Gates and Hooks'\n"), [])  # path-lint: allow fixture text under test

    def test_allow_marker_with_reason_suppresses(self):
        text = "x = 'Utilities/'  # path-lint: allow quoted on purpose\n"
        self.assertEqual(self.reasons("group/alpha/m.py", text), [])
        text = "x = 'Utilities/'  // path-lint: allow quoted on purpose\n"
        self.assertEqual(self.reasons("group/alpha/m.js", text), [])

    def test_allow_marker_without_reason_is_flagged(self):
        found = self.reasons("group/alpha/n.py", "x = 1  # path-lint: allow\n")
        self.assertEqual([f.reason for f in found], ["allow marker needs a reason"])

    def test_cli_exit_codes(self):
        (self.root / "registry.json").write_text(json.dumps(self.registry), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(main(["--root", str(self.root)]), 0)
            self.write("group/alpha/a.py", "x = 'Utilities/'\n")  # path-lint: allow fixture text under test
            self.assertEqual(main(["--root", str(self.root)]), 1)
            self.assertEqual(main(["--root", str(self.root / "missing")]), 2)
        self.assertIn("group/alpha/a.py:1", out.getvalue())


if __name__ == "__main__":
    unittest.main()
