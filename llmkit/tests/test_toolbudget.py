import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from llmkit import fsio, grounded, toolbudget
from llmkit.toolbudget import Budget, Refused


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class BudgetTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.clock = Clock()
        self.budget = Budget(os.path.join(self.dir, "db", "tools.sqlite"), now=self.clock)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def open(self, **caps):
        caps = {"max_calls": 3, "max_chars": 1000, "ttl_seconds": 60, "per_call": 400, **caps}
        return self.budget.open_session("s1", **caps)

    def refusal(self, key, *args):
        with self.assertRaises(Refused) as ctx:
            self.budget.admit(key, "search", *args)
        return ctx.exception.reason

    def test_admit_record_and_remaining(self):
        key = self.open()
        self.assertEqual(self.budget.session_of(key), "s1")
        call_id, allowance = self.budget.admit(key, "search", {"q": "revenue"})
        self.assertEqual(allowance, 400)
        self.assertEqual(self.budget.remaining("s1"), {"calls": 2, "chars": 600})
        payload = {"evidence": [{"handle": "h1", "text": "ok"}]}
        digest = self.budget.record(call_id, "served", payload, handles=["h1"])
        size = len(grounded.canonical(payload).decode("utf-8"))
        self.assertEqual(self.budget.remaining("s1"), {"calls": 2, "chars": 1000 - size})
        [entry] = self.budget.entries("s1")
        self.assertEqual(entry["disposition"], "served")
        self.assertEqual(entry["payload_sha256"], digest)
        self.assertEqual(entry["payload"], payload)
        self.assertEqual(entry["handles"], ["h1"])
        self.assertEqual(entry["arguments"], {"q": "revenue"})
        self.assertEqual((entry["admitted"], entry["recorded"]), (1000.0, 1000.0))

    def test_call_cap_is_sticky(self):
        key = self.open(max_calls=2)
        for _ in range(2):
            call_id, _ = self.budget.admit(key, "search")
            self.budget.record(call_id, "refused")
        self.assertEqual(self.refusal(key), "budget_spent")
        self.assertEqual(self.refusal(key), "budget_spent")

    def test_allowance_shrinks_to_what_is_left_then_refuses(self):
        key = self.open(max_calls=10, max_chars=500, per_call=400)
        self.assertEqual(self.budget.admit(key, "a")[1], 400)
        self.assertEqual(self.budget.admit(key, "b")[1], 100)   # 400 still reserved
        self.assertEqual(self.refusal(key), "budget_spent")

    def test_recording_less_than_the_allowance_frees_the_rest(self):
        key = self.open(max_calls=10, max_chars=500, per_call=400)
        call_id, _ = self.budget.admit(key, "a")
        self.budget.record(call_id, "error", {"error": "bad arguments"})
        self.assertEqual(self.budget.admit(key, "b")[1], 400)

    def test_payload_over_allowance_is_refused_and_call_stays_open(self):
        key = self.open(per_call=20)
        call_id, _ = self.budget.admit(key, "a")
        with self.assertRaises(ValueError):
            self.budget.record(call_id, "served", {"text": "x" * 50})
        self.assertIsNone(self.budget.entries("s1")[0]["disposition"])
        self.budget.record(call_id, "served", {"text": "short"})

    def test_expiry_close_and_unknown_key(self):
        key = self.open()
        self.assertEqual(self.refusal("not-a-key"), "unknown_key")
        call_id, _ = self.budget.admit(key, "a")
        self.clock.t += 60
        self.assertEqual(self.refusal(key), "expired")
        self.budget.close("s1")
        self.assertEqual(self.refusal(key), "closed")
        with self.assertRaises(Refused) as ctx:
            self.budget.record(call_id, "served", {"late": True})
        self.assertEqual(ctx.exception.reason, "closed")
        self.assertEqual(self.budget.entries("s1")[0]["disposition"], "cancelled")
        self.assertEqual(self.budget.remaining("s1")["chars"], 1000)

    def test_misuse_raises_value_error(self):
        key = self.open()
        with self.assertRaises(ValueError):
            self.budget.open_session("s1", max_calls=1, max_chars=1, ttl_seconds=1)
        with self.assertRaises(ValueError):
            self.budget.open_session("s2", max_calls=1, max_chars=1, ttl_seconds=1, key=key)
        call_id, _ = self.budget.admit(key, "a")
        for args in (("bogus",), ("served",)):
            with self.assertRaises(ValueError):
                self.budget.record(call_id, *args)
        self.budget.record(call_id, "refused")
        with self.assertRaises(ValueError):
            self.budget.record(call_id, "refused")
        with self.assertRaises(ValueError):
            self.budget.record("nope", "refused")
        with self.assertRaises(ValueError):
            self.budget.remaining("nope")

    def test_identical_payloads_are_stored_once_and_charged_per_call(self):
        key = self.open()
        payload = {"text": "same"}
        for _ in range(2):
            call_id, _ = self.budget.admit(key, "a")
            self.budget.record(call_id, "served", payload)
        db = sqlite3.connect(self.budget.path)
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM payloads").fetchone()[0], 1)
        finally:
            db.close()
        size = len(grounded.canonical(payload).decode("utf-8"))
        self.assertEqual(self.budget.remaining("s1")["chars"], 1000 - 2 * size)

    def test_reopening_the_file_keeps_state(self):
        key = self.open()
        self.budget.admit(key, "a")
        again = Budget(self.budget.path, now=self.clock)
        self.assertEqual(again.remaining("s1")["calls"], 2)


class BoundArgumentsTest(unittest.TestCase):
    def test_bounds(self):
        args = {f"k{i:02d}": i for i in range(30)}
        args.update({"aa": "x" * 500, "ab": list(range(50)), "ac": {"nested": 1},
                     "ad": float("nan"), "ae": 10 ** 60, "af": None, "ag": True,
                     "n" * 100: "long name", "ah": "\ud800"})
        bounded = toolbudget.bound_arguments(args)
        self.assertEqual(len(bounded), 20)
        self.assertEqual(bounded["aa"], "x" * 200 + "…")
        self.assertEqual(bounded["ab"], list(range(20)))
        self.assertEqual((bounded["ac"], bounded["ad"]), ("…", "…"))
        self.assertEqual(bounded["ae"], "1" + "0" * 39 + "…")
        self.assertEqual((bounded["af"], bounded["ag"]), (None, True))
        self.assertEqual(bounded["ah"], "�")
        self.assertEqual(toolbudget.bound_arguments("not a dict"), {})

    def test_oversized_total_keeps_only_the_length(self):
        args = {f"k{i}": ["y" * 200] * 20 for i in range(5)}
        bounded = toolbudget.bound_arguments(args)
        self.assertEqual(list(bounded), ["…"])
        self.assertGreater(bounded["…"], 6000)


class WriteAllowlistTest(unittest.TestCase):
    def setUp(self):
        self.base = os.path.realpath(tempfile.mkdtemp())
        self._scratch = mock.patch.object(fsio, "_scratch_roots", return_value=("/nonexistent",))
        self._scratch.start()
        fsio.set_write_roots(["out"], base=self.base)

    def tearDown(self):
        self._scratch.stop()
        fsio.set_write_roots()
        shutil.rmtree(self.base, ignore_errors=True)

    def test_path_outside_roots_is_refused_before_creation(self):
        target = os.path.join(self.base, "elsewhere", "tools.sqlite")
        with self.assertRaises(fsio.WriteOutsideAllowlist):
            Budget(target)
        self.assertFalse(os.path.exists(os.path.dirname(target)))
        Budget(os.path.join(self.base, "out", "tools.sqlite"))


class ReceiptTest(unittest.TestCase):
    """The budget's entries are the receipt grounded.served checks."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.budget = Budget(os.path.join(self.dir, "tools.sqlite"), now=Clock())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_only_recorded_payloads_ground_an_answer(self):
        key = self.budget.open_session("task", max_calls=5, max_chars=5000, ttl_seconds=60)
        call_id, allowance = self.budget.admit(key, "search", {"q": "Q3 revenue"})
        payload = {"call_id": call_id, "evidence": [
            {"handle": "rev-q3", "text": "$4.1M"},
            {"handle": "note", "text": "Demand was strong in every region."}]}
        self.budget.record(call_id, "served", payload, handles=["rev-q3", "note"])
        sent_to_model = grounded.canonical(payload).decode("utf-8")
        self.assertLessEqual(len(sent_to_model), allowance)

        forged = {"call_id": call_id, "evidence": [{"handle": "rev-q3", "text": "$41M"}]}
        evidence = grounded.served(self.budget.entries("task"), [sent_to_model, forged])
        self.assertEqual(evidence["rev-q3"]["text"], "$4.1M")

        reply = {"sections": [{"kind": "summary", "claims": [
            {"parts": [{"text": "Revenue was "}, {"ref": "rev-q3"}, {"text": "; "},
                       {"ref": "note", "start": 0, "end": 17}]},
            {"parts": [{"text": "Margins were "}, {"ref": "margin"}]},
        ]}], "not_found": []}
        checked = grounded.check(reply, evidence)
        self.assertEqual(checked["outcome"], "partial")
        self.assertEqual(checked["rejected"][0]["reason"], "unknown_reference")
        text = grounded.to_text(grounded.render(checked, evidence))
        self.assertEqual(text, "Revenue was $4.1M; “Demand was strong”")

        self.assertEqual(grounded.served(self.budget.entries("task"), [forged]), {})


if __name__ == "__main__":
    unittest.main()
