import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from llmkit import runlog


class RunlogTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {runlog.DIR_ENV: self.dir,
                                                 runlog.RUN_ID_ENV: "run-a"})
        self._env.start()

    def tearDown(self):
        self._env.stop()

    def lines(self):
        with open(runlog.journal_path(), encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def test_run_id_env_override_and_minted_once(self):
        self.assertEqual(runlog.run_id(), "run-a")
        with mock.patch.dict(os.environ, {runlog.RUN_ID_ENV: ""}):
            self.assertEqual(runlog.run_id(), runlog.run_id())

    def test_helpers_append_with_outcome(self):
        runlog.ok("fetch", "page", {"n": 1})
        runlog.failed("judge", "bad_reply", {"id": "x"})
        runlog.error("write", "disk", None)
        runlog.event("fetch", "page")
        got = self.lines()
        self.assertEqual([e["outcome"] for e in got], ["ok", "failed", "error", "ok"])
        self.assertEqual(got[0]["data"], {"n": 1})
        self.assertEqual(got[2]["data"], {})
        self.assertTrue(all(e["run_id"] == "run-a" and e["ts"] for e in got))

    def test_unserializable_data_is_still_recorded(self):
        runlog.ok("fetch", "page", {"obj": object()})
        self.assertIn("object", self.lines()[0]["data"]["obj"])

    def test_read_filters_by_run_and_skips_corrupt_lines(self):
        runlog.ok("s", "k", {"run": "a"})
        with open(runlog.journal_path(), "a") as fh:
            fh.write("{not json\n")
        with mock.patch.dict(os.environ, {runlog.RUN_ID_ENV: "run-b"}):
            runlog.ok("s", "k", {"run": "b"})
        self.assertEqual([e["data"]["run"] for e in runlog.read("run-a")], ["a"])
        self.assertEqual(len(runlog.read()), 2)
        self.assertEqual(runlog.latest_run_id(), "run-b")

    def test_report_counts_and_lists_failures(self):
        runlog.ok("fetch", "page")
        runlog.ok("fetch", "page")
        runlog.failed("judge", "bad_reply", {"id": "p1"})
        runlog.error("write", "disk", {"id": "p2"})
        text = runlog.report("run-a")
        self.assertIn("| fetch | 2 | 0 | 0 |", text)
        self.assertIn("| judge | 0 | 1 | 0 |", text)
        self.assertIn("bad_reply", text)
        self.assertIn("p2", text)

    def test_report_on_clean_run_and_default_run(self):
        runlog.ok("fetch", "page")
        text = runlog.report()
        self.assertIn("run-a", text)
        self.assertIn("None.", text)

    def test_event_never_raises(self):
        blocked = os.path.join(self.dir, "blocked")
        with open(blocked, "w") as fh:
            fh.write("a file where the directory should be")
        err = io.StringIO()
        with mock.patch.dict(os.environ, {runlog.DIR_ENV: blocked}), \
                contextlib.redirect_stderr(err):
            runlog.ok("fetch", "page")
            runlog.error("write", "disk")
        self.assertIn("not recorded", err.getvalue())

    def test_event_outside_write_roots_warns_instead_of_raising(self):
        err = io.StringIO()
        with mock.patch.dict(os.environ, {runlog.DIR_ENV: "/nonexistent-root/runlog"}), \
                contextlib.redirect_stderr(err):
            runlog.ok("fetch", "page")
        self.assertIn("WriteOutsideAllowlist", err.getvalue())


if __name__ == "__main__":
    unittest.main()
