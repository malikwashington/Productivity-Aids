"""Offline tests for rotation_check.py (inventory + certificate paths)."""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import ssl
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
sys.path.insert(0, str(MODULE))

import rotation_check as rc  # noqa: E402

FIX = HERE / "fixtures"
VALID = FIX / "valid_2099.pem"
EXPIRED = FIX / "expired_2020.pem"
TODAY = dt.date(2026, 12, 18)


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = rc.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def write_inv(tmp, creds, **extra):
    p = Path(tmp) / "inv.json"
    p.write_text(json.dumps(dict(extra, credentials=creds)), encoding="utf-8")
    return str(p)


def cred(**kw):
    base = {"id": "c1", "kind": "api-key", "owner": "platform-owner", "created": "2026-01-01",
            "rotate_every_days": 90, "last_rotated": "2026-12-01", "runbook": "RUNBOOK.md"}
    base.update(kw)
    return base


class CredentialTests(unittest.TestCase):
    def test_ok(self):
        item = rc.check_credential(cred(), TODAY, 14)
        self.assertEqual(item["status"], "ok")
        self.assertEqual(item["next_due"], "2027-03-01")
        self.assertEqual(item["flags"], [])

    def test_overdue(self):
        item = rc.check_credential(cred(last_rotated="2026-09-01"), TODAY, 14)
        self.assertEqual(item["status"], "overdue")
        self.assertLess(item["days_left"], 0)

    def test_due_soon_boundary(self):
        # due exactly 14 days out -> due soon; 15 -> ok
        last = TODAY + dt.timedelta(days=14) - dt.timedelta(days=90)
        self.assertEqual(rc.check_credential(cred(last_rotated=last.isoformat()), TODAY, 14)["status"], "due-soon")
        last = last + dt.timedelta(days=1)
        self.assertEqual(rc.check_credential(cred(last_rotated=last.isoformat()), TODAY, 14)["status"], "ok")

    def test_falls_back_to_created(self):
        item = rc.check_credential(cred(last_rotated=None, created="2026-01-01"), TODAY, 14)
        self.assertEqual(item["status"], "overdue")
        self.assertEqual(item["last_rotated"], "2026-01-01")

    def test_no_dates_is_overdue(self):
        item = rc.check_credential(cred(last_rotated=None, created=None), TODAY, 14)
        self.assertEqual(item["status"], "overdue")
        self.assertIn("no-dates", item["flags"])

    def test_missing_owner_and_runbook_flagged(self):
        item = rc.check_credential(cred(owner="", runbook=None), TODAY, 14)
        self.assertIn("no-owner", item["flags"])
        self.assertIn("no-runbook", item["flags"])

    def test_no_policy(self):
        item = rc.check_credential(cred(rotate_every_days=None), TODAY, 14)
        self.assertEqual(item["status"], "no-policy")

    def test_secret_field_refused_without_echo(self):
        with self.assertRaises(rc.InputError) as ctx:
            rc.check_credential(cred(password="hunter2-value-xyz"), TODAY, 14)
        self.assertIn("password", str(ctx.exception))
        self.assertNotIn("hunter2", str(ctx.exception))

    def test_bad_date_and_bad_period(self):
        with self.assertRaises(rc.InputError):
            rc.check_credential(cred(last_rotated="12/01/2026"), TODAY, 14)
        with self.assertRaises(rc.InputError):
            rc.check_credential(cred(rotate_every_days=-5), TODAY, 14)


class CliTests(unittest.TestCase):
    def test_exit_1_when_overdue(self):
        with tempfile.TemporaryDirectory() as tmp:
            inv = write_inv(tmp, [cred(), cred(id="c2", last_rotated="2026-01-01")])
            code, out, _ = run_cli("--inventory", inv, "--today", "2026-12-18")
        self.assertEqual(code, 1)
        self.assertIn("OVERDUE", out)
        self.assertTrue(out.index("OVERDUE") < out.index("ok "))  # worst first

    def test_exit_0_with_only_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            inv = write_inv(tmp, [cred(owner="", runbook="", last_rotated="2026-09-25")])
            code, out, _ = run_cli("--inventory", inv, "--today", "2026-12-18", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["summary"]["due-soon"], 1)
        self.assertEqual(data["summary"]["no-owner"], 1)

    def test_due_within_from_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            inv = write_inv(tmp, [cred(last_rotated="2026-10-01")], due_within_days=30)
            _, out, _ = run_cli("--inventory", inv, "--today", "2026-12-18", "--json")
        self.assertEqual(json.loads(out)["items"][0]["status"], "due-soon")

    def test_duplicate_id_and_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            inv = write_inv(tmp, [cred(), cred()])
            self.assertEqual(run_cli("--inventory", inv)[0], 2)
            self.assertEqual(run_cli("--inventory", str(Path(tmp) / "nope.json"))[0], 2)

    def test_nothing_to_check(self):
        self.assertEqual(run_cli()[0], 2)

    def test_example_inventory_loads(self):
        code, out, err = run_cli("--inventory", str(MODULE / "credential-rotation.example.json"),
                                 "--today", "2026-12-18", "--json")
        self.assertIn(code, (0, 1), err)
        self.assertEqual(len(json.loads(out)["items"]), 3)


class CertificateTests(unittest.TestCase):
    def der(self, path):
        return rc.read_pem_der(path)

    def test_parser_matches_stdlib_decoder(self):
        # cross-check the hand-written DER reader against CPython's own decoder
        for path in (VALID, EXPIRED):
            nb, na = rc.cert_validity(self.der(path))
            ref = ssl._ssl._test_decode_cert(str(path))
            self.assertEqual(na, dt.datetime.fromtimestamp(ssl.cert_time_to_seconds(ref["notAfter"]), dt.timezone.utc))
            self.assertEqual(nb, dt.datetime.fromtimestamp(ssl.cert_time_to_seconds(ref["notBefore"]), dt.timezone.utc))

    def test_generalized_time_after_2050(self):
        _, na = rc.cert_validity(self.der(VALID))
        self.assertEqual(na.year, 2099)

    def test_cert_file_expired_exits_1(self):
        code, out, _ = run_cli("--cert-file", str(EXPIRED), "--today", "2026-12-18")
        self.assertEqual(code, 1)
        self.assertIn("OVERDUE", out)

    def test_cert_file_valid_and_warn_window(self):
        self.assertEqual(run_cli("--cert-file", str(VALID), "--today", "2026-12-18")[0], 0)
        now = dt.datetime(2099, 12, 1, tzinfo=dt.timezone.utc)
        self.assertEqual(rc.check_cert("x", self.der(VALID), now, 30)["status"], "due-soon")

    def test_not_a_pem(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.pem"
            p.write_text("hello", encoding="ascii")
            self.assertEqual(run_cli("--cert-file", str(p))[0], 2)

    def test_tls_uses_fetcher(self):
        der = self.der(EXPIRED)
        args = rc.build_parser().parse_args(["--tls", "host.example.com:8443", "--today", "2026-12-18"])
        calls = []

        def fake(host, port, timeout):
            calls.append((host, port))
            return der

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rc.run(args, fetch=fake), 1)
        self.assertEqual(calls, [("host.example.com", 8443)])

    def test_tls_failure_is_input_error(self):
        args = rc.build_parser().parse_args(["--tls", "host.example.com:443"])

        def boom(*_):
            raise OSError("connection refused")

        with self.assertRaises(rc.InputError):
            rc.run(args, fetch=boom)

    def test_bad_hostport(self):
        for bad in ("host.example.com", ":443", "host:abc"):
            with self.assertRaises(rc.InputError):
                rc.parse_hostport(bad)
        self.assertEqual(rc.parse_hostport("[::1]:443"), ("::1", 443))


if __name__ == "__main__":
    unittest.main()
