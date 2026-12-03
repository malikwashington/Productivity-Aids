import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from llmkit import fsio, grounded, toolbudget
from llmkit.toolbudget import Budget, Refused, ToolError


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


class NotesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "tools.sqlite")
        self.budget = Budget(self.path, now=Clock())
        self.key = self.budget.open_session("s1", max_calls=5, max_chars=5000,
                                            ttl_seconds=60, per_call=1000)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_timings_are_kept_beside_the_payload(self):
        first, _ = self.budget.admit(self.key, "search")
        second, _ = self.budget.admit(self.key, "fetch")
        self.budget.note(first, "timings", {"search": 0.12, "rank": 0.03})
        self.budget.note(first, "timings", {"search": 0.5})
        self.budget.note(first, "model", "small")
        self.budget.record(first, "served", {"items": []})
        self.budget.close("s1")
        self.budget.note(second, "timings", {"fetch": 1.0})     # after close is fine
        self.assertEqual(self.budget.notes("s1", "timings"), [{"search": 0.5}, {"fetch": 1.0}])
        self.assertEqual(self.budget.notes("s1")[0], {"timings": {"search": 0.5},
                                                      "model": "small"})
        self.assertEqual(self.budget.notes("s1", "model"), ["small", None])
        self.assertEqual(self.budget.entries("s1")[0]["notes"]["model"], "small")
        with self.assertRaises(ValueError):
            self.budget.note("nope", "timings", {})

    def test_file_from_before_notes_is_upgraded(self):
        old = os.path.join(self.dir, "old.sqlite")
        db = sqlite3.connect(old)
        db.executescript(toolbudget._SCHEMA.replace("    notes TEXT,\n", ""))
        db.close()
        budget = Budget(old, now=Clock())
        key = budget.open_session("s", max_calls=2, max_chars=500, ttl_seconds=60)
        call_id, _ = budget.admit(key, "a")
        budget.note(call_id, "timings", {"a": 1})
        self.assertEqual(budget.notes("s", "timings"), [{"a": 1}])


class HelpersTest(unittest.TestCase):
    def test_tool_error_cleans_and_caps_the_message(self):
        error = ToolError("bad_arguments", "x" * 300 + "\ud800", {"field": "q", "code": "z"})
        self.assertEqual(len(error.message), 200)
        self.assertTrue(error.message.endswith("…"))
        self.assertEqual(str(error), error.message)
        short = ToolError("unknown_tool", "No tool \ud800")
        self.assertEqual(short.message, "No tool �")
        self.assertEqual(error.payload("c1")["error"]["code"], "bad_arguments")
        self.assertEqual(error.payload("c1")["error"]["field"], "q")
        self.assertEqual(short.payload(), {"error": {"code": "unknown_tool",
                                                     "message": "No tool �"}})

    def test_echo(self):
        self.assertEqual(toolbudget.echo("short"), "short")
        self.assertEqual(toolbudget.echo("y" * 100), "y" * 60 + "…")
        self.assertEqual(toolbudget.echo("\udc00" + "z", limit=1), "�…")
        self.assertEqual(toolbudget.echo(12), "12")

    def test_fit_items_drops_from_the_end_and_says_so(self):
        items = [{"handle": f"h{i}", "text": "x" * 40} for i in range(5)]
        whole = toolbudget.fit_items(items, 10_000)
        self.assertEqual((len(whole["items"]), whole["left_out"]), (5, None))
        self.assertNotIn("note", whole)

        wrap = lambda result: {"v": 1, "call_id": "c1", **result}     # noqa: E731
        allowance = len(grounded.canonical(wrap(toolbudget.fit_items(
            items[:2], 10_000, omitted=3, notes=["n"]))).decode("utf-8"))
        fitted = toolbudget.fit_items(items, allowance, wrap=wrap, notes=["n", None])
        self.assertEqual([i["handle"] for i in fitted["items"]], ["h0", "h1"])
        self.assertEqual(fitted["left_out"], {"items": 3, "how": "Narrow the request."})
        self.assertEqual(fitted["note"], ["n"])
        self.assertLessEqual(len(grounded.canonical(wrap(fitted)).decode("utf-8")), allowance)

        earlier = toolbudget.fit_items(items[:1], 10_000, omitted=4, how="Ask for fewer.")
        self.assertEqual(earlier["left_out"], {"items": 4, "how": "Ask for fewer."})

        with self.assertRaises(ToolError) as ctx:
            toolbudget.fit_items(items, 10)
        self.assertEqual(ctx.exception.code, "too_small")

    def test_countdown_and_soft_stop(self):
        notes = [toolbudget.countdown_note(n) for n in (3, 2, 1, 0)]
        self.assertIsNone(notes[0])
        self.assertIn("2 tool calls left", notes[1])
        self.assertIn("answer now", notes[3])
        self.assertEqual(toolbudget.countdown_note(5, {5: "five"}), "five")
        stop = toolbudget.soft_stop_result()
        self.assertEqual(stop, {"items": [], "left_out": None,
                                "note": [toolbudget.STOP_NOTE]})

        reason = toolbudget.soft_stop_reason
        clean = {"stops": 0, "errors": {}}
        self.assertIsNone(reason(100, clean))
        self.assertEqual(reason(0, clean), "budget_spent")
        self.assertEqual(reason(100, {"stops": 1, "errors": {}}), "stopped")
        self.assertIsNone(reason(100, {"stops": 0, "errors": {"bad_arguments": 1}}))
        self.assertEqual(reason(100, {"stops": 0, "errors": {"bad_arguments": 2}}),
                         "bad_arguments")
        self.assertIsNone(reason(100, {"stops": 0, "errors": {"bad_arguments": 2}},
                                 max_bad_arguments=3))


class SoftStopTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.budget = Budget(os.path.join(self.dir, "tools.sqlite"), now=Clock())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_soft_admit_past_budget_gives_a_stop_slot_then_refuses(self):
        key = self.budget.open_session("s", max_calls=1, max_chars=1000, ttl_seconds=60)
        call_id, allowance = self.budget.admit(key, "a", soft=True)
        self.budget.record(call_id, "served", {"items": []})
        for _ in range(2):
            stop_id, allowance = self.budget.admit(key, "a", soft=True, max_stops=2)
            self.assertEqual(allowance, 0)
            self.budget.record(stop_id, "stopped", toolbudget.soft_stop_result())
        with self.assertRaises(Refused) as ctx:
            self.budget.admit(key, "a", soft=True, max_stops=2)
        self.assertEqual(ctx.exception.reason, "stopped")
        # Stops use neither calls nor characters, and the session was never marked spent.
        size = len(grounded.canonical({"items": []}).decode("utf-8"))
        self.assertEqual(self.budget.remaining("s"), {"calls": 0, "chars": 1000 - size})
        self.assertEqual(self.budget.counts("s"), {"stops": 2, "errors": {}})
        with self.assertRaises(Refused) as ctx:
            self.budget.admit(key, "a")
        self.assertEqual(ctx.exception.reason, "budget_spent")

    def test_counts_reads_error_codes(self):
        key = self.budget.open_session("s", max_calls=5, max_chars=5000, ttl_seconds=60)
        for payload in (ToolError("bad_arguments", "q missing").payload("c"),
                        ToolError("bad_arguments", "k too big").payload(),
                        {"error": "plain text"}, ["not", "a", "dict"]):
            call_id, _ = self.budget.admit(key, "search")
            self.budget.record(call_id, "error", payload)
        self.assertEqual(self.budget.counts("s"), {"stops": 0,
                                                   "errors": {"bad_arguments": 2}})


class AgentLoopTest(unittest.TestCase):
    """admit, fit, record, countdown and soft stop, wired the way a tool server would."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.budget = Budget(os.path.join(self.dir, "tools.sqlite"), now=Clock())
        self.key = self.budget.open_session("task", max_calls=3, max_chars=20_000,
                                            ttl_seconds=60, per_call=400)
        self.corpus = [{"handle": f"h{i}", "text": f"passage {i} " + "w" * 60}
                       for i in range(10)]

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def call(self, arguments):
        """One tool call as the agent sees it: (payload, is_error)."""
        session = self.budget.session_of(self.key)
        try:
            call_id, allowance = self.budget.admit(self.key, "search", arguments,
                                                   soft=True, max_stops=2)
        except Refused as refusal:
            if refusal.reason == "stopped":
                return toolbudget.soft_stop_result(), False
            return {"error": {"code": refusal.reason}}, True
        wrap = lambda result: {"call_id": call_id, **result}      # noqa: E731
        if toolbudget.soft_stop_reason(allowance, self.budget.counts(session)):
            stop = wrap(toolbudget.soft_stop_result())
            self.budget.record(call_id, "stopped", stop)
            return stop, False
        started = 100.0
        try:
            if not isinstance(arguments.get("q"), str):
                raise ToolError("bad_arguments",
                                f"q must be text, got {toolbudget.echo(arguments.get('q'))}")
            left = self.budget.remaining(session)["calls"]
            result = toolbudget.fit_items(self.corpus, allowance, wrap=wrap,
                                          notes=[toolbudget.countdown_note(left)])
        except ToolError as error:
            payload = error.payload(call_id)
            self.budget.record(call_id, "error", payload)
            return payload, True
        payload = wrap(result)
        self.budget.record(call_id, "served", payload,
                           handles=[item["handle"] for item in result["items"]])
        self.budget.note(call_id, "timings", {"search": 100.25 - started})
        return payload, False

    def test_whole_loop(self):
        first, is_error = self.call({"q": "a"})
        self.assertFalse(is_error)
        self.assertEqual(first["note"], ["2 tool calls left for this task."])
        self.assertGreater(first["left_out"]["items"], 0)
        self.assertEqual(len(first["items"]) + first["left_out"]["items"], 10)
        self.assertLessEqual(len(grounded.canonical(first).decode("utf-8")), 400)

        second, _ = self.call({"q": "b"})
        self.assertEqual(second["note"], ["1 tool call left for this task."])
        last, _ = self.call({"q": "c"})
        self.assertEqual(last["note"], [toolbudget.COUNTDOWN_NOTES[0]])

        # Past the budget: not an error the agent would retry, but an instruction.
        for _ in range(3):
            stop, is_error = self.call({"q": "d"})
            self.assertFalse(is_error)
            self.assertEqual(stop["note"], [toolbudget.STOP_NOTE])
        dispositions = [e["disposition"] for e in self.budget.entries("task")]
        self.assertEqual(dispositions, ["served"] * 3 + ["stopped"] * 2)   # third: unrecorded
        self.assertEqual(self.budget.notes("task", "timings"), [{"search": 0.25}] * 3
                         + [None] * 2)

        served = grounded.served(self.budget.entries("task"), [first, second, last],
                                 evidence_fn=lambda p: ((i["handle"], i) for i in p["items"]))
        self.assertEqual(set(served), {item["handle"] for item in first["items"]})

    def test_repeated_bad_arguments_end_in_a_stop(self):
        for _ in range(2):
            payload, is_error = self.call({"q": ["x" * 500]})
            self.assertTrue(is_error)
            self.assertEqual(payload["error"]["code"], "bad_arguments")
            self.assertLess(len(payload["error"]["message"]), 100)
        stop, is_error = self.call({"q": "fine now"})
        self.assertFalse(is_error)
        self.assertEqual(stop["note"], [toolbudget.STOP_NOTE])
        again, _ = self.call({"q": "fine now"})          # a stop is sticky
        self.assertEqual(again["note"], [toolbudget.STOP_NOTE])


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
