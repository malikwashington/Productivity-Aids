import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import build_registry  # noqa: E402
import move_module  # noqa: E402


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   cwd=str(root), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = move_module.main(list(args))
    return code, out.getvalue(), err.getvalue()


class MoveModuleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for rel, name in (("alpha", "alpha"), ("beta", "beta")):
            (self.root / rel).mkdir()
            (self.root / rel / "module.json").write_text(json.dumps({"name": name}), encoding="utf-8")
            (self.root / rel / "tool.py").write_text("x = 1\n", encoding="utf-8")
        (self.root / "group").mkdir()
        (self.root / "group" / "keep.txt").write_text("k\n", encoding="utf-8")
        build_registry.write(self.root)
        git(self.root, "init", "-q")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")

    def registry(self):
        return json.loads((self.root / "registry.json").read_text(encoding="utf-8"))

    def test_move_updates_registry_only(self):
        before = self.registry()
        code, out, err = run_cli("--root", str(self.root), "alpha", "--to", "group", "--apply")
        self.assertEqual(code, 0, out + err)
        after = self.registry()
        self.assertTrue((self.root / "group" / "alpha" / "tool.py").is_file())
        self.assertFalse((self.root / "alpha").exists())
        self.assertEqual(after["modules"]["alpha"]["path"], "group/alpha")
        after["modules"]["alpha"]["path"] = before["modules"]["alpha"]["path"]
        self.assertEqual(after, before)

    def test_rename_keeps_old_name_as_alias(self):
        code, out, err = run_cli("--root", str(self.root), "alpha", "--rename", "gamma", "--apply")
        self.assertEqual(code, 0, out + err)
        manifest = json.loads((self.root / "alpha" / "module.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "gamma")
        self.assertEqual(manifest["aliases"], ["alpha"])
        reg = self.registry()
        self.assertIn("gamma", reg["modules"])
        self.assertNotIn("alpha", reg["modules"])
        self.assertEqual(reg["aliases"], {"alpha": "gamma"})

    def test_leftover_text_reference_is_reported(self):
        (self.root / "beta" / "README.md").write_text("see alpha/tool.py for details\n", encoding="utf-8")
        code, out, err = run_cli("--root", str(self.root), "alpha", "--to", "group", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("beta/README.md", out)

    def test_registry_json_is_not_searched(self):
        code, out, err = run_cli("--root", str(self.root), "alpha", "--to", "group", "--apply")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("text: registry.json", out)

    def test_preview_changes_nothing(self):
        (self.root / "beta" / "README.md").write_text("alpha/tool.py\n", encoding="utf-8")
        snapshot = sorted((p.relative_to(self.root).as_posix(), p.read_bytes())
                          for p in self.root.rglob("*") if p.is_file() and ".git" not in p.parts)
        for args in (("alpha", "--to", "group"), ("alpha", "--rename", "gamma")):
            code, out, err = run_cli("--root", str(self.root), *args)
            self.assertEqual(code, 0, out + err)
            self.assertIn("preview", out)
        after = sorted((p.relative_to(self.root).as_posix(), p.read_bytes())
                       for p in self.root.rglob("*") if p.is_file() and ".git" not in p.parts)
        self.assertEqual(snapshot, after)

    def snapshot(self):
        return sorted((p.relative_to(self.root).as_posix(), p.read_bytes())
                      for p in self.root.rglob("*") if p.is_file() and ".git" not in p.parts)

    def test_rename_with_dependents_keeps_them_resolving(self):
        (self.root / "beta" / "module.json").write_text(
            json.dumps({"name": "beta", "depends_on": ["alpha"]}), encoding="utf-8")
        build_registry.write(self.root)
        code, out, err = run_cli("--root", str(self.root), "alpha", "--rename", "gamma", "--apply")
        self.assertIn("note: module 'beta' depends on deprecated name 'alpha'; use 'gamma'", err)
        self.assertEqual(self.registry()["modules"]["beta"]["depends_on"], ["gamma"])
        self.assertEqual(code, 1)  # the text search lists beta/module.json for step 4
        self.assertIn("beta/module.json", out)

    def test_plan_refuses_before_writing_when_build_would_fail(self):
        (self.root / "beta" / "module.json").write_text(
            json.dumps({"name": "beta", "aliases": ["gamma"]}), encoding="utf-8")
        build_registry.write(self.root)
        before = self.snapshot()
        code, out, err = run_cli("--root", str(self.root), "alpha", "--rename", "gamma", "--apply")
        self.assertEqual(code, 2)
        self.assertEqual(before, self.snapshot())

    def test_bad_input_exits_2(self):
        self.assertEqual(run_cli("--root", str(self.root), "nope", "--to", "group")[0], 2)
        self.assertEqual(run_cli("--root", str(self.root), "alpha", "--rename", "beta")[0], 2)
        self.assertEqual(run_cli("--root", str(self.root), "alpha", "--to", "..")[0], 2)
        self.assertEqual(run_cli("--root", str(self.root), "alpha", "--to", "alpha/sub")[0], 2)
        self.assertEqual(run_cli("--root", str(self.root), "alpha", "--as", "x")[0], 2)
        self.assertEqual(run_cli("--root", str(self.root), "alpha", "--to", "group", "--as", "a/b")[0], 2)
        self.assertEqual(run_cli("--root", str(self.root), "alpha", "--to", "group", "--as", "..")[0], 2)
        self.assertEqual(run_cli("--root", str(self.root), "alpha", "--rename", "g", "--as", "x")[0], 2)

    def test_move_as_gives_the_folder_a_new_name(self):
        code, out, err = run_cli("--root", str(self.root), "alpha", "--to", "group", "--as", "alpha-tool",
                                 "--apply")
        self.assertEqual(code, 0, out + err)
        self.assertTrue((self.root / "group" / "alpha-tool" / "tool.py").is_file())
        self.assertEqual(self.registry()["modules"]["alpha"]["path"], "group/alpha-tool")

    def test_move_as_within_the_same_parent(self):
        code, out, err = run_cli("--root", str(self.root), "alpha", "--to", ".", "--as", "alpha2", "--apply")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.registry()["modules"]["alpha"]["path"], "alpha2")

    def test_missing_destination_is_created_on_apply_only(self):
        before = self.snapshot()
        code, out, err = run_cli("--root", str(self.root), "alpha", "--to", "new/deeper")
        self.assertEqual(code, 0, out + err)
        self.assertIn("new/deeper/alpha", out)
        self.assertFalse((self.root / "new").exists())
        self.assertEqual(before, self.snapshot())
        code, out, err = run_cli("--root", str(self.root), "alpha", "--to", "new/deeper", "--apply")
        self.assertEqual(code, 0, out + err)
        self.assertTrue((self.root / "new" / "deeper" / "alpha" / "tool.py").is_file())
        self.assertEqual(self.registry()["modules"]["alpha"]["path"], "new/deeper/alpha")

    def test_relative_reference_in_config_is_reported(self):
        (self.root / "beta" / "beta.example.json").write_text(
            '{"pre_send": "../alpha/tool.py:scrub"}\n', encoding="utf-8")
        (self.root / "beta" / "ci.yml").write_text("run: python ../../x/../alpha/tool.py\n", encoding="utf-8")
        (self.root / "beta" / "code.py").write_text("P = '../alpha/tool.py'\n", encoding="utf-8")
        code, out, err = run_cli("--root", str(self.root), "alpha", "--to", "group")
        self.assertIn("would still mention: beta/beta.example.json:1", out)
        self.assertIn("would still mention: beta/ci.yml:1", out)
        self.assertNotIn("beta/code.py", out)  # .py files are the path lint's job
        code, out, err = run_cli("--root", str(self.root), "alpha", "--to", "group", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("text: beta/beta.example.json:1", out)


if __name__ == "__main__":
    unittest.main()
