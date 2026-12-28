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

    def test_every_module_in_the_generated_registry_keeps_all_its_exports(self):
        # the stricter rule (R14): for every module the generated registry lists, and every module it depends
        # on, transitively, the generated export keys equal the kit's. A recipe that ships a module partially
        # must list the file behind each export, or a tool that resolves it by export would exit 2.
        kit = json.loads(base.KIT_REGISTRY.read_text(encoding="utf-8"))["modules"]
        with tempfile.TemporaryDirectory() as tmp:
            for recipe in RECIPES:
                project = generate(tmp, recipe)
                reg = json.loads((project / "registry.json").read_text(encoding="utf-8"))["modules"]
                for name in reg:
                    seen, todo = set(), [name]
                    while todo:
                        n = todo.pop()
                        if n in seen:
                            continue
                        seen.add(n)
                        self.assertIn(n, reg, f"{recipe}: {name} depends on {n}, which the project does not ship")
                        todo += reg[n].get("depends_on", [])
                for name in sorted(reg):
                    self.assertEqual(sorted(reg[name].get("exports", {})), sorted(kit[name].get("exports", {})),
                                     f"{recipe}: {name} exports differ from the kit's")

    def test_rag_app_scans_with_the_owner_and_its_baseline(self):
        # one pattern set: the project's scanner is secrets-scan's own file, the forge template copy is gone,
        # and the baseline still lets the project's own hook pass over the vendored redact.py
        kit = json.loads(base.KIT_REGISTRY.read_text(encoding="utf-8"))["modules"]["secrets-scan"]
        owner = base.KIT_REGISTRY.parent / kit["path"] / kit["exports"]["secrets_scan"]
        self.assertFalse((HERE.parent / "templates" / "common" / "githooks" / "secrets_scan.py").exists())
        with tempfile.TemporaryDirectory() as tmp:
            project = generate(tmp, "rag-app")
            self.assertEqual((project / ".githooks" / "secrets_scan.py").read_bytes(), owner.read_bytes())
            git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
            subprocess.run(git + ["init", "-q"], cwd=str(project), check=True)
            subprocess.run(git + ["add", "-A"], cwd=str(project), check=True, capture_output=True)
            hook = [sys.executable, "-B", ".githooks/hook_runner.py", "--all-files", "--branch", "main"]
            ok = subprocess.run(hook, cwd=str(project), capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            (project / ".githooks" / "secrets-baseline.json").write_text('{"allow": []}', encoding="utf-8")
            subprocess.run(git + ["add", "-A"], cwd=str(project), check=True, capture_output=True)
            bad = subprocess.run(hook, cwd=str(project), capture_output=True, text=True)
            self.assertEqual(bad.returncode, 1, bad.stdout)
            self.assertIn("tools/redact/redact.py", bad.stdout)

    def test_the_post_run_scan_uses_the_secrets_scan_owner(self):
        # github_pat and a 20-char gh token are patterns only the owner has (the old forge list lacked them)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.txt").write_text("t = " + "github" + "_pat_" + "A" * 30 + "\nok = 1\n", encoding="utf-8")
            Path(tmp, "b.txt").write_text("nothing here\n", encoding="utf-8")
            hits = base.forge.builtin_secrets_scan(Path(tmp))
            self.assertEqual(len(hits), 1, hits)
            self.assertTrue(hits[0].startswith("a.txt:1:"), hits)
            self.assertFalse(hasattr(base.forge, "SECRET_PATTERNS"))

    def test_a_missing_secrets_scan_is_a_forge_error(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(base.forge, "resolve", side_effect=LookupError("unknown module 'secrets-scan'")):
                with self.assertRaises(base.forge.ForgeError) as cm:
                    base.forge.builtin_secrets_scan(Path(tmp))
        self.assertIn("secrets-scan", str(cm.exception))

    def test_a_project_that_adds_artifact_attest_builds_with_the_sbom_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = generate(tmp, "api-python")
            rc, out, err = base.run("add", "artifact-attest", "--project", project, "--var", "project_name=demo-app", "--apply")
            self.assertEqual(rc, 0, err + out)
            reg = json.loads((project / "registry.json").read_text(encoding="utf-8"))["modules"]
            self.assertEqual(sorted(reg["supply-chain-check"]["exports"]), ["sbom"])
            (project / "requirements.txt").write_text("requests==2.32.3\n", encoding="utf-8")
            p = subprocess.run([sys.executable, "-B", "tools/artifact-attest/attest.py", "build", "--src", ".",
                                "--out", "dist/demo.tar.gz"], cwd=str(project), capture_output=True, text=True,
                               env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "SOURCE_DATE_EPOCH": "1700000000"})
            self.assertEqual(p.returncode, 0, p.stderr)
            bom = json.loads((project / "dist" / "sbom.cdx.json").read_text(encoding="utf-8"))
            self.assertEqual(bom["metadata"]["tools"][0]["name"], "supply-chain-check/sbom.py")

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
