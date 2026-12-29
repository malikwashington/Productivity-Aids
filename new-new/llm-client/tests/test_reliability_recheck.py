"""Regressions found by the recheck at 1152f21 (task 5): audit list identity, concurrent Gate classes."""
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_client as lc  # noqa: E402

OPT_OUT = {"mode": "live", "privacy": {"policy": None, "approval_ref": "D-1"}}


class AuditListIsTheCallers(unittest.TestCase):
    def test_a_nonempty_audit_list_in_the_config_receives_later_events(self):
        """At 15a6e0f a nonempty audit list in the config received the events; the private copy of the
        config must not disconnect it (F1)."""
        cfg = {"mode": "mock", "mock_default": "echo", "privacy": {"policy": None, "approval_ref": "D-2"},
               "audit": [{"approval_ref": "D-1"}]}
        client = lc.Client.from_config(cfg)
        client.runner()("hello")
        self.assertIs(client.audit, cfg["audit"])
        self.assertEqual([e["approval_ref"] for e in cfg["audit"]], ["D-1", "D-2"])

    def test_the_rest_of_the_config_is_still_a_private_copy(self):
        cfg = {"mode": "live", "privacy": {"policy": None, "approval_ref": "D-1"}}
        client = lc.Client(cfg)
        cfg["privacy"]["policy"] = "x"
        self.assertIsNone(client.cfg["privacy"]["policy"])


class ConcurrentConstruction(unittest.TestCase):
    def test_clients_built_at_once_share_one_gate_class(self):
        """At 15a6e0f clients built concurrently from one opt-out had equal decisions (F3)."""
        with mock.patch.dict(lc._FILE_LIBS, clear=True), mock.patch.dict(sys.modules):
            with ThreadPoolExecutor(8) as pool:
                clients = list(pool.map(lc.Client, [OPT_OUT] * 8))
            self.assertEqual(len({type(c.privacy) for c in clients}), 1)
            self.assertTrue(all(c.privacy == clients[0].privacy for c in clients))


if __name__ == "__main__":
    unittest.main()
