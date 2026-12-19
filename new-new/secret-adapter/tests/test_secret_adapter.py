"""Offline tests for secret_adapter.py and its vendor backends. No CLI is ever executed and no network
is touched: every vendor backend gets a fake runner or a fake HTTP function."""
import io
import json
import pickle
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

MOD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOD))
import secret_adapter as sa  # noqa: E402

VALUE = "s3cr3t-Value-0123456789"
REF = "secret://tenant-a/dev/db-password"


class FakeRunner:
    """Records argv; replies from a queue of (rc, stdout, stderr)."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, argv, timeout=30):
        self.calls.append(list(argv))
        return self.replies.pop(0)


class Exploding:
    kind = "exploding"

    def get(self, ref):
        raise RuntimeError("backend said: " + VALUE)


class Counting:
    kind = "counting"

    def __init__(self, value):
        self.value, self.n = value, 0

    def get(self, ref):
        self.n += 1
        return self.value


class TestSecret(unittest.TestCase):
    def test_redacted_everywhere(self):
        s = sa.Secret(VALUE, REF)
        for text in (str(s), repr(s), f"{s}", "%s" % s, json.dumps({"k": str(s)})):
            self.assertNotIn(VALUE, text)
        self.assertEqual(s.reveal(), VALUE)
        self.assertTrue(s)

    def test_constant_time_equality(self):
        s = sa.Secret(VALUE)
        self.assertTrue(s.equals(VALUE))
        self.assertTrue(s == sa.Secret(VALUE))
        self.assertFalse(s == VALUE + "x")
        self.assertFalse(s.equals(None))
        with self.assertRaises(TypeError):
            hash(s)

    def test_refuses_pickle_and_len(self):
        with self.assertRaises(TypeError):
            pickle.dumps(sa.Secret(VALUE))
        with self.assertRaises(TypeError):
            len(sa.Secret(VALUE))


class TestResolver(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def resolver(self, *backends, ttl=300, clock=None):
        kw = {"clock": clock} if clock else {}
        return sa.Resolver(list(backends), "tenant-a", "dev", ttl, **kw)

    def test_env_backend_naming_rule(self):
        b = sa.EnvBackend(environ={"SECRET_TENANT_A_DEV_DB_PASSWORD": VALUE})
        self.assertEqual(b.var_name(sa.Ref.parse(REF)), "SECRET_TENANT_A_DEV_DB_PASSWORD")
        self.assertEqual(self.resolver(b).get_secret(REF).reveal(), VALUE)

    def test_order_first_hit_wins(self):
        r = self.resolver(sa.EnvBackend(environ={}), sa.EnvBackend(pattern="ALT_{NAME}", environ={"ALT_DB_PASSWORD": "two"}),
                          sa.EnvBackend(environ={"SECRET_TENANT_A_DEV_DB_PASSWORD": "three"}))
        self.assertEqual(r.get_secret(REF).reveal(), "two")

    def test_file_backend_nested_and_csi(self):
        d = self.tmp / "run" / "tenant-a" / "dev"
        d.mkdir(parents=True)
        (d / "db-password").write_text(VALUE + "\n", encoding="utf-8")
        self.assertEqual(self.resolver(sa.FileBackend(str(self.tmp / "run"))).get_secret(REF).reveal(), VALUE)
        csi = self.tmp / "csi"
        csi.mkdir()
        (csi / "db-password").write_text(VALUE, encoding="utf-8")
        self.assertEqual(self.resolver(sa.FileBackend(str(csi), layout="{name}")).get_secret(REF).reveal(), VALUE)

    def test_file_backend_traversal_refused(self):
        self.assertIsNone(sa.REF.match("secret://tenant-a/dev/../../etc/passwd"))
        b = sa.FileBackend(str(self.tmp), layout="../{name}")
        with self.assertRaises(sa.BackendError):
            self.resolver(b).get_secret(REF)

    def test_dotenv_local_only(self):
        f = self.tmp / ".env.secrets"
        f.write_text(f"SECRET_TENANT_A_DEV_DB_PASSWORD='{VALUE}'\n", encoding="utf-8")
        with self.assertRaises(sa.ConfigError):
            sa.DotenvBackend(str(f))
        with self.assertRaises(sa.ConfigError):
            sa.Resolver.from_config({"tenant": "tenant-a", "env": "dev", "backends": [{"type": "dotenv", "path": str(f)}]}, environ={})
        r = sa.Resolver.from_config({"tenant": "tenant-a", "env": "dev", "mode": "local",
                                     "backends": [{"type": "dotenv", "path": str(f)}]}, environ={})
        self.assertEqual(r.get_secret(REF).reveal(), VALUE)

    def test_fail_closed_missing(self):
        with self.assertRaises(sa.SecretNotFound):
            self.resolver(sa.EnvBackend(environ={})).get_secret(REF)

    def test_backend_error_does_not_fall_through_or_leak(self):
        later = Counting("stale")
        with self.assertRaises(sa.BackendError) as cm:
            self.resolver(Exploding(), later).get_secret(REF)
        self.assertEqual(later.n, 0)
        self.assertNotIn(VALUE, str(cm.exception))

    def test_cross_namespace_refused_before_any_backend(self):
        b = Counting(VALUE)
        r = self.resolver(b)
        for other in ("secret://tenant-b/dev/db-password", "secret://tenant-a/prod/db-password"):
            with self.assertRaises(sa.NamespaceError):
                r.get_secret(other)
        self.assertEqual(b.n, 0)

    def test_bad_ref(self):
        for bad in ("db-password", "secret://Tenant/dev/x", "secret://a/dev/", "secret://a/dev/-x"):
            with self.assertRaises(sa.ConfigError):
                self.resolver(Counting(VALUE)).get_secret(bad)

    def test_ttl_cache_memory_only(self):
        t = [0.0]
        b = Counting(VALUE)
        r = self.resolver(b, ttl=10, clock=lambda: t[0])
        r.get_secret(REF); r.get_secret(REF)
        self.assertEqual(b.n, 1)
        t[0] = 11
        r.get_secret(REF)
        self.assertEqual(b.n, 2)
        r.clear_cache(); r.get_secret(REF)
        self.assertEqual(b.n, 3)
        self.assertEqual(list(self.tmp.iterdir()), [])
        no_cache = self.resolver(b, ttl=0)
        no_cache.get_secret(REF); no_cache.get_secret(REF)
        self.assertEqual(b.n, 5)

    def test_unbound_resolver_refused(self):
        with self.assertRaises(sa.ConfigError):
            sa.Resolver.from_config({"backends": [{"type": "env"}]}, environ={})


class TestCheckCli(unittest.TestCase):
    def test_check_prints_status_only(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "run" / "tenant-a" / "dev").mkdir(parents=True)
        (tmp / "run" / "tenant-a" / "dev" / "db-password").write_text(VALUE, encoding="utf-8")
        cfg = {"tenant": "tenant-a", "env": "dev", "backends": [{"type": "file", "root": str(tmp / "run")}]}
        (tmp / "cfg.json").write_text(json.dumps(cfg), encoding="utf-8")
        (tmp / "names.json").write_text(json.dumps({"secrets": [REF, "secret://tenant-a/dev/missing",
                                                                "secret://tenant-a/prod/db-password"]}), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = sa.main(["--config", str(tmp / "cfg.json"), "--check", str(tmp / "names.json")])
        text = out.getvalue()
        self.assertEqual(rc, 1)
        self.assertIn("ok       " + REF, text)
        self.assertIn("missing  secret://tenant-a/dev/missing", text)
        self.assertIn("refused  secret://tenant-a/prod/db-password", text)
        self.assertNotIn(VALUE, text + err.getvalue())
        (tmp / "names.json").write_text(json.dumps([REF]), encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(sa.main(["--config", str(tmp / "cfg.json"), "--check", str(tmp / "names.json")]), 0)
        (tmp / "names.json").write_text("[]", encoding="utf-8")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(sa.main(["--config", str(tmp / "cfg.json"), "--check", str(tmp / "names.json")]), 2)

    def test_script_mode_loads_vendor_with_same_error_classes(self):
        # Run as __main__ with a vendor backend whose CLI is absent: must report "error", not crash.
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        cfg = {"tenant": "tenant-a", "env": "dev",
               "backends": [{"type": "vault-kv2", "addr": "http://127.0.0.1:1", "token_env": "NO_SUCH_TOKEN_VAR_FOR_TEST"}]}
        (tmp / "cfg.json").write_text(json.dumps(cfg), encoding="utf-8")
        (tmp / "names.json").write_text(json.dumps([REF]), encoding="utf-8")
        r = subprocess.run([sys.executable, "-B", str(MOD / "secret_adapter.py"), "--config", str(tmp / "cfg.json"),
                            "--check", str(tmp / "names.json")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("error", r.stdout)
        self.assertIn("NO_SUCH_TOKEN_VAR_FOR_TEST is not set", r.stdout)


class TestVendorBackends(unittest.TestCase):
    ref = sa.Ref.parse(REF)

    def test_aws_secretsmanager(self):
        cls = sa.load_vendor("aws-secretsmanager")
        run = FakeRunner((0, json.dumps(VALUE) + "\n", ""), (254, "", "An error occurred (ResourceNotFoundException)"),
                         (255, "", "An error occurred (AccessDeniedException) " + VALUE), (0, "null\n", ""))
        b = cls(region="us-east-1", profile="dev-profile", runner=run)
        self.assertEqual(b.get(self.ref), VALUE)
        self.assertEqual(run.calls[0], ["aws", "secretsmanager", "get-secret-value", "--secret-id", "tenant-a/dev/db-password",
                                        "--query", "SecretString", "--output", "json", "--region", "us-east-1",
                                        "--profile", "dev-profile"])
        self.assertIsNone(b.get(self.ref))
        with self.assertRaises(sa.BackendError) as cm:
            b.get(self.ref)
        self.assertNotIn(VALUE, str(cm.exception))
        with self.assertRaises(sa.BackendError):
            b.get(self.ref)

    def test_aws_ssm(self):
        run = FakeRunner((0, json.dumps(VALUE), ""), (254, "", "ParameterNotFound"))
        b = sa.load_vendor("aws-ssm")(runner=run)
        self.assertEqual(b.get(self.ref), VALUE)
        self.assertEqual(run.calls[0][:5], ["aws", "ssm", "get-parameter", "--name", "/tenant-a/dev/db-password"])
        self.assertIn("--with-decryption", run.calls[0])
        self.assertIsNone(b.get(self.ref))

    def test_unsafe_args_never_reach_runner(self):
        run = FakeRunner()
        with self.assertRaises(sa.ConfigError):
            sa.load_vendor("aws-secretsmanager")(region="--endpoint-url=https://attacker.example.com", runner=run)
        b = sa.load_vendor("aws-secretsmanager")(name_template="-{name}", runner=run)
        with self.assertRaises(sa.ConfigError):
            b.get(self.ref)
        self.assertEqual(run.calls, [])

    def test_azure_keyvault(self):
        run = FakeRunner((0, VALUE + "\n", ""), (3, "", "ERROR: (SecretNotFound) A secret with (name/id) was not found"),
                         (1, "", "ERROR: Please run 'az login' to setup account."))
        b = sa.load_vendor("azure-keyvault")(vault_template="kv-{tenant}-{env}", name_template="{name}", runner=run)
        self.assertEqual(b.get(self.ref), VALUE)
        self.assertEqual(run.calls[0], ["az", "keyvault", "secret", "show", "--vault-name", "kv-tenant-a-dev",
                                        "--name", "db-password", "--query", "value", "--output", "tsv"])
        self.assertIsNone(b.get(self.ref))
        with self.assertRaises(sa.BackendError):
            b.get(self.ref)
        with self.assertRaises(sa.ConfigError):
            sa.load_vendor("azure-keyvault")(runner=run)

    def test_gcp_secretmanager(self):
        run = FakeRunner((0, VALUE, ""), (1, "", "NOT_FOUND: Secret [x] not found"), (1, "", "PERMISSION_DENIED"))
        b = sa.load_vendor("gcp-secretmanager")(project="sample-project-01", runner=run)
        self.assertEqual(b.get(self.ref), VALUE)
        self.assertEqual(run.calls[0], ["gcloud", "secrets", "versions", "access", "latest",
                                        "--secret=tenant-a-dev-db-password", "--project=sample-project-01", "--quiet"])
        self.assertIsNone(b.get(self.ref))
        with self.assertRaises(sa.BackendError):
            b.get(self.ref)
        with self.assertRaises(sa.ConfigError):
            sa.load_vendor("gcp-secretmanager")(project="Bad_Project", runner=run)

    def test_vault_kv2(self):
        seen = []

        def http(url, headers, timeout, context):
            seen.append((url, dict(headers)))
            return replies.pop(0)
        replies = [(200, json.dumps({"data": {"data": {"value": VALUE}, "metadata": {"version": 3}}})), (404, ""),
                   (403, ""), (200, json.dumps({"data": {"data": {"value": "x"}, "metadata": {"deletion_time": "2026-01-01T00:00:00Z"}}})),
                   (200, "not json")]
        cls = sa.load_vendor("vault-kv2")
        b = cls(addr="https://vault.example.com:8200", namespace="team-a", http_get=http, environ={"VAULT_TOKEN": "tok-123"})
        self.assertEqual(b.get(self.ref), VALUE)
        self.assertEqual(seen[0][0], "https://vault.example.com:8200/v1/secret/data/tenant-a/dev/db-password")
        self.assertEqual(seen[0][1]["X-Vault-Token"], "tok-123")
        self.assertEqual(seen[0][1]["X-Vault-Namespace"], "team-a")
        self.assertIsNone(b.get(self.ref))
        with self.assertRaises(sa.BackendError):
            b.get(self.ref)
        self.assertIsNone(b.get(self.ref))
        with self.assertRaises(sa.BackendError):
            b.get(self.ref)

    def test_vault_refusals(self):
        cls = sa.load_vendor("vault-kv2")
        with self.assertRaises(sa.ConfigError):
            cls(addr="http://vault.example.com:8200")
        cls(addr="http://127.0.0.1:8200")  # loopback dev server is allowed
        b = cls(addr="https://vault.example.com", http_get=lambda *a: self.fail("no token, no call"), environ={})
        with self.assertRaises(sa.BackendError):
            b.get(self.ref)

    def test_vendor_through_resolver_via_config(self):
        r = sa.Resolver.from_config({"tenant": "tenant-a", "env": "dev",
                                     "backends": [{"type": "env"}, {"type": "aws-ssm", "runner": FakeRunner((0, json.dumps(VALUE), ""))}]},
                                    environ={})
        r.backends[0].environ = {}
        self.assertEqual(r.get_secret(REF).reveal(), VALUE)


if __name__ == "__main__":
    unittest.main()
