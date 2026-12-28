"""forge closure: a module's dependencies are copied into the generated project and registered there."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_forge as base  # noqa: E402

forge = base.forge


def entry(path, deps=(), optional=()):
    return {"path": path, "exports": {}, "depends_on": list(deps), "optional_depends_on": list(optional)}


class Closure(unittest.TestCase):
    def test_closure_is_transitive_and_sorted(self):
        reg = {"version": 1, "modules": {"a": entry("x/a", ["b"]), "b": entry("x/b", ["c"]), "c": entry("x/c")}}
        self.assertEqual(forge.closure(reg, ["a"]), ["a", "b", "c"])

    def test_optional_edges_count(self):
        reg = {"version": 1, "modules": {"a": entry("x/a", [], ["z"]), "z": entry("x/z")}}
        self.assertEqual(forge.closure(reg, ["a"]), ["a", "z"])

    def test_unknown_name_raises(self):
        reg = {"version": 1, "modules": {"a": entry("x/a")}}
        with self.assertRaises(LookupError):
            forge.closure(reg, ["zz"])

    def test_dependency_cycle_terminates_with_both(self):
        reg = {"version": 1, "modules": {"llm-client": entry("x/c", [], ["llm-audit"]),
                                         "llm-audit": entry("x/u", [], ["llm-client"])}}
        self.assertEqual(forge.closure(reg, ["llm-client"]), ["llm-audit", "llm-client"])

    def test_real_registry_cycle(self):
        reg = json.loads(base.KIT_REGISTRY.read_text(encoding="utf-8"))
        self.assertEqual(forge.closure(reg, ["llm-client"]).count("llm-audit"), 1)


class Generated(base.ForgeTestCase):
    def setUp(self):
        super().setUp()
        kitpath = base.KITPATH.read_text(encoding="utf-8")
        base.write(self.kit / "tool" / "tool.py",
                   "from pathlib import Path\nfrom _kitpath import resolve\n"
                   "lib = resolve('lib', start=Path(__file__))\n"
                   "assert (lib / 'lib.txt').read_text().strip() == 'hi', lib\n")
        base.write(self.kit / "tool" / "_kitpath.py", kitpath)
        base.write(self.kit / "tool" / "module.json", json.dumps({
            "name": "tool", "version": "0.1.0", "category": "foundation", "purpose": "t", "stacks": ["any"],
            "forge": True, "contributes": [{"from": "tool.py", "to": "tools/tool/tool.py"}]}))
        base.write(self.kit / "lib" / "lib.txt", "hi\n")
        base.write(self.kit / "lib" / "tests" / "test_lib.py", "x = 1\n")
        base.write(self.kit / "lib" / "module.json", json.dumps({"name": "lib"}))   # not a forge module

    def registry(self):
        reg = super().registry()
        data = json.loads(reg.read_text(encoding="utf-8"))
        data["modules"]["tool"]["depends_on"] = ["lib"]
        data["modules"]["lib"] = entry("kit/lib")
        data["modules"]["lib"]["exports"] = {"data": "lib.txt"}
        reg.write_text(json.dumps(data), encoding="utf-8")
        return reg

    def test_generated_project_resolves_a_dependency(self):
        self.write_recipe(["tool"])
        rc, _, err = self.new()
        self.assertEqual(rc, 0, err)
        p = self.tmp / "proj"
        done = subprocess.run([sys.executable, "-B", str(p / "tools" / "tool" / "tool.py")],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        reg = json.loads((p / "registry.json").read_text(encoding="utf-8"))["modules"]
        self.assertEqual(reg["lib"]["path"], "tools/lib")
        self.assertEqual(reg["lib"]["exports"], {"data": "lib.txt"})
        self.assertEqual(reg["tool"]["depends_on"], ["lib"])

    def test_dependency_is_copied_whole_except_tests(self):
        self.write_recipe(["tool"])
        self.assertEqual(self.new()[0], 0)
        lib = self.tmp / "proj" / "tools" / "lib"
        self.assertTrue((lib / "lib.txt").is_file())
        self.assertTrue((lib / "module.json").is_file())
        self.assertFalse((lib / "tests").exists())


if __name__ == "__main__":
    unittest.main()
