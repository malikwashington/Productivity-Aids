"""Every template's ci.json is a config ci-entrypoint accepts.

It lives here, not in ci-entrypoint's suite, because the templates are this module's files and the
path lint keeps a module's tests from naming another module's folders. ci.py is found by module
name through the registry."""
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402


class TemplateCiConfigs(unittest.TestCase):
    def test_every_template_ci_json_validates(self):
        ci_py = resolve("ci-entrypoint", start=HERE) / "ci.py"
        configs = sorted((HERE / "templates").glob("*/ci.json"))
        self.assertGreaterEqual(len(configs), 6)
        for cfg in configs:
            r = subprocess.run([sys.executable, "-B", str(ci_py), "--config", str(cfg), "--list"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
            self.assertEqual(r.returncode, 0, (cfg.parent.name, r.stderr))
            self.assertIn("stages:", r.stdout, cfg.parent.name)


if __name__ == "__main__":
    unittest.main()
