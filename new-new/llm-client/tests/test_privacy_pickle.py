"""A pickled Client carries its configuration, never its privacy decision.

Unpickling makes the decision again where it happens, by the checks a new Client makes there, so a
Client sent to another process (multiprocessing with spawn) works, and a kit that is broken in the
receiving process refuses as a first construction would. Each cross-process test starts a real second
interpreter.
"""
import json
import pickle
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import llm_client as lc  # noqa: E402
from test_privacy_differential import FIRST, SPECS, Kit  # noqa: E402

POLICY = HERE / "fixtures" / "llm-policy.json"
OPT_OUT = {"mode": "live", "privacy": {"policy": None, "approval_ref": "D-1"}}
WITH_POLICY = {"mode": "live", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}}
SAMPLE = "mail alice.synthetic@example.test, card 4111111111111111"

# Unpickle a Client from stdin in a process that has loaded llm_client.py from `folder` as `name`:
# prints what its gate does with SAMPLE, or [exception type, message].
RECEIVE = r"""
import importlib.util, json, pickle, sys
folder, name, sample = sys.argv[1:4]
sys.path.insert(0, folder)
spec = importlib.util.spec_from_file_location(name, folder + "/llm_client.py")
lc = importlib.util.module_from_spec(spec)
sys.modules[name] = lc
spec.loader.exec_module(lc)
try:
    gate = pickle.loads(sys.stdin.buffer.read()).privacy
    out = ["ok", None if gate is None else [list(gate.redact_counts(sample)), gate.profile(), gate.approval_ref]]
except Exception as e:
    out = [type(e).__name__, str(e)]
print(json.dumps(out))
"""


def what_the_gate_does(gate):
    text, counts = gate.redact_counts(SAMPLE)
    return [[text, counts], gate.profile(), gate.approval_ref]


def receive(blob, folder, name):
    done = subprocess.run([sys.executable, "-B", "-c", RECEIVE, str(folder), name, SAMPLE], input=blob,
                          capture_output=True, timeout=120)
    if done.returncode != 0:
        return ["crashed", done.stderr.decode()[-2000:]]
    return json.loads(done.stdout.decode())


class AcrossProcesses(unittest.TestCase):
    def test_a_client_round_trips_and_redacts_the_same(self):
        for name, cfg in (("opt-out", OPT_OUT), ("policy", WITH_POLICY)):
            with self.subTest(privacy=name):
                client = lc.Client(cfg)
                self.assertEqual(receive(pickle.dumps(client), lc.HERE, "llm_client"),
                                 ["ok", what_the_gate_does(client.privacy)])

    def test_a_client_without_a_gate_round_trips(self):
        self.assertEqual(receive(pickle.dumps(lc.Client({"mode": "mock"})), lc.HERE, "llm_client"), ["ok", None])

    def test_a_kit_broken_where_the_client_arrives_refuses_as_a_first_construction_does(self):
        breaks = {
            "the policy file is missing": lambda kit: (kit.root / "policy.json").unlink(),
            "the redact export is missing": lambda kit: kit.redact.unlink(),
            "the lib file is missing": lambda kit: kit.lib.unlink(),
        }
        with tempfile.TemporaryDirectory() as d:
            before = set(sys.modules)
            self.addCleanup(lambda: [sys.modules.pop(name) for name in set(sys.modules) - before])
            for n, (label, change) in enumerate(breaks.items()):
                with self.subTest(broken=label):
                    kit = Kit(Path(d).resolve() / str(n), "plain")
                    alias = f"lc_pickled_{n}"
                    cfg = {"mode": "live", "privacy": SPECS["policy"]}
                    blob = pickle.dumps(kit.load_client(alias).Client(cfg, base_dir=kit.root))
                    self.assertEqual(receive(blob, kit.client, alias)[0], "ok")
                    change(kit)
                    arrived = receive(blob, kit.client, alias)
                    first = subprocess.run([sys.executable, "-B", "-c", FIRST, str(kit.client), str(kit.root),
                                            json.dumps(cfg)], capture_output=True, text=True, timeout=120)
                    self.assertEqual(arrived, json.loads(first.stdout))
                    self.assertIn(arrived[0], ("ConfigError", "LookupError"))


class WhatIsPickled(unittest.TestCase):
    def test_no_gate_policy_or_redact_is_in_the_bytes(self):
        for cfg in (OPT_OUT, WITH_POLICY):
            client = lc.Client(cfg)
            blob = pickle.dumps(client)
            with self.subTest(cfg=cfg):
                for word in (b"Gate", type(client.privacy).__module__.encode(), b"outbound_privacy", b"redact_for"):
                    self.assertNotIn(word, blob)

    def test_unpickling_makes_the_decision_again(self):
        """In one process too: the copy's gate is loaded when it is unpickled, by the checks of a new Client."""
        with tempfile.TemporaryDirectory() as d:
            policy = Path(d) / "policy.json"
            policy.write_text(POLICY.read_text(encoding="utf-8"), encoding="utf-8")
            client = lc.Client({"mode": "live", "privacy": {"policy": "policy.json", "approval_ref": "D-1"}},
                               base_dir=Path(d))
            blob = pickle.dumps(client)
            copy = pickle.loads(blob)
            self.assertIsNot(copy.privacy, client.privacy)
            self.assertIs(type(copy.privacy), type(client.privacy))
            self.assertEqual(what_the_gate_does(copy.privacy), what_the_gate_does(client.privacy))
            policy.unlink()
            with self.assertRaisesRegex(lc.ConfigError, "privacy.policy: cannot read policy"):
                pickle.loads(blob)
        opt_out = lc.Client(OPT_OUT)
        self.assertEqual(pickle.loads(pickle.dumps(opt_out)).privacy, opt_out.privacy)

    def test_an_opt_out_gate_on_its_own_pickles(self):
        """Audit d844713, row 7: at 15a6e0f `client.privacy` for an opt-out was a dict that pickled; in
        this process the gate round-trips too. A policy gate holds redact, a module, and does not,
        as the dict holding it did not."""
        gate = lc.Client(OPT_OUT).privacy
        self.assertEqual(pickle.loads(pickle.dumps(gate)), gate)
        with self.assertRaises(TypeError):
            pickle.dumps(lc.Client(WITH_POLICY).privacy)


class LibThatExitsAtImport(unittest.TestCase):
    def test_nothing_half_built_is_left(self):
        with tempfile.TemporaryDirectory() as d:
            lib = Path(d) / "outbound_privacy.py"
            lib.write_text("raise SystemExit(3)\n", encoding="utf-8")
            real = lc.resolve
            before = set(sys.modules)
            with mock.patch.object(lc, "resolve", lambda name, *a, **kw: lib if name == "outbound-privacy"
                                   else real(name, *a, **kw)):
                with self.assertRaises(SystemExit):
                    lc.Client(OPT_OUT)
            self.assertEqual(set(sys.modules) - before, set())


if __name__ == "__main__":
    unittest.main()
