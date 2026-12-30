"""The workflow ci_matrix.py writes from the committed ci-profiles.json passes pipeline-lint.

Here and not in the registry module's tests because it joins two modules (registry, pipeline-lint)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import resolve  # noqa: E402

REGISTRY_MODULE = resolve("registry", start=HERE)
LINT = resolve("pipeline-lint", start=HERE) / "pipeline_lint.py"
sys.path.insert(0, str(REGISTRY_MODULE))
import ci_matrix  # noqa: E402


class GeneratedWorkflowLintTest(unittest.TestCase):
    def test_rendered_workflow_has_no_pipeline_lint_finding(self):
        doc = ci_matrix.check_all.load_profiles(REGISTRY_MODULE / "ci-profiles.json")
        with tempfile.TemporaryDirectory() as tmp:
            workflow = Path(tmp) / "ci.yml"
            workflow.write_text(ci_matrix.render(doc), encoding="utf-8")
            out = subprocess.run([sys.executable, "-B", str(LINT), "--format", "json", "--kind", "github-actions",
                                  str(workflow)], capture_output=True, text=True)
        findings = json.loads(out.stdout or "[]")
        self.assertEqual(findings, [], out.stdout + out.stderr)
        self.assertEqual(out.returncode, 0, out.stderr)


if __name__ == "__main__":
    unittest.main()
