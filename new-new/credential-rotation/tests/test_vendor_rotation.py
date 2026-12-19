"""Offline tests for the aws/, azure/, gcp/ rotation scripts. The CLI runner is always mocked."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(MODULE))

from rotate_common import Result  # noqa: E402

SECRET = "S3cr3t-VALUE-must-never-print-0123456789"


def load(rel):
    path = MODULE / rel
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


aws = load("aws/rotate_iam_access_key.py")
azure = load("azure/rotate_sp_secret.py")
gcp = load("gcp/rotate_sa_key.py")


class FakeRunner:
    """Answers by matching the argv against (prefix-tuple -> handler) rules; records every call."""

    def __init__(self, rules):
        self.rules = rules
        self.calls = []
        self.stored = []   # contents of files passed to a store command, read while they exist

    def __call__(self, argv, secret_output=False):
        self.calls.append(list(argv))
        for prefix, handler in self.rules:
            if tuple(argv[:len(prefix)]) == prefix:
                res = handler(argv)
                return res if isinstance(res, Result) else Result(0, res or "")
        raise AssertionError(f"unexpected call: {argv}")

    def store_file(self, argv, path):
        path = path[len("file://"):] if path.startswith("file://") else path
        with open(path, encoding="utf-8") as fh:
            self.stored.append(fh.read())
        self.stored_path = path
        return ""

    def changed(self, verb_index, verbs):
        return [c for c in self.calls if len(c) > verb_index and c[verb_index] in verbs]


def run(mod, argv, runner, **kw):
    lines, err = [], io.StringIO()
    with contextlib.redirect_stderr(err):
        code = mod.main(argv, runner=runner, out=lines.append, **kw)
    return code, "\n".join(lines), err.getvalue()


def all_args(runner):
    return " ".join(" ".join(c) for c in runner.calls)


# ----------------------------------------------------------------------------- aws

def aws_keys(*states):
    return json.dumps({"AccessKeyMetadata": [
        {"AccessKeyId": f"AKIAEXAMPLE{i:09d}", "Status": s, "CreateDate": "2026-01-01"} for i, s in enumerate(states)]})


class AwsTests(unittest.TestCase):
    def rules(self, listing, store_rc=0):
        r = {}

        def store(argv):
            if store_rc:
                return Result(store_rc, "", "denied")
            idx = argv.index("--secret-string") if "--secret-string" in argv else argv.index("--value")
            return self.runner.store_file(argv, argv[idx + 1])

        r = [(("aws", "iam", "list-access-keys"), lambda a: listing),
             (("aws", "iam", "create-access-key"), lambda a: json.dumps(
                 {"AccessKey": {"AccessKeyId": "AKIAEXAMPLENEW000001", "SecretAccessKey": SECRET}})),
             (("aws", "secretsmanager", "put-secret-value"), store),
             (("aws", "ssm", "put-parameter"), store),
             (("aws", "iam", "update-access-key"), lambda a: ""),
             (("aws", "iam", "delete-access-key"), lambda a: "")]
        self.runner = FakeRunner(r)
        return self.runner

    def test_preview_runs_only_reads(self):
        runner = self.rules(aws_keys("Active"))
        code, out, _ = run(aws, ["create", "--user", "svc", "--store-id", "app/key"], runner)
        self.assertEqual(code, 0)
        self.assertEqual([c[2] for c in runner.calls], ["list-access-keys"])
        self.assertIn("PREVIEW  aws iam create-access-key", out)
        self.assertIn("put-secret-value", out)
        self.assertIn("federation", out.lower())

    def test_apply_create_stores_without_leaking(self):
        runner = self.rules(aws_keys("Active"))
        code, out, err = run(aws, ["create", "--user", "svc", "--store-id", "app/key", "--apply"], runner)
        self.assertEqual(code, 0, err)
        self.assertNotIn(SECRET, out + err + all_args(runner))
        self.assertEqual(json.loads(runner.stored[0])["aws_secret_access_key"], SECRET)
        self.assertFalse(os.path.exists(runner.stored_path), "temp secret file must be removed")
        self.assertIn("AKIAEXAMPLENEW000001", out)

    def test_ssm_store(self):
        runner = self.rules(aws_keys("Active"))
        code, _, _ = run(aws, ["create", "--user", "svc", "--store", "ssm", "--store-id", "/app/key", "--apply"], runner)
        self.assertEqual(code, 0)
        put = [c for c in runner.calls if c[1] == "ssm"][0]
        self.assertIn("SecureString", put)

    def test_store_failure_rolls_back_new_key(self):
        runner = self.rules(aws_keys("Active"), store_rc=1)
        code, out, err = run(aws, ["create", "--user", "svc", "--store-id", "app/key", "--apply"], runner)
        self.assertEqual(code, 1)
        deletes = [c for c in runner.calls if c[2] == "delete-access-key"]
        self.assertEqual(deletes[0][deletes[0].index("--access-key-id") + 1], "AKIAEXAMPLENEW000001")
        self.assertNotIn(SECRET, out + err)

    def test_create_refused_without_free_slot(self):
        runner = self.rules(aws_keys("Active", "Inactive"))
        code, _, err = run(aws, ["create", "--user", "svc", "--store-id", "x", "--apply"], runner)
        self.assertEqual(code, 1)
        self.assertIn("no free slot", err)

    def test_disable_refused_if_only_active(self):
        runner = self.rules(aws_keys("Active"))
        code, _, err = run(aws, ["disable", "--user", "svc", "--key-id", "AKIAEXAMPLE000000000", "--apply"], runner)
        self.assertEqual(code, 1)
        self.assertIn("outage", err)

    def test_disable_then_delete(self):
        runner = self.rules(aws_keys("Active", "Active"))
        code, out, _ = run(aws, ["disable", "--user", "svc", "--key-id", "AKIAEXAMPLE000000000", "--apply"], runner)
        self.assertEqual(code, 0)
        self.assertIn("Inactive", runner.calls[-1])
        self.assertIn("rollback", out)
        runner = self.rules(aws_keys("Active", "Active"))
        code, _, err = run(aws, ["delete", "--user", "svc", "--key-id", "AKIAEXAMPLE000000000", "--apply"], runner)
        self.assertEqual(code, 1)
        self.assertIn("disable it", err)
        runner = self.rules(aws_keys("Inactive", "Active"))
        code, _, _ = run(aws, ["delete", "--user", "svc", "--key-id", "AKIAEXAMPLE000000000", "--apply"], runner)
        self.assertEqual(code, 0)
        self.assertEqual(runner.calls[-1][2], "delete-access-key")

    def test_usage_errors(self):
        runner = self.rules(aws_keys())
        self.assertEqual(run(aws, ["create", "--user", "svc"], runner)[0], 2)
        self.assertEqual(run(aws, ["delete", "--user", "svc"], runner)[0], 2)

    def test_profile_passthrough(self):
        runner = self.rules(aws_keys())
        run(aws, ["status", "--user", "svc", "--profile", "p1", "--region", "us-east-1"], runner)
        self.assertEqual(runner.calls[0][-4:], ["--profile", "p1", "--region", "us-east-1"])


# ----------------------------------------------------------------------------- azure

class AzureTests(unittest.TestCase):
    def rules(self, creds_before, creds_after=None, store_rc=0):
        state = {"n": 0}

        def listing(_):
            state["n"] += 1
            return json.dumps(creds_before if state["n"] == 1 or creds_after is None else creds_after)

        def store(argv):
            if store_rc:
                return Result(store_rc, "", "forbidden")
            return self.runner.store_file(argv, argv[argv.index("--file") + 1])

        self.runner = FakeRunner([
            (("az", "ad", "app", "credential", "list"), listing),
            (("az", "ad", "app", "credential", "reset"), lambda a: SECRET + "\n"),
            (("az", "ad", "app", "credential", "delete"), lambda a: ""),
            (("az", "keyvault", "secret", "set"), store)])
        return self.runner

    OLD = [{"keyId": "old-1", "displayName": "rot-20260101", "endDateTime": "2027-01-01"}]
    NEW = OLD + [{"keyId": "new-2", "displayName": "rot-20261218", "endDateTime": "2027-12-18"}]

    def today(self):
        import datetime as dt
        return dt.date(2026, 12, 18)

    def test_preview(self):
        runner = self.rules(self.OLD)
        code, out, _ = run(azure, ["create", "--app-id", "app", "--vault", "kv", "--secret-name", "s"], runner, today=self.today())
        self.assertEqual(code, 0)
        self.assertEqual(len(runner.calls), 1)
        self.assertIn("--append", out)

    def test_apply_appends_and_stores(self):
        runner = self.rules(self.OLD, self.NEW)
        code, out, err = run(azure, ["create", "--app-id", "app", "--vault", "kv", "--secret-name", "s", "--apply"],
                             runner, today=self.today())
        self.assertEqual(code, 0, err)
        reset = [c for c in runner.calls if c[4] == "reset"][0]
        self.assertIn("--append", reset)
        self.assertEqual(runner.stored, [SECRET])
        self.assertNotIn(SECRET, out + err + all_args(runner))
        self.assertIn("new-2", out)
        set_call = [c for c in runner.calls if c[1] == "keyvault"][0]
        self.assertEqual(set_call[set_call.index("--output") + 1], "none")

    def test_store_failure_deletes_new_secret(self):
        runner = self.rules(self.OLD, self.NEW, store_rc=1)
        code, _, err = run(azure, ["create", "--app-id", "app", "--vault", "kv", "--secret-name", "s", "--apply"],
                           runner, today=self.today())
        self.assertEqual(code, 1)
        deletes = [c for c in runner.calls if c[4] == "delete"]
        self.assertEqual(deletes[0][-1], "new-2")
        self.assertNotIn(SECRET, err)

    def test_same_day_rerun_refused(self):
        runner = self.rules(self.NEW)
        code, _, _ = run(azure, ["create", "--app-id", "app", "--vault", "kv", "--secret-name", "s", "--apply"],
                         runner, today=self.today())
        self.assertEqual(code, 1)

    def test_delete_guards(self):
        runner = self.rules(self.OLD)
        self.assertEqual(run(azure, ["delete", "--app-id", "app", "--key-id", "old-1", "--apply"], runner)[0], 1)
        runner = self.rules(self.NEW)
        self.assertEqual(run(azure, ["delete", "--app-id", "app", "--key-id", "nope", "--apply"], runner)[0], 1)
        runner = self.rules(self.NEW)
        self.assertEqual(run(azure, ["delete", "--app-id", "app", "--key-id", "old-1", "--apply"], runner)[0], 0)
        self.assertEqual(runner.calls[-1][-1], "old-1")

    def test_years_bound(self):
        runner = self.rules(self.OLD)
        self.assertEqual(run(azure, ["create", "--app-id", "a", "--vault", "kv", "--secret-name", "s", "--years", "5"], runner)[0], 2)


# ----------------------------------------------------------------------------- gcp

def gkeys(*disabled):
    return [{"name": f"projects/p/serviceAccounts/sa/keys/k{i}", "disabled": d,
             "validAfterTime": "2026-01-01T00:00:00Z", "validBeforeTime": "9999-12-31T23:59:59Z"}
            for i, d in enumerate(disabled)]


class GcpTests(unittest.TestCase):
    def rules(self, before, after=None, store_rc=0):
        state = {"n": 0}

        def listing(_):
            state["n"] += 1
            return json.dumps(before if state["n"] == 1 or after is None else after)

        def create(argv):
            with open(argv[5], "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"private_key": SECRET}))
            return Result(0, "", "created key [knew]")

        def store(argv):
            if store_rc:
                return Result(store_rc, "", "denied")
            return self.runner.store_file(argv, argv[argv.index("--data-file") + 1])

        self.runner = FakeRunner([
            (("gcloud", "iam", "service-accounts", "keys", "list"), listing),
            (("gcloud", "iam", "service-accounts", "keys", "create"), create),
            (("gcloud", "iam", "service-accounts", "keys", "disable"), lambda a: ""),
            (("gcloud", "iam", "service-accounts", "keys", "delete"), lambda a: ""),
            (("gcloud", "secrets", "versions", "add"), store)])
        return self.runner

    SA = ["--sa", "svc@p.iam.gserviceaccount.com"]

    def test_preview(self):
        runner = self.rules(gkeys(False))
        code, out, _ = run(gcp, ["create"] + self.SA + ["--secret", "s"], runner)
        self.assertEqual(code, 0)
        self.assertEqual(len(runner.calls), 1)
        self.assertIn("PREVIEW  gcloud iam service-accounts keys create", out)

    def test_apply_creates_stores_wipes(self):
        after = gkeys(False) + [{"name": "projects/p/serviceAccounts/sa/keys/knew", "disabled": False}]
        runner = self.rules(gkeys(False), after)
        code, out, err = run(gcp, ["create"] + self.SA + ["--secret", "s", "--project", "p", "--apply"], runner)
        self.assertEqual(code, 0, err)
        self.assertIn(SECRET, runner.stored[0])
        self.assertFalse(os.path.exists(runner.stored_path))
        self.assertFalse(os.path.exists(os.path.dirname(runner.stored_path)))
        self.assertNotIn(SECRET, out + err)
        self.assertIn("knew", out)

    def test_store_failure_deletes_new_key(self):
        after = gkeys(False) + [{"name": "projects/p/serviceAccounts/sa/keys/knew", "disabled": False}]
        runner = self.rules(gkeys(False), after, store_rc=1)
        code, _, _ = run(gcp, ["create"] + self.SA + ["--secret", "s", "--apply"], runner)
        self.assertEqual(code, 1)
        self.assertEqual([c[5] for c in runner.calls if c[4] == "delete"], ["knew"])

    def test_disable_and_delete_guards(self):
        runner = self.rules(gkeys(False))
        self.assertEqual(run(gcp, ["disable"] + self.SA + ["--key-id", "k0", "--apply"], runner)[0], 1)
        runner = self.rules(gkeys(False, False))
        code, out, _ = run(gcp, ["disable"] + self.SA + ["--key-id", "k0", "--apply"], runner)
        self.assertEqual(code, 0)
        self.assertIn("keys enable k0", out)
        runner = self.rules(gkeys(False, False))
        self.assertEqual(run(gcp, ["delete"] + self.SA + ["--key-id", "k0", "--apply"], runner)[0], 1)
        runner = self.rules(gkeys(True, False))
        self.assertEqual(run(gcp, ["delete"] + self.SA + ["--key-id", "k0", "--apply"], runner)[0], 0)
        self.assertIn("--quiet", runner.calls[-1])

    def test_key_limit(self):
        runner = self.rules(gkeys(*([False] * 10)))
        self.assertEqual(run(gcp, ["create"] + self.SA + ["--secret", "s", "--apply"], runner)[0], 1)

    def test_cli_failure_exit_1(self):
        runner = FakeRunner([(("gcloud",), lambda a: Result(1, "", "PERMISSION_DENIED"))])
        code, _, err = run(gcp, ["status"] + self.SA, runner)
        self.assertEqual(code, 1)
        self.assertIn("PERMISSION_DENIED", err)


class RunnerTests(unittest.TestCase):
    def test_missing_cli_is_usage_error(self):
        from rotate_common import SubprocessRunner, UsageError
        with self.assertRaises(UsageError):
            SubprocessRunner()(["definitely-not-a-real-cli-xyz", "--version"])


if __name__ == "__main__":
    unittest.main()
