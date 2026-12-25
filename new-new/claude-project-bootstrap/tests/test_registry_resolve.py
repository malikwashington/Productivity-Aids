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
REAL_ROOT = MOD.parents[1]
REAL = json.loads((REAL_ROOT / "registry.json").read_text(encoding="utf-8"))["modules"]
NAME = 'claude-project-bootstrap'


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

    def test_default_kit_is_the_claude_hooks_kit(self):
        near = relocated(self.tmp, ["claude-hooks"])
        cpb = load(near, "claude_project_bootstrap.py", "cpb_reloc")
        kit = cpb.default_kit()
        self.assertTrue((kit / "settings.example.json").is_file(), kit)
        self.assertEqual(kit.parent.parent.name, "far")


if __name__ == "__main__":
    unittest.main()
