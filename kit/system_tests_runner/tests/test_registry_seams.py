"""Seams resolve modules through registry.json: a module the registry lacks is an error, never a
skip, and forge lists registered modules wherever they sit in the tree."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import _find_registry, resolve  # noqa: E402

FORGE = resolve("project-forge", start=HERE) / "forge.py"
REGISTRY = _find_registry(HERE)


def run(*argv, cwd=None):
    return subprocess.run([sys.executable, "-B", *map(str, argv)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120, cwd=cwd)


class RegistrySeams(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="seam-registry-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_missing_required_module_fails_not_skips(self):
        tests = self.tmp / "new-new" / "_integration" / "tests"
        tests.mkdir(parents=True)
        shutil.copy(HERE.parent / "_kitpath.py", tests.parent / "_kitpath.py")
        seam = tests / "test_seam_redact_segregation.py"
        shutil.copy(HERE / seam.name, seam)
        data = json.loads(REGISTRY.read_text(encoding="utf-8"))
        del data["modules"]["redact"]
        (self.tmp / "registry.json").write_text(json.dumps(data), encoding="utf-8")
        r = run("-m", "unittest", "discover", "-s", tests, "-p", seam.name, cwd=self.tmp)
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn("LookupError", out)
        self.assertNotIn("skipped", out)

    def test_forge_lists_modules_at_any_depth(self):
        folder = self.tmp / "tools" / "data" / "x"
        folder.mkdir(parents=True)
        manifest = {"name": "x", "version": "1.0.0", "category": "foundation", "purpose": "deep module",
                    "stacks": ["any"], "contributes": [], "forge": True}
        (folder / "module.json").write_text(json.dumps(manifest), encoding="utf-8")
        entry = {"path": "tools/data/x", "exports": {}, "depends_on": [], "optional_depends_on": []}
        reg = self.tmp / "registry.json"
        reg.write_text(json.dumps({"version": 1, "modules": {"x": entry}}), encoding="utf-8")
        r = run(FORGE, "--registry", reg, "list")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"(?m)^\s+x\s+1\.0\.0\s")

    def fake_registry(self, manifest):
        folder = self.tmp / "tools" / "y"
        folder.mkdir(parents=True)
        (folder / "module.json").write_text(json.dumps(manifest), encoding="utf-8")
        entry = {"path": "tools/y", "exports": {}, "depends_on": [], "optional_depends_on": []}
        reg = self.tmp / "registry.json"
        reg.write_text(json.dumps({"version": 1, "modules": {"y": entry}}), encoding="utf-8")
        return reg

    def test_marked_manifest_missing_contributes_and_stacks_is_bad(self):
        reg = self.fake_registry({"name": "y", "version": "1.0.0", "category": "foundation",
                                  "purpose": "p", "forge": True})
        r = run(FORGE, "--registry", reg, "list")
        self.assertIn("invalid module.json (1)", r.stdout)
        self.assertIn("y: contributes: required list", r.stdout)

    def test_forge_keys_without_marker_is_bad(self):
        reg = self.fake_registry({"name": "y", "version": "1.0.0", "category": "foundation",
                                  "purpose": "p", "stacks": ["any"], "contributes": []})
        r = run(FORGE, "--registry", reg, "list")
        self.assertIn("invalid module.json (1)", r.stdout)
        self.assertIn("no forge marker", r.stdout)

    def test_run_all_with_no_marked_module_exits_2(self):
        integ = self.tmp / "new-new" / "_integration"
        integ.mkdir(parents=True)
        for name in ("run_all.py", "_kitpath.py"):
            shutil.copy(HERE.parent / name, integ / name)
        self.fake_registry({"name": "y", "version": "1.0.0"})
        r = run(integ / "run_all.py", "--no-integration", "--no-drift", "--no-write")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('"forge": true', r.stderr)


if __name__ == "__main__":
    unittest.main()
