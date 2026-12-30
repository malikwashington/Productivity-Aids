"""One actions/checkout pin across the kit: every workflow, template, exporter string and test
that shows a pin carries the same `<40-hex sha> # vX.Y.Z`, and the lint config allows the owners
those workflows use. Fixtures that are deliberately bad, dirty or clean are skipped."""
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from _kitpath import _find_registry, resolve  # noqa: E402

REGISTRY = _find_registry(HERE)
ROOT = REGISTRY.parent
PL_EXAMPLE = resolve("pipeline-lint", start=HERE) / "pipeline-lint.example.json"
SKIP_PATHS = ("/tests/fixtures/bad/", "/tests/fixtures/dirty/", "/tests/fixtures/clean/")
SKIP_PARTS = {"__pycache__", ".git", "node_modules"}
# The ref and, when a comment follows on the line, the whitespace and comment, so a double space
# or a missing comment shows up as a distinct (and failing) value.
PIN = re.compile(r"actions/checkout@([0-9A-Za-z._-]+)((?: +# *[0-9A-Za-z._-]+)?)")


def scan_roots():
    modules = json.loads(REGISTRY.read_text(encoding="utf-8"))["modules"]
    roots = {ROOT / m["path"] for m in modules.values()}
    roots.add(resolve("devtools", start=HERE) / "templates")
    return sorted(roots)


def collect_checkout_refs():
    refs = []
    for root in scan_roots():
        for p in sorted(root.rglob("*")):
            posix = p.as_posix()
            if not p.is_file() or SKIP_PARTS & set(p.parts) or any(s in posix for s in SKIP_PATHS):
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            refs += [m.group(1) + m.group(2) for m in PIN.finditer(text)]
    return refs


class ActionPinTests(unittest.TestCase):
    def test_one_checkout_pin(self):
        refs = collect_checkout_refs()
        self.assertTrue(refs)
        self.assertEqual(len(set(refs)), 1, sorted(set(refs)))
        self.assertRegex(refs[0], r"^[0-9a-f]{40} # v\d+\.\d+\.\d+$")

    def test_astral_sh_is_allowed(self):
        self.assertIn("astral-sh", json.loads(PL_EXAMPLE.read_text(encoding="utf-8"))["allowed_owners"])

    def test_forge_lint_config_matches_the_example(self):
        forge = resolve("project-forge", start=HERE) / "templates" / "common" / "forge-pipeline-lint.json"
        self.assertEqual(json.loads(forge.read_text(encoding="utf-8"))["allowed_owners"],
                         json.loads(PL_EXAMPLE.read_text(encoding="utf-8"))["allowed_owners"])


if __name__ == "__main__":
    unittest.main()
