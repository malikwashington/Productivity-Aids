import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import build_registry  # noqa: E402
from build_registry import RegistryError, build, main, render, write  # noqa: E402

REPO_ROOT = HERE.parents[2]


def manifest(root, rel, **fields):
    folder = Path(root) / rel
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "module.json").write_text(json.dumps(fields), encoding="utf-8")
    return folder


def run_cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class BuildRegistryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_reproduces_committed_registry(self):
        committed = (REPO_ROOT / "registry.json").read_bytes()
        self.assertEqual(render(build(REPO_ROOT)).encode("utf-8"), committed)

    def test_lists_every_manifest_recursively(self):
        manifest(self.root, "a", name="a")
        manifest(self.root, "x/y/z", name="deep")
        mods = build(self.root)["modules"]
        self.assertEqual(mods["a"]["path"], "a")
        self.assertEqual(mods["deep"]["path"], "x/y/z")

    def test_duplicate_name_is_rejected_with_both_paths(self):
        manifest(self.root, "one", name="notify")
        manifest(self.root, "two/inner", name="notify")
        with self.assertRaises(RegistryError) as ctx:
            build(self.root)
        self.assertIn("one", str(ctx.exception))
        self.assertIn("two/inner", str(ctx.exception))
        code, _, _ = run_cli("--root", str(self.root), "--check")
        self.assertEqual(code, 2)

    def test_export_to_missing_file_is_rejected(self):
        manifest(self.root, "m", name="m", exports={"cli": "nope.py"})
        with self.assertRaises(RegistryError):
            build(self.root)

    def test_export_escaping_its_module_folder_is_rejected(self):
        (self.root / "outside.py").write_text("")
        for target in ("../outside.py", str(self.root / "outside.py")):
            manifest(self.root, "m", name="m", exports={"cli": target})
            with self.assertRaises(RegistryError) as ctx:
                build(self.root)
            self.assertIn("outside", str(ctx.exception))
            code, _, err = run_cli("--root", str(self.root), "--check")
            self.assertEqual(code, 2)
            self.assertIn("escapes", err)

    def test_unknown_dependency_is_rejected(self):
        manifest(self.root, "m", name="m", depends_on=["ghost"])
        with self.assertRaises(RegistryError):
            build(self.root)
        manifest(self.root, "n", name="n", optional_depends_on=["ghost"])
        with self.assertRaises(RegistryError):
            build(self.root)

    def test_output_is_byte_stable(self):
        folder = manifest(self.root, "m", name="m", exports={"b": "b.py", "a": "a.py"},
                          depends_on=["z", "y"])
        (folder / "a.py").write_text("")
        (folder / "b.py").write_text("")
        manifest(self.root, "y", name="y")
        manifest(self.root, "z", name="z")
        self.assertEqual(render(build(self.root)), render(build(self.root)))
        self.assertEqual(build(self.root)["modules"]["m"]["depends_on"], ["y", "z"])

    def test_check_mode_reports_stale_registry(self):
        manifest(self.root, "a", name="a")
        self.assertTrue(write(self.root))
        self.assertFalse(write(self.root))
        self.assertEqual(run_cli("--root", str(self.root), "--check")[0], 0)
        manifest(self.root, "b", name="fresh")
        code, out, _ = run_cli("--root", str(self.root), "--check")
        self.assertEqual(code, 1)
        self.assertIn("added: fresh", out)

    def test_ignored_folders_are_skipped(self):
        manifest(self.root, "keep", name="keep")
        for skipped in ("out", ".git", "node_modules", "__pycache__", "a/out"):
            manifest(self.root, skipped, name="hidden-" + skipped.replace("/", "-"))
        manifest(self.root, "ign", name="ign")
        (self.root / "ign" / ".registry-ignore").write_text("")
        manifest(self.root, "ign/child", name="ign-child")
        self.assertEqual(sorted(build(self.root)["modules"]), ["keep"])


class AliasTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_alias_is_listed_at_top_level(self):
        manifest(self.root, "a", name="new-a", aliases=["old-a"])
        manifest(self.root, "b", name="b")
        reg = build(self.root)
        self.assertEqual(reg["aliases"], {"old-a": "new-a"})
        self.assertNotIn("aliases", build_registry.build(self.root)["modules"]["new-a"])

    def test_dependency_on_alias_resolves_to_target_with_note(self):
        manifest(self.root, "a", name="new-a", aliases=["old-a"])
        manifest(self.root, "b", name="b", depends_on=["old-a"], optional_depends_on=["new-a"])
        code, _, err = run_cli("--root", str(self.root), "--write")
        self.assertEqual(code, 0)
        self.assertIn("note: module 'b' depends on deprecated name 'old-a'; use 'new-a'", err)
        mod = build(self.root)["modules"]["b"]
        self.assertEqual(mod["depends_on"], ["new-a"])

    def test_no_aliases_key_when_none(self):
        manifest(self.root, "b", name="b")
        self.assertNotIn("aliases", build(self.root))

    def test_alias_colliding_with_a_name_is_rejected(self):
        manifest(self.root, "a", name="a", aliases=["b"])
        manifest(self.root, "b", name="b")
        with self.assertRaises(RegistryError):
            build(self.root)
        manifest(self.root, "c", name="c", aliases=["x"])
        manifest(self.root, "d", name="d", aliases=["x"])
        (self.root / "a" / "module.json").write_text('{"name": "a"}', encoding="utf-8")
        code, _, err = run_cli("--root", str(self.root), "--check")
        self.assertEqual(code, 2)
        self.assertIn("alias", err)


if __name__ == "__main__":
    unittest.main()
