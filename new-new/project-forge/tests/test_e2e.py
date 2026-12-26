"""The 60-second proof as a test: real toolkit, real generated repos, real CI runs, real probes. Offline.

api-python (full): forge new --apply --run-post -> ci.py --stage test -> service on an ephemeral port
                   -> generated smoke probes -> forge verify clean, inside FORGE_E2E_BUDGET_S (60).
data-pipeline, agent-tool-mcp (light): forge new --apply -> ci.py --stage lint --stage test -> verify.

About a minute in total. Skip with FORGE_SKIP_E2E=1 (for example in the toolkit's own fast loop).
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import demo  # noqa: E402
import forge  # noqa: E402

KIT_REGISTRY = forge.find_registry(HERE)

# Run inside a generated rag-app: print where each sibling was loaded from.
PROBE = """
import sys
sys.path.insert(0, 'tools/rag-lite')
sys.path.insert(0, 'tools/llm-eval')
import rag_lite, llm_eval
m = rag_lite._llm_module()
print(m.__file__ if m else None)
s = llm_eval.sibling('llm_client')
print(s.__file__ if s else None)
s = llm_eval.sibling('prompt_registry')
print(s.__file__ if s else None)
"""

BUDGET = float(os.environ.get("FORGE_E2E_BUDGET_S", "60"))


@unittest.skipIf(os.environ.get("FORGE_SKIP_E2E") == "1", "FORGE_SKIP_E2E=1")
class SixtySecondProof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="forge-e2e-"))
        cls.timings = {}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)
        for recipe, secs in cls.timings.items():
            print(f"\n  e2e {recipe}: {secs:.1f}s (budget {BUDGET:.0f}s)", end="")

    def prove(self, recipe, mode):
        r = demo.prove(recipe, mode, self.root)
        self.timings[recipe] = r["seconds"]
        failed = [s["step"] for s in r["steps"] if not s["ok"]]
        self.assertTrue(r["ok"], f"{recipe}: failed steps {failed}")
        self.assertLessEqual(r["seconds"], BUDGET, f"{recipe} took {r['seconds']}s")
        return r

    def test_api_python_full(self):
        r = self.prove("api-python", "full")
        steps = [s["step"] for s in r["steps"]]
        self.assertTrue(any("smoke probes" in s for s in steps))
        self.assertTrue(any("forge verify" in s for s in steps))
        project = Path(r["project"])
        for f in ("ci.py", "ci.json", "src/service.py", "src/config_loader.py", "project.json",
                  ".forge/manifest.json", ".github/workflows/ci.yml", "azure-pipelines.yml", "Dockerfile"):
            self.assertTrue((project / f).is_file(), f)

    def test_data_pipeline_light(self):
        self.prove("data-pipeline", "light")

    def test_agent_tool_mcp_light(self):
        self.prove("agent-tool-mcp", "light")


class GeneratedProjectSiblings(unittest.TestCase):
    """A generated project resolves its sibling modules through its own registry.json."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="forge-siblings-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def generate(self, out):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = forge.main(["--registry", str(KIT_REGISTRY), "new", "--recipe", "rag-app",
                             "--name", "demo-app", "--out", str(out), "--apply"])
        self.assertEqual(rc, 0, err.getvalue())

    def probe(self, project):
        done = subprocess.run([sys.executable, "-B", "-c", PROBE], cwd=str(project),
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return [Path(line).resolve() if line != "None" else None for line in done.stdout.split()], done.stderr

    def assert_uses_own_copies(self, project):
        (rag_llm, eval_llm, eval_prompt), err = self.probe(project)
        own = project.resolve() / "tools"
        self.assertEqual(rag_llm, own / "llm-client" / "llm_client.py")
        self.assertEqual(eval_llm, own / "llm-client" / "llm_client.py")
        self.assertEqual(eval_prompt, own / "prompt-registry" / "prompt_registry.py")
        self.assertNotIn("optional module", err)

    def test_rag_app_outside_the_repo_loads_its_own_siblings(self):
        self.assertIsNone(forge.find_registry(self.tmp))
        project = self.tmp / "demo-app"
        self.generate(project)
        self.assertTrue((project / "registry.json").is_file())
        self.assert_uses_own_copies(project)

    def test_rag_app_inside_a_kit_tree_does_not_use_the_kits_copies(self):
        kit = self.tmp / "kit"
        real = json.loads(KIT_REGISTRY.read_text(encoding="utf-8"))["modules"]
        for name in ("llm-client", "prompt-registry"):
            shutil.copytree(KIT_REGISTRY.parent / real[name]["path"], kit / real[name]["path"],
                            ignore=shutil.ignore_patterns("__pycache__", "tests"))
        shutil.copy(KIT_REGISTRY, kit / "registry.json")
        project = kit / "projects" / "demo-app"
        self.generate(project)
        self.assert_uses_own_copies(project)


if __name__ == "__main__":
    unittest.main()
