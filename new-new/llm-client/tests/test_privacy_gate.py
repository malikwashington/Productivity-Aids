"""Client.privacy is an outbound-privacy Gate: one Gate class per process, and a bad redact export is exit 2."""
import contextlib
import io
import json
import os
import pickle
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_client as lc  # noqa: E402

POLICY = HERE / "fixtures" / "llm-policy.json"
OPT_OUT = {"mode": "live", "privacy": {"policy": None, "approval_ref": "D-1"}}


class OneGateClass(unittest.TestCase):
    def test_every_client_holds_the_same_gate_class(self):
        a = lc.Client(OPT_OUT)
        b = lc.Client(OPT_OUT)
        self.assertIs(type(a.privacy), type(b.privacy))
        self.assertIs(type(a.privacy), sys.modules[type(a.privacy).__module__].Gate)

    def test_a_direct_import_of_the_same_file_is_the_same_gate_class(self):
        folder = str(lc.resolve("outbound-privacy", start=lc.HERE))
        with mock.patch.dict(sys.modules), mock.patch.dict(lc._FILE_LIBS, clear=True), \
                mock.patch.object(sys, "path", [folder] + sys.path):
            sys.modules.pop("outbound_privacy", None)
            import outbound_privacy as op
            a = lc.Client(OPT_OUT)
            self.assertIsInstance(a.privacy, op.Gate)
            self.assertIs(type(lc.Client(OPT_OUT).privacy), op.Gate)
            pickle.dumps(a)

    def test_an_opt_out_client_pickles_after_another_is_built(self):
        a = lc.Client(OPT_OUT)
        pickle.dumps(a)
        lc.Client(OPT_OUT)
        self.assertEqual(pickle.loads(pickle.dumps(a)).privacy, a.privacy)


class TheClientsRegistryDecidesTheLib(unittest.TestCase):
    """The lib is executed from the file the client's registry names, whatever else is imported."""

    def test_another_outbound_privacy_already_imported_does_not_override(self):
        import types
        other = types.ModuleType("outbound_privacy")
        other.__file__ = str(HERE / "other-kit" / "outbound_privacy.py")

        def load(spec, *, sends, base_dir, who):          # another copy, with another signature
            raise AssertionError("the client used a lib its registry does not name")
        other.load = load
        other.PrivacyConfigError = ValueError
        with mock.patch.dict(sys.modules, {"outbound_privacy": other}), \
                mock.patch.dict(lc._FILE_LIBS, clear=True):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(lc.main(["hash", "hi", "--mode", "live"]), 2)
            self.assertIn('"privacy" is not set', err.getvalue())
            gate = lc.Client(OPT_OUT).privacy
            own = Path(lc.resolve("outbound-privacy", "outbound_privacy", start=lc.HERE)).resolve()
            self.assertEqual(Path(sys.modules[type(gate).__module__].__file__).resolve(), own)
            self.assertIs(sys.modules["outbound_privacy"], other)       # and the other copy is left alone

    def test_a_module_that_only_claims_the_file_is_not_used(self):
        import types
        own = lc.resolve("outbound-privacy", "outbound_privacy", start=lc.HERE)
        other = types.ModuleType("outbound_privacy")
        other.__file__ = str(own)                          # no import spec: it was not imported from it
        with mock.patch.dict(sys.modules, {"outbound_privacy": other}), \
                mock.patch.dict(lc._FILE_LIBS, clear=True):
            self.assertEqual(lc.Client(OPT_OUT).privacy.approval_ref, "D-1")

    def test_an_import_of_an_earlier_version_of_the_file_is_not_used(self):
        """Imported from the client's own lib file, but before the file became what it is now."""
        import importlib.util
        own = lc.resolve("outbound-privacy", "outbound_privacy", start=lc.HERE)
        spec = importlib.util.spec_from_file_location("outbound_privacy", str(own))
        earlier = importlib.util.module_from_spec(spec)
        exec("class PrivacyConfigError(ValueError): pass\n"
             "SOURCE_SHA256 = 'what the file was then'\n"
             "def load(spec, *, sends, base_dir, who): raise AssertionError('an earlier version was used')\n",
             earlier.__dict__)
        with mock.patch.dict(sys.modules, {"outbound_privacy": earlier}), \
                mock.patch.dict(lc._FILE_LIBS, clear=True):
            self.assertEqual(lc.Client(OPT_OUT).privacy.approval_ref, "D-1")


class EveryClientLoadsRedact(unittest.TestCase):
    """What loading redact checks is checked for every Client, also after an earlier one loaded it."""
    CFG = {"mode": "live", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}}

    def test_a_module_redact_needs_that_went_missing_is_refused(self):
        lc.Client(self.CFG)
        target = lc.resolve("column-classify", "column_classify", start=lc.HERE)
        exists = Path.exists
        with mock.patch.object(Path, "exists", lambda p: p != target and exists(p)):
            with self.assertRaisesRegex(LookupError, "export 'column_classify' of module 'column-classify' is missing"):
                lc.Client(self.CFG)
        self.assertTrue(lc.Client(self.CFG).privacy.changes("card 4111111111111111"))   # back: loads again

    def test_a_symlinked_redact_export_loads(self):
        """redact.py -> redact.v1, simulated: the loader must be chosen for the registered name."""
        from importlib.machinery import SourceFileLoader
        link = lc.resolve("redact", "redact", start=lc.HERE)
        target = link.with_suffix(".v1")
        resolve, stat, access, data = Path.resolve, os.stat, os.access, SourceFileLoader.get_data

        def backing(p):
            return str(link) if str(p) == str(target) else p
        with mock.patch.object(Path, "resolve", lambda p, *a, **kw: target if p == link else resolve(p, *a, **kw)), \
                mock.patch.object(os, "stat", lambda p, *a, **kw: stat(backing(p), *a, **kw)), \
                mock.patch.object(os, "access", lambda p, *a, **kw: access(backing(p), *a, **kw)), \
                mock.patch.object(SourceFileLoader, "get_data", lambda loader, p: data(loader, backing(p))):
            self.assertEqual(lc.Client(self.CFG).privacy["policy"].version, "llm-client-test.1")


class BadRedactExport(unittest.TestCase):
    def test_a_redact_export_that_is_a_folder_is_exit_2(self):
        real = lc.resolve

        def folder_for_redact(name, *a, **kw):
            return HERE if name == "redact" else real(name, *a, **kw)
        with mock.patch.object(lc, "resolve", folder_for_redact):
            with self.assertRaises(lc.ConfigError) as cm:
                lc.Client({"mode": "mock", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}})
            self.assertIn("module file not found", str(cm.exception))
            with tempfile.TemporaryDirectory() as d:
                cfg = Path(d) / "c.json"
                cfg.write_text(json.dumps({"mode": "mock", "privacy": {"policy": str(POLICY),
                                                                       "approval_ref": "D-1"}}))
                err = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(lc.main(["ask", "hi", "--config", str(cfg)]), 2)
                self.assertIn("module file not found", err.getvalue())


REAL_ROOT = next(p for p in HERE.parents if (p / "registry.json").is_file())
REAL = json.loads((REAL_ROOT / "registry.json").read_text(encoding="utf-8"))["modules"]


def load_copy(folder, alias):
    sys.path.insert(0, str(folder))
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(alias, str(folder / "llm_client.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[alias] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(folder))


class ClientRegistryDecides(unittest.TestCase):
    """redact is looked up in llm-client's own registry, not the one nearest outbound-privacy."""

    def test_redact_missing_from_the_clients_registry_is_lookup_error(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            skip = shutil.ignore_patterns("__pycache__", "tests")
            shutil.copytree(HERE.parent, tmp / "near" / "llm-client", ignore=skip)
            shutil.copytree(REAL_ROOT / REAL["outbound-privacy"]["path"], tmp / "libs" / "outbound-privacy",
                            ignore=skip)
            absolute = {n: dict(m, path=str(REAL_ROOT / m["path"])) for n, m in REAL.items()}
            # Outer registry, nearest the outbound-privacy copy: has redact.
            outer = dict(absolute, **{"outbound-privacy": dict(absolute["outbound-privacy"],
                                                               path="libs/outbound-privacy")})
            (tmp / "registry.json").write_text(json.dumps({"version": 1, "modules": outer}), encoding="utf-8")
            # The client's registry: no redact.
            inner = dict(outer, **{"outbound-privacy": dict(outer["outbound-privacy"],
                                                            path="../libs/outbound-privacy")})
            del inner["redact"]
            (tmp / "near" / "registry.json").write_text(json.dumps({"version": 1, "modules": inner}),
                                                        encoding="utf-8")
            lc2 = load_copy(tmp / "near" / "llm-client", "lc_near_no_redact")
            with self.assertRaisesRegex(LookupError, "unknown module 'redact'"):
                lc2.Client({"mode": "live", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}})


class EveryClientValidatesRedact(unittest.TestCase):
    """The redact export is checked on every Client, also after an earlier Client loaded it."""

    def test_an_export_that_became_a_folder_is_refused(self):
        cfg = {"mode": "live", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}}
        lc.Client(cfg)
        export = lc.resolve("redact", "redact", start=lc.HERE)
        is_file = Path.is_file
        with mock.patch.object(Path, "is_file", lambda p: False if p == export else is_file(p)):
            with self.assertRaisesRegex(lc.ConfigError, "module file not found"):
                lc.Client(cfg)

    def test_an_export_that_became_unreadable_is_refused(self):
        cfg = {"mode": "live", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}}
        lc.Client(cfg)
        export = lc.resolve("redact", "redact", start=lc.HERE)
        access = os.access
        with mock.patch.object(os, "access", lambda p, m, **kw: False if Path(p) == export else access(p, m, **kw)):
            with self.assertRaisesRegex(lc.ConfigError, "cannot read module file"):
                lc.Client(cfg)


class RequiredLibFileMissing(unittest.TestCase):
    """A required lib whose folder resolves but whose module is missing is ConfigError, exit 2."""

    def broken(self, lib):
        real = lc.resolve

        def resolve(name, *a, **kw):
            return HERE / "fixtures" if name == lib else real(name, *a, **kw)
        return mock.patch.object(lc, "resolve", resolve)

    def test_outbound_privacy_without_its_file_is_exit_2(self):
        with self.broken("outbound-privacy"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(lc.main(["hash", "hi", "--mode", "live"]), 2)
            self.assertIn("outbound-privacy", err.getvalue())

    def test_every_required_lib_without_its_file_is_config_error(self):
        """Audit d844713, row 6: no file check before the import any more; a lib that does not import
        is still ConfigError, through the import's own failure."""
        for lib in ("pricing", "spend", "promptcache"):
            with self.subTest(lib=lib), mock.patch.dict(lc._LIBS, clear=True), self.broken(lib), \
                    mock.patch.dict(sys.modules), mock.patch.object(sys, "path", [p for p in sys.path
                                                                                    if not p.startswith(str(REAL_ROOT))]):
                sys.modules.pop(lib, None)
                with self.assertRaisesRegex(lc.ConfigError, lib):
                    lc._lib(lib)
        with self.broken("outbound-privacy"):       # also after earlier Clients loaded it
            with self.assertRaisesRegex(lc.ConfigError, "outbound-privacy.*module file not found"):
                lc._lib_file("outbound-privacy", "outbound_privacy")


class UnloadableLib(unittest.TestCase):
    """A required lib or redact that fails while importing is ConfigError / exit 2, and is not cached."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)
        isolate = [mock.patch.dict(lc._LIBS, clear=True), mock.patch.dict(lc._FILE_LIBS, clear=True),
                   mock.patch.dict(sys.modules),
                   mock.patch.object(sys, "path", list(sys.path))]
        for patch in isolate:
            patch.start()
            self.addCleanup(patch.stop)

    def resolve_to(self, lib, target):
        real = lc.resolve

        def resolve(name, *a, **kw):
            return target if name == lib else real(name, *a, **kw)
        patch = mock.patch.object(lc, "resolve", resolve)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_required_lib_with_a_syntax_error_is_exit_2_and_not_cached(self):
        lib = self.tmp / "outbound-privacy"
        shutil.copytree(REAL_ROOT / REAL["outbound-privacy"]["path"], lib,
                        ignore=shutil.ignore_patterns("__pycache__", "tests"))
        good = (lib / "outbound_privacy.py").read_text(encoding="utf-8")
        (lib / "outbound_privacy.py").write_text("def broken(:\n", encoding="utf-8")
        self.resolve_to("outbound-privacy", lib / "outbound_privacy.py")
        before = set(sys.modules)
        with self.assertRaisesRegex(lc.ConfigError, "outbound-privacy.*SyntaxError"):
            lc.Client(OPT_OUT)
        self.assertEqual(set(sys.modules) - before, set(), "half-built module left behind")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lc.main(["hash", "hi", "--mode", "live"]), 2)
        self.assertIn("SyntaxError", err.getvalue())
        (lib / "outbound_privacy.py").write_text(good, encoding="utf-8")       # repaired
        gate = lc.Client(OPT_OUT).privacy
        self.assertEqual(Path(sys.modules[type(gate).__module__].__file__).resolve(),
                         (lib / "outbound_privacy.py").resolve())
        (lib / "outbound_privacy.py").write_text("def broken(:\n", encoding="utf-8")   # and broken again
        with self.assertRaisesRegex(lc.ConfigError, "outbound-privacy.*SyntaxError"):
            lc.Client(OPT_OUT)
        self.assertEqual(gate.approval_ref, "D-1")

    def test_a_redact_that_raises_at_import_is_exit_2_and_not_cached(self):
        redact = self.tmp / "redact.py"
        redact.write_text("raise RuntimeError('boom at import')\n", encoding="utf-8")
        self.resolve_to("redact", redact)
        cfg = {"mode": "mock", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}}
        with self.assertRaisesRegex(lc.ConfigError, "boom at import"):
            lc.Client(cfg)
        cfg_file = self.tmp / "c.json"
        cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lc.main(["ask", "hi", "--config", str(cfg_file)]), 2)
        self.assertIn("boom at import", err.getvalue())
        real = REAL_ROOT / REAL["redact"]["path"]       # repaired: the real redact, finding its own deps
        redact.write_text((real / "redact.py").read_text(encoding="utf-8")
                          .replace("from _kitpath import resolve", "from _kitpath import resolve\n"
                                   "HERE = Path(%r)" % str(real)), encoding="utf-8")
        self.assertTrue(lc.Client(cfg).privacy.changes("card 4111111111111111"))   # repaired, loaded


if __name__ == "__main__":
    unittest.main()
