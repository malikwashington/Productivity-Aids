"""The devtools lookup in xlkit/tests/__init__.py, exercised in a subprocess.

Each scenario builds a small temporary tree (a registry, a stub `pkg.tests`
package that is a byte copy of the real tests/__init__.py, stub `devtools`
packages) and imports `pkg.tests` and then `devtools.testkit` in a fresh
interpreter. Nothing here reads the repo's own registry.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_INIT = Path(__file__).with_name("__init__.py")

_SCRIPT = """
import sys
sys.path[:0] = {front}
sys.path.extend({back})
import pkg.tests
import devtools.testkit
print(devtools.testkit.__file__)
"""


def _stub_devtools(folder):
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text("", encoding="utf-8")
    (folder / "testkit.py").write_text("", encoding="utf-8")


class DevtoolsLookupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        data = self.root / "data"
        self.data = data
        (data / "pkg" / "tests").mkdir(parents=True)
        (data / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (data / "pkg" / "tests" / "__init__.py").write_bytes(_INIT.read_bytes())

    def _register(self, path):
        registry = {"modules": {"devtools": {"path": path}}}
        (self.root / "registry.json").write_text(json.dumps(registry), encoding="utf-8")

    def _run(self, front, back=()):
        code = _SCRIPT.format(
            front=[str(p) for p in front], back=[str(p) for p in back]
        )
        return subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=str(self.root), capture_output=True, text=True,
        )

    def test_registered_real_folder_is_found(self):
        _stub_devtools(self.root / "testing" / "devtools")
        self._register("testing/devtools")
        result = self._run([self.data])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(), str(self.root / "testing/devtools/testkit.py")
        )

    def test_registered_parent_wins_over_stray_package_earlier_on_path(self):
        # F1: the registered parent is on sys.path, but behind a folder
        # holding an incomplete `devtools` (no testkit).
        stray = self.data / "devtools"
        stray.mkdir()
        (stray / "__init__.py").write_text("", encoding="utf-8")
        _stub_devtools(self.root / "testing" / "devtools")
        self._register("testing/devtools")
        result = self._run([self.data], back=[self.root / "testing"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(), str(self.root / "testing/devtools/testkit.py")
        )

    def test_symlinked_registered_path_puts_its_own_parent_on_the_path(self):
        # F2: testing/devtools is a link into vendor/; the folder added to
        # sys.path must be testing/, not vendor/.
        _stub_devtools(self.root / "vendor" / "devtools-1.0")
        (self.root / "testing").mkdir()
        (self.root / "testing" / "devtools").symlink_to(
            "../vendor/devtools-1.0", target_is_directory=True
        )
        self._register("testing/devtools")
        result = self._run([self.data])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(), str(self.root / "testing/devtools/testkit.py")
        )

    def test_self_referencing_symlink_does_not_break_the_import(self):
        # F3: the registered path loops back on itself; a working devtools
        # is reachable anyway. Importing the tests package must not raise.
        (self.root / "testing").mkdir()
        (self.root / "testing" / "devtools").symlink_to(
            "devtools", target_is_directory=True
        )
        _stub_devtools(self.data / "devtools")
        self._register("testing/devtools")
        result = self._run([self.data])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(), str(self.data / "devtools/testkit.py")
        )


if __name__ == "__main__":
    unittest.main()
