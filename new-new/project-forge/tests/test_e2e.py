"""The 60-second proof as a test: real toolkit, real generated repos, real CI runs, real probes. Offline.

api-python (full): forge new --apply --run-post -> ci.py --stage test -> service on an ephemeral port
                   -> generated smoke probes -> forge verify clean, inside FORGE_E2E_BUDGET_S (60).
data-pipeline, agent-tool-mcp (light): forge new --apply -> ci.py --stage lint --stage test -> verify.

About a minute in total. Skip with FORGE_SKIP_E2E=1 (for example in the toolkit's own fast loop).
"""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import demo  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
