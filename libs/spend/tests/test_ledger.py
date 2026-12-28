import _libpath  # noqa: F401  (puts spend and its dependencies on sys.path)

import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from budgets.run_budget import UnreadableLedger
from ground_rules.errors import Unsatisfied

from spend import ledger
from spend.ledger import BudgetRefused, LedgerSpend

TESTS = Path(__file__).resolve().parent
SHA = "a" * 64
EST = Decimal("0.010384")
TS = "2026-12-26T00:00:00Z"
ROW = {"ts": TS, "request_sha256": SHA, "provider": "anthropic", "model": "claude-sonnet-5-5",
       "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read": 0, "cache_write": 0}}
PRICE = {"input": "2.00", "cached_input": "0.20", "output": "10.00", "cache_write": "2.50",
         "source": "https://provider.example/pricing", "read": "2026-01-31"}

# Recorded from new-new/llm-client/llm_client.py at 82674e2 (Client._reserve, _release and
# _ledger_append with _now and uuid4 fixed): a reserve settled at a known cost, one released,
# one settled with an unknown cost, one left open by a crash, and an unbudgeted call row.
# llm-client's ledger_committed on these bytes is 0.020961, ledger_total 0.000193.
GOLDEN = (
    '{"id":"r1000000000000000000000000000000","kind":"reserve","request_sha256":"' + SHA + '",'
    '"reserve_usd":"0.010384","ts":"2026-12-26T00:00:00Z"}\n'
    '{"cost_usd":"0.000070","model":"claude-sonnet-5-5","provider":"anthropic","request_sha256":"' + SHA + '",'
    '"reserve_id":"r1000000000000000000000000000000","ts":"2026-12-26T00:00:00Z",'
    '"usage":{"cache_read":0,"cache_write":0,"input_tokens":10,"output_tokens":5}}\n'
    '{"id":"r2000000000000000000000000000000","kind":"reserve","request_sha256":"' + SHA + '",'
    '"reserve_usd":"0.010384","ts":"2026-12-26T00:00:00Z"}\n'
    '{"id":"r2000000000000000000000000000000","kind":"release","ts":"2026-12-26T00:00:00Z"}\n'
    '{"id":"r3000000000000000000000000000000","kind":"reserve","request_sha256":"' + SHA + '",'
    '"reserve_usd":"0.010384","ts":"2026-12-26T00:00:00Z"}\n'
    '{"cost_usd":null,"model":"claude-sonnet-5-5","provider":"anthropic","request_sha256":"' + SHA + '",'
    '"reserve_id":"r3000000000000000000000000000000","ts":"2026-12-26T00:00:00Z",'
    '"usage":{"cache_read":0,"cache_write":0,"input_tokens":10,"output_tokens":5}}\n'
    '{"id":"r4000000000000000000000000000000","kind":"reserve","request_sha256":"' + SHA + '",'
    '"reserve_usd":"0.010384","ts":"2026-12-26T00:00:00Z"}\n'
    '{"cost_usd":"0.000123","model":"claude-sonnet-5-5","provider":"anthropic","request_sha256":"' + SHA + '",'
    '"ts":"2026-12-26T00:00:00Z","usage":{"cache_read":0,"cache_write":0,"input_tokens":10,"output_tokens":5}}\n'
)


class Ids:
    """uuid4 stand-in for spend.ledger only (the holder lock keeps the real one)."""

    def __init__(self, *hexes):
        self.hexes = iter(hexes)

    def uuid4(self):
        return type("U", (), {"hex": next(self.hexes)})()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.ledger = self.d / "ledger.jsonl"

    def tearDown(self):
        self.tmp.cleanup()


class LedgerFormatTest(Tmp):
    def test_golden_ledger_lines_are_byte_identical(self):
        ids = Ids(*("r%d" % n + "0" * 30 for n in range(1, 5)))
        with mock.patch.object(ledger, "_now", lambda: TS), mock.patch.object(ledger, "uuid", ids):
            s = LedgerSpend(self.ledger, "1")
            r1 = s.reserve(EST, request_sha256=SHA)
            s.settle(r1, dict(ROW, cost_usd="0.000070"))
            s.release(s.reserve(EST, request_sha256=SHA))
            s.settle(s.reserve(EST, request_sha256=SHA), dict(ROW, cost_usd=None))
            s.reserve(EST, request_sha256=SHA)
            ledger._write_line(self.ledger, dict(ROW, cost_usd="0.000123"))
        self.assertEqual(self.ledger.read_bytes(), GOLDEN.encode("utf-8"))

    def test_existing_llm_client_ledger_reads(self):
        self.ledger.write_text(GOLDEN, encoding="utf-8")
        self.assertEqual(ledger.ledger_committed(self.ledger), Decimal("0.020961"))
        self.assertEqual(ledger.ledger_total(self.ledger), Decimal("0.000193"))
        self.assertEqual([r["id"] for r in ledger.open_reserves(self.ledger)],
                         ["r4000000000000000000000000000000"])
        # Older llm-client ledgers stored a cost as a JSON number.
        with self.ledger.open("a", encoding="utf-8") as fh:
            fh.write('{"cost_usd":0.5,"model":"m","provider":"p","request_sha256":"b","ts":"x"}\n')
        self.assertEqual(ledger.ledger_committed(self.ledger), Decimal("0.520961"))

    def test_release_refuses_a_settled_or_released_reserve(self):
        # R48: releasing a reserve settled at unknown cost used to make that call free.
        s = LedgerSpend(self.ledger, "1")
        rid = s.reserve(EST, request_sha256=SHA)
        s.settle(rid, dict(ROW, cost_usd=None))
        with self.assertRaisesRegex(ValueError, "already settled"):
            s.release(rid)
        self.assertEqual(ledger.ledger_committed(self.ledger), EST)
        gone = s.reserve(EST, request_sha256=SHA)
        s.release(gone)
        with self.assertRaisesRegex(ValueError, "already released"):
            s.release(gone)
        with self.assertRaisesRegex(ValueError, "no reserve"):
            s.release("no-such-id")

    def test_settle_refuses_a_released_reserve(self):
        s = LedgerSpend(self.ledger, "1")
        rid = s.reserve(EST, request_sha256=SHA)
        s.release(rid)
        before = self.ledger.read_bytes()
        with self.assertRaisesRegex(ValueError, "released"):
            s.settle(rid, dict(ROW, cost_usd=None))
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_unreadable_reserve_amount_refuses(self):
        # R48: an amount that cannot be read is not zero (R46: Unsatisfied, exit 1).
        for bad in ('"abc"', "null", "true", '"NaN"'):
            self.ledger.write_text('{"id":"r1","kind":"reserve","request_sha256":"a","reserve_usd":%s,'
                                   '"ts":"x"}\n' % bad, encoding="utf-8")
            with self.assertRaises(UnreadableLedger) as caught:
                ledger.ledger_committed(self.ledger)
            self.assertIsInstance(caught.exception, Unsatisfied)
            with self.assertRaises(UnreadableLedger):
                LedgerSpend(self.ledger, "1").reserve(EST, request_sha256=SHA)

    def test_settle_refuses_a_row_with_a_kind(self):
        s = LedgerSpend(self.ledger, "1")
        rid = s.reserve(EST, request_sha256=SHA)
        with self.assertRaises(ValueError):
            s.settle(rid, dict(ROW, kind="reserve"))


class BudgetEstimateTest(unittest.TestCase):
    def test_estimate_is_pricings_upper_bound(self):
        got = ledger.budget_estimate(PRICE, prompt_bytes=1000, max_tokens=100)
        self.assertEqual(got, Decimal("0.003000"))      # 1000 x $2/M + 100 x $10/M
        self.assertEqual(ledger.budget_estimate(PRICE, prompt_bytes=1000, max_tokens=100, cache=True),
                         Decimal("0.003500"))           # the prompt at cache_write, the higher rate

    def test_unpriced_model_is_refused(self):
        with self.assertRaises(BudgetRefused):
            ledger.budget_estimate(None, prompt_bytes=10, max_tokens=10)
        no_write = {k: v for k, v in PRICE.items() if k != "cache_write"}
        with self.assertRaises(BudgetRefused):
            ledger.budget_estimate(no_write, prompt_bytes=10, max_tokens=10, cache=True)


class OvershootTest(Tmp):
    """Moved from new-new/llm-client/tests/test_llm_client.py, driving LedgerSpend directly."""

    def test_parallel_calls_cannot_overshoot_budget(self):
        results = []

        def run():
            s = LedgerSpend(self.ledger, str(EST))
            try:
                rid = s.reserve(EST, request_sha256=SHA)
            except BudgetRefused:
                results.append("refused")
                return
            time.sleep(0.3)                             # hold the call in flight
            s.settle(rid, dict(ROW, cost_usd="0.000070"))
            results.append("sent")
        threads = [threading.Thread(target=run) for _ in range(2)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(10)
        self.assertEqual(sorted(results), ["refused", "sent"])

    def test_ledger_spend_parallel_processes_cannot_overshoot(self):
        go = self.d / "go"
        script = (
            "import sys, time\n"
            "from decimal import Decimal\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import _libpath\n"
            "from spend.ledger import BudgetRefused, LedgerSpend\n"
            "ledger, go, est = Path(sys.argv[2]), Path(sys.argv[3]), Decimal(sys.argv[4])\n"
            "s = LedgerSpend(ledger, sys.argv[4])\n"
            "while not go.exists():\n"
            "    time.sleep(0.005)\n"
            "try:\n"
            "    rid = s.reserve(est, request_sha256='a' * 64)\n"
            "except BudgetRefused:\n"
            "    print('refused')\n"
            "    sys.exit(0)\n"
            "time.sleep(0.4)\n"
            "s.settle(rid, {'ts': 'x', 'request_sha256': 'a' * 64, 'cost_usd': '0.000070'})\n"
            "print('sent')\n")
        args = [sys.executable, "-B", "-c", script, str(TESTS), str(self.ledger), str(go), str(EST)]
        procs = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(2)]
        time.sleep(0.3)                                 # both imported and waiting
        go.write_text("go")
        outs = [p.communicate(timeout=30) for p in procs]
        self.assertEqual(sorted(o.strip() for o, _ in outs), ["refused", "sent"], outs)
        self.assertEqual(ledger.ledger_committed(self.ledger), Decimal("0.000070"))

    def test_reserve_released_on_error(self):
        s = LedgerSpend(self.ledger, str(EST))
        rid = s.reserve(EST, request_sha256=SHA)
        with self.assertRaises(BudgetRefused):           # the reserve holds the whole budget
            LedgerSpend(self.ledger, str(EST)).reserve(EST, request_sha256=SHA)
        s.release(rid)                                   # the call failed
        other = LedgerSpend(self.ledger, str(EST))
        other.settle(other.reserve(EST, request_sha256=SHA), dict(ROW, cost_usd="0.000070"))
        self.assertEqual(ledger.open_reserves(self.ledger), [])


class ReserveRecoveryTest(Tmp):
    def crash_mid_call(self):
        """A process that dies while its call is in flight, leaving its reserve open."""
        script = (
            "import os, sys\n"
            "from decimal import Decimal\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import _libpath\n"
            "from spend.ledger import LedgerSpend\n"
            "LedgerSpend(Path(sys.argv[2]), sys.argv[3]).reserve(Decimal(sys.argv[3]), request_sha256='a' * 64)\n"
            "os._exit(9)\n")
        rc = subprocess.run([sys.executable, "-B", "-c", script, str(TESTS), str(self.ledger), str(EST)],
                            capture_output=True, timeout=30).returncode
        self.assertEqual(rc, 9)

    def test_crashed_reserve_is_listed_and_released(self):
        self.crash_mid_call()
        s = LedgerSpend(self.ledger, str(EST))
        with self.assertRaises(BudgetRefused):           # the dead call still holds the budget
            s.reserve(EST, request_sha256=SHA)
        held = ledger.open_reserves(self.ledger)
        self.assertEqual(len(held), 1)
        rid = held[0]["id"]
        before = self.ledger.read_text()
        out = ledger.release_reserve(self.ledger, rid, apply=False)
        self.assertEqual(self.ledger.read_text(), before)
        self.assertIn("preview", out)
        self.assertIn("age ", out)
        self.assertIn(rid, ledger.release_reserve(self.ledger, rid, apply=True))
        self.assertEqual(ledger.open_reserves(self.ledger), [])
        s.settle(s.reserve(EST, request_sha256=SHA), dict(ROW, cost_usd="0.000070"))  # usable again
        for gone in (rid, "no-such-id"):
            with self.assertRaises(ValueError):
                ledger.release_reserve(self.ledger, gone, apply=True)
        settled = [json.loads(x)["reserve_id"] for x in self.ledger.read_text().splitlines()
                   if "reserve_id" in json.loads(x)]
        with self.assertRaisesRegex(ValueError, "already settled"):
            ledger.release_reserve(self.ledger, settled[0], apply=True)


if __name__ == "__main__":
    unittest.main()
