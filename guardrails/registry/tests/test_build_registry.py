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


if __name__ == "__main__":
    unittest.main()
