"""A sibling module is found by registry name, not by sitting in the next folder over.

Each test copies this module and its siblings into a scratch tree whose registry.json puts
them in different places, then checks the module used the sibling.
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MOD = Path(__file__).resolve().parent.parent
REAL_ROOT = next(p for p in MOD.parents if (p / "registry.json").is_file())  # the kit, wherever MOD sits
REAL = json.loads((REAL_ROOT / "registry.json").read_text(encoding="utf-8"))["modules"]
NAME = 'git-hooks'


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

    def test_secrets_scanner_comes_from_secrets_scan(self):
        near = relocated(self.tmp, ["secrets-scan", "release-version"])
        hr = load(near, "hook_runner.py", "hr_reloc")
        label, _ = hr.secrets_scanner({})
        self.assertTrue(label.startswith("secrets-scan"), label)

    def test_commit_header_comes_from_release_version(self):
        near = relocated(self.tmp, ["secrets-scan", "release-version"])
        hr = load(near, "hook_runner.py", "hr_reloc_msg")
        self.assertTrue(Path(hr.release_module().__file__).resolve().is_relative_to(self.tmp.resolve() / "far"))

    def run_runner(self, near):
        repo = self.tmp / "repo"
        repo.mkdir()
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(git + ["init", "-q"], cwd=repo, check=True)
        (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(git + ["add", "a.py"], cwd=repo, check=True)
        return subprocess.run([sys.executable, "-B", str(near / "hook_runner.py"), "pre-commit"], cwd=repo,
                              capture_output=True, text=True)

    def test_missing_secrets_scan_is_exit_2(self):
        near = relocated(self.tmp, ["release-version"])
        p = self.run_runner(near)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("secrets-scan", p.stderr)

    def test_with_secrets_scan_registered_the_same_repo_is_clean(self):
        near = relocated(self.tmp, ["secrets-scan", "release-version"])
        p = self.run_runner(near)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
