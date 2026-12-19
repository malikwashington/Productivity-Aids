"""Offline tests for change_window.py. Uses UTC and fixed-offset fallbacks, so it runs without tzdata."""
import contextlib
import datetime as dt
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
import change_window as cw  # noqa: E402

CFG = {
    "default_timezone": "UTC",
    "fallback_utc_offsets": {"Test/Plus2": "+02:00"},
    "override_ticket_pattern": r"^CHG-\d+$",
    "environments": {
        "dev": {},
        "prod": {"windows": [{"days": ["Tue", "Wed", "Thu"], "start": "09:00", "end": "15:00"},
                             {"days": ["Sat"], "start": "22:00", "end": "04:00"}]},
        "eu": {"timezone": "Test/Plus2", "windows": [{"days": ["Mon"], "start": "10:00", "end": "24:00"}]},
    },
    "freezes": [
        {"name": "year-end", "start": "2026-12-19T00:00", "end": "2027-01-04T00:00", "envs": ["prod"]},
        {"name": "hard", "start": "2027-02-01T00:00", "end": "2027-02-06T00:00", "envs": "*",
         "allow_override": False},
    ],
}


def utc(s):
    return cw.parse_instant(s, dt.timezone.utc)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = os.path.join(self.tmp, "cw.json")
        with open(self.cfg, "w") as fh:
            json.dump(CFG, fh)
        with contextlib.redirect_stderr(io.StringIO()):  # fixed-offset warning is expected here
            self.cal = cw.Calendar(CFG, force_fallback=True)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cw.main(list(argv))
        return code, out.getvalue()


class TestCalendar(Base):
    def test_windows(self):
        self.assertTrue(self.cal.in_window("prod", utc("2026-12-16T09:00")))   # Wed, inclusive start
        self.assertFalse(self.cal.in_window("prod", utc("2026-12-16T15:00")))  # exclusive end
        self.assertFalse(self.cal.in_window("prod", utc("2026-12-18T10:00")))  # Fri
        self.assertTrue(self.cal.in_window("prod", utc("2026-12-12T23:00")))   # Sat night
        self.assertTrue(self.cal.in_window("prod", utc("2026-12-13T03:59")))   # crosses into Sun
        self.assertFalse(self.cal.in_window("prod", utc("2026-12-13T04:00")))
        self.assertTrue(self.cal.in_window("dev", utc("2026-12-18T03:00")))    # no windows = always

    def test_fixed_offset_fallback_and_24h_end(self):
        # eu is +02:00: Mon 10:00 local = 08:00Z; 24:00 local = Mon 22:00Z
        self.assertFalse(self.cal.in_window("eu", utc("2026-12-14T07:59")))
        self.assertTrue(self.cal.in_window("eu", utc("2026-12-14T08:00")))
        self.assertTrue(self.cal.in_window("eu", utc("2026-12-14T21:59")))
        self.assertFalse(self.cal.in_window("eu", utc("2026-12-14T22:00")))

    def test_missing_tz_without_fallback_is_config_error(self):
        bad = dict(CFG, environments={"x": {"timezone": "No/Such_Zone"}})
        with self.assertRaises(ValueError), contextlib.redirect_stderr(io.StringIO()):
            cw.Calendar(bad, force_fallback=True)

    def test_freeze_and_next_open(self):
        t = utc("2026-12-22T10:00")  # Tue inside year-end
        self.assertEqual(self.cal.freeze_at("prod", t)["name"], "year-end")
        self.assertIsNone(self.cal.freeze_at("dev", t))
        # freeze ends Mon 2027-01-04 00:00; next prod window is Tue 09:00
        self.assertEqual(self.cal.next_open("prod", t), utc("2027-01-05T09:00"))
        # closed Fri -> opens Sat 22:00
        self.assertEqual(self.cal.next_open("prod", utc("2027-01-08T10:00")), utc("2027-01-09T22:00"))
        # freeze ending inside an open window opens at the freeze end
        self.assertEqual(self.cal.next_open("dev", utc("2027-02-02T00:00")), utc("2027-02-06T00:00"))

    def test_next_close(self):
        self.assertEqual(self.cal.next_close("prod", utc("2026-12-16T10:00")), utc("2026-12-16T15:00"))
        self.assertEqual(self.cal.next_close("dev", utc("2027-01-20T00:00")), utc("2027-02-01T00:00"))

    def test_bad_config(self):
        for bad in ({"environments": {"p": {"windows": [{"days": ["Funday"], "start": "09:00", "end": "10:00"}]}}},
                    {"environments": {"p": {"windows": [{"days": ["Mon"], "start": "25:00", "end": "10:00"}]}}},
                    {"environments": {}, "freezes": [{"name": "x", "start": "2027-01-02", "end": "2027-01-01"}]},
                    {"nothing": 1}):
            with self.assertRaises(ValueError):
                cw.Calendar(bad)


class TestCli(Base):
    def test_open_closed_frozen_exit_codes(self):
        self.assertEqual(self.run_cli("check", "--config", self.cfg, "--env", "prod", "--at", "2026-12-16T10:00Z")[0], 0)
        code, out = self.run_cli("check", "--config", self.cfg, "--env", "prod", "--at", "2026-12-18T10:00Z")
        self.assertEqual(code, 1)
        self.assertIn("CLOSED", out)
        self.assertIn("next opening", out)
        code, out = self.run_cli("check", "--config", self.cfg, "--env", "prod", "--at", "2026-12-22T10:00Z", "--json")
        self.assertEqual(code, 1)
        res = json.loads(out)
        self.assertEqual((res["status"], res["freeze"], res["next_open"]),
                         ("FROZEN", "year-end", "2027-01-05T09:00:00Z"))

    def test_override_is_logged(self):
        log = os.path.join(self.tmp, "overrides.jsonl")
        argv = ["check", "--config", self.cfg, "--env", "prod", "--at", "2026-12-22T10:00Z"]
        self.assertEqual(self.run_cli(*argv, "--override-ticket", "CHG-1")[0], 2)  # --by missing
        self.assertEqual(self.run_cli(*argv, "--override-ticket", "nope", "--by", "oncall")[0], 2)  # pattern
        code, out = self.run_cli(*argv, "--override-ticket", "CHG-42", "--by", "incident-commander",
                                 "--reason", "sev1 fix")
        self.assertEqual(code, 0)
        self.assertIn("OVERRIDE accepted", out)
        with open(log) as fh:
            recs = [json.loads(l) for l in fh]
        self.assertEqual(len(recs), 1)
        self.assertEqual((recs[0]["ticket"], recs[0]["by"], recs[0]["blocked_by"]),
                         ("CHG-42", "incident-commander", "FROZEN:year-end"))
        # open window: override not needed and not logged
        self.run_cli("check", "--config", self.cfg, "--env", "prod", "--at", "2026-12-16T10:00Z",
                     "--override-ticket", "CHG-43", "--by", "x")
        with open(log) as fh:
            self.assertEqual(len(fh.readlines()), 1)

    def test_hard_freeze_refuses_override(self):
        code, out = self.run_cli("check", "--config", self.cfg, "--env", "dev", "--at", "2027-02-02T10:00Z",
                                 "--override-ticket", "CHG-9", "--by", "x")
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", out)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "overrides.jsonl")))

    def test_naive_at_uses_env_timezone(self):
        # eu Monday 09:30 local (+02:00) is before the 10:00 window
        self.assertEqual(self.run_cli("check", "--config", self.cfg, "--env", "eu", "--at", "2026-12-14T09:30",
                                      "--tz-fallback")[0], 1)
        self.assertEqual(self.run_cli("check", "--config", self.cfg, "--env", "eu", "--at", "2026-12-14T10:30",
                                      "--tz-fallback")[0], 0)

    def test_list_and_gitlab(self):
        code, out = self.run_cli("list", "--config", self.cfg, "--at", "2026-12-01T00:00Z", "--days", "90")
        self.assertEqual(code, 0)
        self.assertIn("UPCOMING year-end", out)
        self.assertIn("(no overrides)", out)
        code, out = self.run_cli("list", "--config", self.cfg, "--at", "2026-12-25T00:00Z", "--env", "prod",
                                 "--days", "10")
        self.assertIn("ACTIVE  year-end", out)
        code, out = self.run_cli("gitlab-freezes", "--config", self.cfg, "--env", "prod")
        self.assertEqual(json.loads(out)[0]["freeze_start"], "0 0 19 12 *")

    def test_unknown_env_and_example_config(self):
        self.assertEqual(self.run_cli("check", "--config", self.cfg, "--env", "nope")[0], 2)
        ex = os.path.join(ROOT, "change-window.example.json")
        code, _ = self.run_cli("check", "--config", ex, "--env", "dev", "--tz-fallback")
        self.assertEqual(code, 0)


class TestRealZone(unittest.TestCase):
    def test_dst_aware_when_tzdata_present(self):
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo("America/Chicago")
        except Exception:
            self.skipTest("tzdata not installed")
        cal = cw.Calendar({"environments": {"p": {"timezone": "America/Chicago", "windows": [
            {"days": ["Mon"], "start": "09:00", "end": "10:00"}]}}})
        self.assertTrue(cal.in_window("p", utc("2027-01-04T15:00")))  # CST, UTC-6
        self.assertTrue(cal.in_window("p", utc("2027-07-05T14:00")))  # CDT, UTC-5


if __name__ == "__main__":
    unittest.main()
