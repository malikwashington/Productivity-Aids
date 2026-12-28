"""Client.privacy is an outbound-privacy Gate: one Gate class per process, and a bad redact export is exit 2."""
import contextlib
import io
import json
import pickle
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
        self.assertIs(type(a.privacy), sys.modules["outbound_privacy"].Gate)

    def test_an_opt_out_client_pickles_after_another_is_built(self):
        a = lc.Client(OPT_OUT)
        pickle.dumps(a.privacy)
        lc.Client(OPT_OUT)
        self.assertEqual(pickle.loads(pickle.dumps(a.privacy)), a.privacy)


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


if __name__ == "__main__":
    unittest.main()
