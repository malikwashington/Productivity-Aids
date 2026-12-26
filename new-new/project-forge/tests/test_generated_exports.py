"""Every recipe's generated project resolves what its tools load: registered exports exist on disk."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_forge as base  # noqa: E402

RECIPES = sorted(p.stem for p in (HERE.parent / "recipes").glob("*.json"))


def generate(root, recipe):
    project = Path(root) / ("p-" + recipe)
    rc, out, err = base.run("new", "--recipe", recipe, "--name", "demo-app", "--out", project, "--apply")
    assert rc == 0, (recipe, err, out)
    return project


class GeneratedExports(unittest.TestCase):
    def test_every_registered_export_is_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            for recipe in RECIPES:
                project = generate(tmp, recipe)
                reg = json.loads((project / "registry.json").read_text(encoding="utf-8"))
                for name, entry in reg["modules"].items():
                    folder = project / entry["path"]
                    for key, rel in entry.get("exports", {}).items():
                        self.assertTrue((folder / rel).is_file(), f"{recipe}: {name} export {key} -> {folder / rel}")

    def test_every_dependency_declared_export_is_registered(self):
        # a module the kit registry says exports files must keep them in the generated registry when a
        # tool of the project depends on it by export
        kit = json.loads(base.KIT_REGISTRY.read_text(encoding="utf-8"))["modules"]
        with tempfile.TemporaryDirectory() as tmp:
            for recipe in RECIPES:
                project = generate(tmp, recipe)
                reg = json.loads((project / "registry.json").read_text(encoding="utf-8"))["modules"]
                for name, entry in reg.items():
                    for dep in entry.get("depends_on", []):
                        if kit[dep].get("exports"):
                            self.assertTrue(reg[dep].get("exports"), f"{recipe}: {name} depends on {dep}, exports lost")

    def test_pin_check_in_generated_api_python_scans_dockerfile(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = generate(tmp, "api-python")
            cfg_path = project / "supply-chain-check.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["pin_check"]["ignore_paths"].remove("^Dockerfile$")
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
            p = subprocess.run([sys.executable, "-B", "tools/supply-chain/pin_check.py", "--root", ".",
                                "--config", "supply-chain-check.json"], cwd=str(project),
                               capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            self.assertIn(p.returncode, (0, 1), p.stderr)
            self.assertIn("Dockerfile:", p.stdout)
            self.assertIn("docker-from-unpinned", p.stdout)


if __name__ == "__main__":
    unittest.main()
