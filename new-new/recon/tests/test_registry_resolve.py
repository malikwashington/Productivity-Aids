"""A sibling module is found by registry name, not by sitting in the next folder over.

Each test copies this module and its siblings into a scratch tree whose registry.json puts
them in different places, then checks the module used the sibling.
"""
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

MOD = Path(__file__).resolve().parent.parent
REAL_ROOT = next(p for p in MOD.parents if (p / "registry.json").is_file())  # the kit, wherever MOD sits
REAL = json.loads((REAL_ROOT / "registry.json").read_text(encoding="utf-8"))["modules"]
NAME = 'recon'


def relocated(tmp, siblings):
    """Copy this module to near/ and each sibling to far/; write a registry.json naming them."""
    modules = {}
    skip = shutil.ignore_patterns("__pycache__", "tests")
    for place, name in [("near", NAME)] + [("far", s) for s in siblings]:
        shutil.copytree(REAL_ROOT / REAL[name]["path"], tmp / place / name, ignore=skip)
        modules[name] = {"path": "%s/%s" % (place, name), "exports": REAL[name].get("exports", {}),
                         "depends_on": [], "optional_depends_on": []}
    (tmp / "registry.json").write_text(json.dumps({"version": 1, "modules": modules}), encoding="utf-8")
    return tmp / "near" / NAME


def load(folder, filename, alias):
    sys.path.insert(0, str(folder))
    try:
        spec = importlib.util.spec_from_file_location(alias, str(folder / filename))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[alias] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(folder))


class RegistryResolveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_guardrail_is_found_through_the_registry(self):
        near = relocated(self.tmp, ["sql-and-write-gates", "sql-text", "reference-compare", "rows", "ground-rules"])
        mod = load(near, "recon.py", "rc_reloc")
        path = mod.guardrail_path()
        self.assertEqual(path.name, "sql_guardrail.py")
        self.assertTrue(path.is_file(), path)

    def test_guardrail_is_used_when_sqlglot_is_present(self):
        try:
            import sqlglot  # noqa: F401
        except ImportError:
            self.skipTest("sqlglot not installed; the resolution test above covers the lookup")
        near = relocated(self.tmp, ["sql-and-write-gates", "sql-text", "reference-compare", "rows", "ground-rules"])
        mod = load(near, "recon.py", "rc_reloc2")
        self.assertEqual(mod.readonly_check("SELECT 1"), "sql_guardrail")


if __name__ == "__main__":
    unittest.main()
