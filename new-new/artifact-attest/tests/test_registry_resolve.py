"""The SBOM is found by registry name: a scratch tree puts supply-chain-check somewhere else, or nowhere."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MOD = Path(__file__).resolve().parent.parent
REAL_ROOT = next(p for p in MOD.parents if (p / "registry.json").is_file())
REAL = json.loads((REAL_ROOT / "registry.json").read_text(encoding="utf-8"))["modules"]
NAME = "artifact-attest"


def relocated(tmp, siblings):
    modules = {}
    skip = shutil.ignore_patterns("__pycache__", "tests")
    for place, name in [("near", NAME)] + [("far", s) for s in siblings]:
        shutil.copytree(REAL_ROOT / REAL[name]["path"], tmp / place / name, ignore=skip)
        modules[name] = {"path": "%s/%s" % (place, name), "exports": REAL[name].get("exports", {}),
                         "depends_on": [], "optional_depends_on": []}
    (tmp / "registry.json").write_text(json.dumps({"version": 1, "modules": modules}), encoding="utf-8")
    return tmp / "near" / NAME


class RegistryResolveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.src = self.tmp / "src"
        self.src.mkdir()
        (self.src / "requirements.txt").write_text("requests==2.32.3\n", encoding="utf-8")

    def build(self, near):
        env = dict(os.environ, SOURCE_DATE_EPOCH="1700000000")
        return subprocess.run([sys.executable, "-B", str(near / "attest.py"), "build", "--src", str(self.src),
                               "--out", str(self.tmp / "dist" / "a.tar.gz")], capture_output=True, text=True, env=env)

    def test_the_sbom_is_built_by_the_relocated_supply_chain_check(self):
        near = relocated(self.tmp, ["supply-chain-check"])
        p = self.build(near)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        bom = json.loads((self.tmp / "dist" / "sbom.cdx.json").read_text(encoding="utf-8"))
        self.assertEqual([c["purl"] for c in bom["components"]], ["pkg:pypi/requests@2.32.3"])

    def test_without_supply_chain_check_the_build_is_exit_2(self):
        near = relocated(self.tmp, [])
        p = self.build(near)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("supply-chain-check", p.stderr)


if __name__ == "__main__":
    unittest.main()
