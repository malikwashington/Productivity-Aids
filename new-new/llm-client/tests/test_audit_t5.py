"""Audit d844713, lane t5: inputs 15a6e0f accepted that the branch had started to refuse or change."""
import copy
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_client as lc  # noqa: E402

OPT_OUT = {"policy": None, "approval_ref": "D-1"}


class ConfigIsSharedAsAtTheBase(unittest.TestCase):
    """Rows 1 and 2: only the "privacy" value is the Client's own copy."""

    def test_a_later_change_to_a_nested_config_value_is_seen(self):
        cfg = {"mode": "mock", "extra_headers": {"X-Token": "one"}, "audit": [{"approval_ref": "D-0"}],
               "privacy": dict(OPT_OUT)}
        client = lc.Client(cfg)
        cfg["extra_headers"]["X-Token"] = "two"
        self.assertEqual(client.cfg["extra_headers"], {"X-Token": "two"})
        self.assertIs(client.cfg["audit"], cfg["audit"])

    def test_a_shallow_copy_shares_the_config(self):
        client = lc.Client({"mode": "mock", "privacy": dict(OPT_OUT)})
        self.assertIs(copy.copy(client).cfg, client.cfg)


class RequiredPackageImportsAsAtTheBase(unittest.TestCase):
    """Row 6: a required lib that imports by name is used even when the registry's folder lacks its file."""

    def test_a_lib_already_imported_by_name_is_used(self):
        lib = types.ModuleType("pricing")
        with tempfile.TemporaryDirectory() as empty, mock.patch.dict(lc._LIBS, clear=True), \
                mock.patch.dict(sys.modules, {"pricing": lib}), mock.patch.object(sys, "path", list(sys.path)), \
                mock.patch.object(lc, "resolve", lambda name, *a, **kw: Path(empty)):
            self.assertIs(lc._lib("pricing"), lib)


if __name__ == "__main__":
    unittest.main()
