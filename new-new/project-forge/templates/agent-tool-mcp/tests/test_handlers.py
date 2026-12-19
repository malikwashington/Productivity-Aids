"""Unit tests for the {{name}} tool handlers; the protocol contract is tested by mcp_probe in CI.

Run: python -m unittest discover -s tests -v   (or: python ci.py --stage test)
"""
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("handlers", ROOT / "mcp" / "handlers.py")
handlers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handlers)


class FakeServer:
    def __init__(self):
        self.tools = {}

    def tool(self, name=None, description=None, input_schema=None, **_):
        def deco(fn):
            self.tools[name or fn.__name__] = {"fn": fn, "schema": input_schema, "description": description}
            return fn
        return deco


class Handlers(unittest.TestCase):
    def test_register_declares_schemas(self):
        s = FakeServer()
        handlers.register(s)
        self.assertEqual(sorted(s.tools), ["count_by_category", "lookup_item"])
        for t in s.tools.values():
            self.assertFalse(t["schema"].get("additionalProperties", True))
            self.assertTrue(t["description"])

    def test_lookup(self):
        self.assertEqual(handlers.lookup_item("A-100")["name"], "widget")
        with self.assertRaises(KeyError):
            handlers.lookup_item("Z-999")

    def test_counts(self):
        self.assertEqual(handlers.count_by_category(), {"parts": 2, "tools": 1})


class LlmClientMock(unittest.TestCase):
    def test_mock_mode_never_calls_out(self):
        cfg = json.loads((ROOT / "tools" / "llm-client" / "llm-client.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["mode"], "mock")
        p = subprocess.run([sys.executable, "tools/llm-client/llm_client.py", "ask", "ping",
                            "--config", "tools/llm-client/llm-client.json"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("[mock echo] ping", p.stdout)


if __name__ == "__main__":
    unittest.main()
