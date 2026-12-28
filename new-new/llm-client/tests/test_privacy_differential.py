"""A second Client in a process is refused exactly as a first one would be.

Each case builds a scratch kit (copies of llm-client, outbound-privacy and redact under their own
registry), builds one Client in this process, breaks one thing the privacy decision depends on, and
builds a second. The reference is a first construction on the same broken kit in a new process.
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REAL_ROOT = next(p for p in HERE.parents if (p / "registry.json").is_file())
REAL = json.loads((REAL_ROOT / "registry.json").read_text(encoding="utf-8"))["modules"]
COPIED = {"llm-client": "near/llm-client", "outbound-privacy": "libs/outbound-privacy", "redact": "far/redact"}
SPECS = {
    "opt-out": {"policy": None, "approval_ref": "D-1"},
    "policy": {"policy": "policy.json", "approval_ref": "D-1"},        # relative to the config's folder
}
BROKEN = "def broken(:\n"

# One first construction, in a process that has loaded nothing: prints [exception type, message].
FIRST = r"""
import importlib.util, json, sys
folder, base, cfg = sys.argv[1:4]
sys.path.insert(0, folder)
spec = importlib.util.spec_from_file_location("lc_first", folder + "/llm_client.py")
lc = importlib.util.module_from_spec(spec)
sys.modules["lc_first"] = lc
spec.loader.exec_module(lc)
try:
    lc.Client(json.loads(cfg), base_dir=base)
    print(json.dumps(["ok", ""]))
except Exception as e:
    print(json.dumps([type(e).__name__, str(e)]))
"""


class Kit:
    """A scratch kit. `shape` is how its registry reaches the three copied modules."""

    def __init__(self, root: Path, shape: str):
        self.root = root
        skip = shutil.ignore_patterns("__pycache__", "tests")
        for name, place in COPIED.items():
            shutil.copytree(REAL_ROOT / REAL[name]["path"], root / place, ignore=skip)
        shutil.copy(HERE / "fixtures" / "llm-policy.json", root / "policy.json")
        self.client = root / COPIED["llm-client"]
        self.lib = root / COPIED["outbound-privacy"] / "outbound_privacy.py"
        self.redact = root / COPIED["redact"] / "redact.py"
        modules = {n: dict(m, path=str(REAL_ROOT / m["path"])) for n, m in REAL.items()}
        for name, place in COPIED.items():
            modules[name] = dict(modules[name], path=place)
        self.registries = [root / "registry.json"]
        self.write(self.registries[0], modules)
        if shape == "linked":           # each export is a link to a file with another suffix
            for export in (self.lib, self.redact):
                export.rename(export.with_suffix(".v1"))
                os.symlink(export.with_suffix(".v1").name, export)
        elif shape == "nearer":         # the client has a nearer registry of its own; redact sees the outer one
            up = os.pardir + "/"
            nearer = {n: dict(m, path=up + m["path"] if n in COPIED else m["path"]) for n, m in modules.items()}
            self.registries.append(root / "near" / "registry.json")
            self.write(self.registries[1], nearer)

    @staticmethod
    def write(registry: Path, modules: dict):
        registry.write_text(json.dumps({"version": 1, "modules": modules}), encoding="utf-8")

    def edit_registries(self, change):
        for registry in self.registries:
            modules = json.loads(registry.read_text(encoding="utf-8"))["modules"]
            change(modules)
            self.write(registry, modules)

    def load_client(self, alias: str):
        sys.path.insert(0, str(self.client))
        try:
            spec = importlib.util.spec_from_file_location(alias, str(self.client / "llm_client.py"))
            mod = importlib.util.module_from_spec(spec)
            sys.modules[alias] = mod
            spec.loader.exec_module(mod)
            return mod
        finally:
            sys.path.remove(str(self.client))


def to_folder(path: Path):
    path.unlink()
    path.mkdir()


def unregister(name):
    return lambda kit: kit.edit_registries(lambda modules: modules.pop(name))


def emptied(name):
    def change(kit):
        (kit.root / "empty").mkdir()
        kit.edit_registries(lambda modules: modules[name].update(path=str(kit.root / "empty")))
    return change


# name -> (what breaks, the specs it must make a construction fail for)
BREAKS = {
    "policy file is not JSON": (lambda kit: (kit.root / "policy.json").write_text("{", encoding="utf-8"), ["policy"]),
    "policy file is gone": (lambda kit: (kit.root / "policy.json").unlink(), ["policy"]),
    "redact export is gone": (lambda kit: kit.redact.unlink(), ["policy"]),
    "redact export is a folder": (lambda kit: to_folder(kit.redact), ["policy"]),
    "redact export has a syntax error": (lambda kit: kit.redact.write_text(BROKEN, encoding="utf-8"), ["policy"]),
    "redact export is unreadable": (lambda kit: os.chmod(kit.redact, 0), ["policy"]),
    "redact is unregistered": (unregister("redact"), ["policy"]),
    "a redact dependency is unregistered": (unregister("column-classify"), ["policy"]),
    "a redact dependency has no file": (emptied("column-classify"), ["policy"]),
    "another redact dependency has no folder": (
        lambda kit: kit.edit_registries(lambda m: m["data-classes"].update(path=str(kit.root / "nowhere"))),
        ["policy"]),
    "lib file is gone": (lambda kit: kit.lib.unlink(), ["policy", "opt-out"]),
    "lib file is a folder": (lambda kit: to_folder(kit.lib), ["policy", "opt-out"]),
    "lib file has a syntax error": (lambda kit: kit.lib.write_text(BROKEN, encoding="utf-8"), ["policy", "opt-out"]),
    "lib file is unreadable": (lambda kit: os.chmod(kit.lib, 0), ["policy", "opt-out"]),
    "lib is unregistered": (unregister("outbound-privacy"), ["policy", "opt-out"]),
}


def outcome(build):
    try:
        build()
        return ["ok", ""]
    except Exception as e:
        return [type(e).__name__, str(e)]


class SecondConstructionEqualsFirst(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        before = set(sys.modules)
        self.addCleanup(lambda: [sys.modules.pop(name) for name in set(sys.modules) - before])

    def first_in_a_new_process(self, kit, cfg):
        done = subprocess.run([sys.executable, "-B", "-c", FIRST, str(kit.client), str(kit.root), json.dumps(cfg)],
                              capture_output=True, text=True, timeout=120)
        return json.loads(done.stdout) if done.returncode == 0 else ["crashed", done.stderr[-2000:]]

    def test_every_break_fails_a_second_client_as_it_fails_a_first(self):
        """What this proves: nothing kept from the first construction (a cached module, a checked
        file) lets a second construction pass, or fail differently, where a first one in a new
        process would not; and that every break that matters to the spec ends in exit 2.
        What it does not prove: that either construction behaves as 15a6e0f did. Both sides run the
        same new code, so a rule that is wrong on every construction passes here. Parity with the
        old code is pinned by the unchanged test_llm_client.py and by the tests that state an old
        message or exit code (test_privacy_gate.py, test_privacy_gaps.py)."""
        cases = []
        for n, (shape, spec, name) in enumerate((shape, spec, name) for shape in ("plain", "linked", "nearer")
                                                for spec in SPECS for name in BREAKS):
            if "unreadable" in name and (not hasattr(os, "geteuid") or os.geteuid() == 0):
                continue
            kit = Kit(self.tmp / str(n), shape)
            lc = kit.load_client(f"lc_differential_{n}")
            cfg = {"mode": "live", "privacy": SPECS[spec]}
            build = lambda lc=lc, cfg=cfg, kit=kit: lc.Client(cfg, base_dir=kit.root)  # noqa: E731
            label = f"{shape} / {spec} / {name}"
            self.assertEqual(outcome(build), ["ok", ""], f"{label}: before the break")
            change, fails_for = BREAKS[name]
            change(kit)
            second = outcome(build)
            (kit.root / "c.json").write_text(json.dumps(cfg), encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                code = lc.main(["hash", "hi", "--config", str(kit.root / "c.json")])
            cases.append((label, kit, cfg, second, code, spec in fails_for))
        with ThreadPoolExecutor(max_workers=8) as pool:
            firsts = list(pool.map(lambda case: self.first_in_a_new_process(case[1], case[2]), cases))
        for (label, kit, cfg, second, code, must_fail), first in zip(cases, firsts):
            with self.subTest(case=label):
                self.assertEqual(second, first)
                if must_fail:
                    self.assertIn(second[0], ("ConfigError", "LookupError"))
                    self.assertEqual(code, 2)
                else:
                    self.assertEqual((second, code), (["ok", ""], 0))
        for _, kit, *_ in cases:        # so the scratch tree can be removed
            for path in (kit.lib, kit.redact):
                if path.is_file() and not os.access(path, os.R_OK):
                    os.chmod(path, 0o600)

    def test_a_mended_kit_builds_again(self):
        """Nothing about a failure is kept either: once the file is back, the next Client is built."""
        for n, part in enumerate(("lib", "redact")):
            with self.subTest(part=part):
                kit = Kit(self.tmp / f"mend{n}", "plain")
                lc = kit.load_client(f"lc_mended_{n}")
                build = lambda: lc.Client({"mode": "live", "privacy": SPECS["policy"]}, base_dir=kit.root)  # noqa: E731
                path = getattr(kit, part)
                good = path.read_text(encoding="utf-8")
                first = build().privacy
                path.write_text(BROKEN, encoding="utf-8")
                self.assertEqual(outcome(build)[0], "ConfigError")
                path.write_text(good, encoding="utf-8")
                again = build().privacy
                self.assertIs(type(again), type(first))             # the same file again: the same Gate class
                self.assertTrue(again.changes("card 4111111111111111"))


if __name__ == "__main__":
    unittest.main()
