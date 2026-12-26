"""Offline tests for attest.py: determinism, verify, rebuild-check, provenance, optional ssh signing."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import attest  # noqa: E402


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*a, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="attest-test-")
        self.src = os.path.join(self.tmp, "src")
        os.makedirs(os.path.join(self.src, "pkg"))
        os.makedirs(os.path.join(self.src, "__pycache__"))
        self.write("pkg/app.py", "print('hello')\n")
        self.write("run.sh", "#!/bin/sh\necho run\n")
        self.write("__pycache__/app.cpython.pyc", "junk")
        self.write("requirements.txt", "requests==2.32.3 --hash=sha256:%s\nidna>=3\n" % ("a" * 64))
        self.write("package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {
            "": {"name": "x"},
            "node_modules/@scope/lib": {"version": "1.0.0", "license": "MIT"},
            "node_modules/devonly": {"version": "2.0.0", "dev": True}}}))
        self.env = mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "1700000000"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, text):
        with open(os.path.join(self.src, rel), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)


class TestBuild(Base):
    def test_tar_is_normalized(self):
        out = os.path.join(self.tmp, "dist", "app.tar.gz")
        quiet(attest.build, self.src, out, argv=["build"])
        with tarfile.open(out) as tar:
            members = tar.getmembers()
        names = [m.name for m in members]
        self.assertEqual(names, sorted(names))
        self.assertNotIn("__pycache__/app.cpython.pyc", names)
        for m in members:
            self.assertEqual((m.uid, m.gid, m.uname, m.gname, m.mtime), (0, 0, "", "", 1700000000))
        modes = {m.name: m.mode for m in members}
        self.assertEqual(modes["run.sh"], 0o755)
        self.assertEqual(modes["pkg/app.py"], 0o644)
        self.assertEqual(modes["pkg"], 0o755)
        with open(out, "rb") as fh:
            header = fh.read(10)
        self.assertEqual(header[4:8], b"\x00\x00\x00\x00")  # gzip mtime 0

    def test_outputs_and_provenance(self):
        out = os.path.join(self.tmp, "dist", "app.tar.gz")
        quiet(attest.build, self.src, out, argv=["build", "--x"])
        dist = os.path.dirname(out)
        with open(os.path.join(dist, "SHA256SUMS")) as fh:
            listed = [l.split()[1] for l in fh]
        self.assertEqual(listed, ["app.tar.gz", "provenance.json", "sbom.cdx.json"])
        with open(os.path.join(dist, "provenance.json")) as fh:
            prov = json.load(fh)
        self.assertEqual(prov["source_date_epoch_from"], "SOURCE_DATE_EPOCH")
        self.assertEqual(prov["argv"], ["build", "--x"])
        self.assertIn("pkg/app.py", prov["inputs"])
        self.assertEqual(prov["artifact"]["sha256"], attest.sha256_file(out))
        with open(os.path.join(dist, "sbom.cdx.json")) as fh:
            bom = json.load(fh)
        purls = [c["purl"] for c in bom["components"]]
        # supply-chain-check's SBOM also records the unpinned `idna>=3` (no version), and skips the dev package
        self.assertEqual(purls, ["pkg:npm/%40scope/lib@1.0.0", "pkg:pypi/idna", "pkg:pypi/requests@2.32.3"])
        self.assertEqual(bom["specVersion"], "1.5")
        self.assertEqual(bom["metadata"]["timestamp"], "2023-11-14T22:13:20Z")  # SOURCE_DATE_EPOCH

    def test_sbom_comes_from_supply_chain_check(self):
        marker = {"bomFormat": "CycloneDX", "specVersion": "1.5", "marker": "from-supply-chain-check"}
        mod = attest.sbom_module()
        with mock.patch.object(mod, "build", return_value=(marker, [])) as built:
            out = os.path.join(self.tmp, "dist", "app.tar.gz")
            quiet(attest.build, self.src, out, argv=[])
        with open(os.path.join(self.tmp, "dist", "sbom.cdx.json")) as fh:
            self.assertEqual(json.load(fh), marker)
        self.assertEqual(built.call_args.kwargs["epoch"], 1700000000)
        self.assertEqual(built.call_args.kwargs["only"], {"pkg/app.py", "run.sh", "requirements.txt", "package-lock.json"})
        for gone in ("sbom_components", "REQ_LINE"):
            self.assertFalse(hasattr(attest, gone), gone)

    def test_an_excluded_lockfile_is_not_in_the_sbom(self):
        self.write("pkg/requirements.txt", "flask==3.0.0\n")
        out = os.path.join(self.tmp, "dist", "app.tar.gz")
        quiet(attest.build, self.src, out, excludes=["pkg/requirements.txt"], argv=[])
        with open(os.path.join(self.tmp, "dist", "sbom.cdx.json")) as fh:
            purls = [c["purl"] for c in json.load(fh)["components"]]
        self.assertNotIn("pkg:pypi/flask@3.0.0", purls)
        self.assertIn("pkg:pypi/requests@2.32.3", purls)

    def test_an_unparseable_lockfile_in_an_excluded_path_is_ignored(self):
        os.makedirs(os.path.join(self.src, "skipme"))
        self.write("skipme/package-lock.json", "{not json")
        out = os.path.join(self.tmp, "dist", "a.tar.gz")
        code = quiet(attest.main, ["build", "--src", self.src, "--out", out, "--exclude", "skipme/*"])
        self.assertEqual(code, 0)

    def test_an_unpinned_requirement_is_in_the_attested_sbom(self):
        # the SBOM owner records `idna>=3` as a component with no version; the old inline copy skipped it
        out = os.path.join(self.tmp, "dist", "app.tar.gz")
        quiet(attest.build, self.src, out, argv=[])
        with open(os.path.join(self.tmp, "dist", "sbom.cdx.json")) as fh:
            comps = {c["purl"]: c for c in json.load(fh)["components"]}
        self.assertIn("pkg:pypi/idna", comps)
        self.assertNotIn("version", comps["pkg:pypi/idna"])

    def test_an_unparseable_lockfile_is_exit_2(self):
        self.write("package-lock.json", "{not json")
        code = quiet(attest.main, ["build", "--src", self.src, "--out", os.path.join(self.tmp, "dist", "a.tar.gz")])
        self.assertEqual(code, 2)

    def test_zip_deterministic(self):
        a = os.path.join(self.tmp, "a", "app.zip")
        b = os.path.join(self.tmp, "b", "app.zip")
        quiet(attest.build, self.src, a, argv=[])
        os.utime(os.path.join(self.src, "pkg", "app.py"), (1, 1))  # fs mtime must not matter
        quiet(attest.build, self.src, b, argv=[])
        self.assertEqual(attest.sha256_file(a), attest.sha256_file(b))
        with zipfile.ZipFile(a) as zf:
            info = zf.getinfo("run.sh")
        self.assertEqual(info.external_attr >> 16, 0o100755)

    def test_rebuild_check(self):
        same, ha, hb = quiet(attest.rebuild_check, self.src, "tar.gz")
        self.assertTrue(same)
        self.assertEqual(ha, hb)
        self.assertEqual(quiet(attest.main, ["rebuild-check", "--src", self.src, "--format", "zip"]), 0)

    def test_rebuild_check_detects_nondeterminism(self):
        real = attest.write_archive
        calls = []

        def flaky(src, files, out, mtime, prefix=""):
            calls.append(1)
            real(src, files, out, mtime + len(calls), prefix)
        with mock.patch.object(attest, "write_archive", flaky):
            same, _, _ = quiet(attest.rebuild_check, self.src)
        self.assertFalse(same)

    def test_bad_input(self):
        self.assertEqual(quiet(attest.main, ["build", "--src", self.src, "--out", "x.rar"]), 2)
        self.assertEqual(quiet(attest.main, ["build", "--src", os.path.join(self.tmp, "nope"),
                                             "--out", "x.tar.gz"]), 2)


class TestVerify(Base):
    def setUp(self):
        super().setUp()
        self.dist = os.path.join(self.tmp, "dist")
        quiet(attest.build, self.src, os.path.join(self.dist, "app.tar.gz"), argv=[])

    def test_clean(self):
        self.assertEqual(quiet(attest.main, ["verify", "--dir", self.dist, "--src", self.src]), 0)

    def test_tampered_artifact(self):
        with open(os.path.join(self.dist, "app.tar.gz"), "ab") as fh:
            fh.write(b"x")
        self.assertIn("MISMATCH app.tar.gz", quiet(attest.verify, self.dist))
        self.assertEqual(quiet(attest.main, ["verify", "--dir", self.dist]), 1)

    def test_source_drift(self):
        self.write("pkg/app.py", "print('changed')\n")
        self.write("pkg/new.py", "x = 1\n")
        problems = quiet(attest.verify, self.dist, self.src)
        self.assertIn("SOURCE CHANGED  pkg/app.py", problems)
        self.assertTrue(any(p.startswith("SOURCE NEW      pkg/new.py") for p in problems))

    def test_missing_sums_is_bad_input(self):
        os.remove(os.path.join(self.dist, "SHA256SUMS"))
        self.assertEqual(quiet(attest.main, ["verify", "--dir", self.dist]), 2)


def git_available():
    return shutil.which("git") is not None


@unittest.skipUnless(git_available(), "git not installed")
class TestGitProvenance(Base):
    def test_commit_time_and_dirty(self):
        env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_DATE="2026-01-02T03:04:05Z", GIT_COMMITTER_DATE="2026-01-02T03:04:05Z")
        env.pop("SOURCE_DATE_EPOCH", None)
        g = lambda *a: subprocess.run(["git", "-C", self.src, "-c", "user.name=builder",
                                       "-c", "user.email=builder@example.com", "-c", "commit.gpgsign=false"]
                                      + list(a), check=True, capture_output=True, env=env)
        g("init", "-q")
        g("add", "-A")
        g("commit", "-q", "-m", "init")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "1"}, clear=False):
            os.environ.pop("SOURCE_DATE_EPOCH", None)
            out = os.path.join(self.tmp, "dist", "app.tar.gz")
            _, prov = quiet(attest.build, self.src, out, argv=[])
            self.assertEqual(prov["source_date_epoch_from"], "git-commit-time")
            self.assertEqual(prov["source_date_epoch"], 1767323045)
            self.assertFalse(prov["source"]["dirty"])
            self.assertRegex(prov["source"]["commit"], r"^[0-9a-f]{40}$")
            self.assertRegex(prov["source"]["tree"], r"^[0-9a-f]{40}$")
            self.write("pkg/app.py", "dirty\n")
            _, prov = quiet(attest.build, self.src, out, argv=[])
            self.assertTrue(prov["source"]["dirty"])


@unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen not installed")
class TestSigning(Base):
    def test_sign_and_verify(self):
        key = os.path.join(self.tmp, "k")
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "release", "-f", key],
                       check=True, capture_output=True)
        with open(key + ".pub") as fh:
            pub = fh.read().strip()
        signers = os.path.join(self.tmp, "allowed_signers")
        with open(signers, "w", newline="\n") as fh:
            fh.write("release@example.com %s\n" % pub)
        dist = os.path.join(self.tmp, "dist")
        quiet(attest.build, self.src, os.path.join(dist, "app.tar.gz"), argv=[], sign_key=key)
        self.assertTrue(os.path.exists(os.path.join(dist, "SHA256SUMS.sig")))
        ok = ["verify", "--dir", dist, "--allowed-signers", signers, "--identity", "release@example.com"]
        self.assertEqual(quiet(attest.main, ok), 0)
        with open(os.path.join(dist, "SHA256SUMS"), "a", newline="\n") as fh:
            fh.write("\n")
        self.assertEqual(quiet(attest.main, ok), 1)


class TestSigningSkips(Base):
    def test_skip_when_missing(self):
        with mock.patch.object(attest.shutil, "which", return_value=None):
            self.assertIsNone(quiet(attest.sign_file, "x", "k"))
            self.assertIsNone(quiet(attest.verify_sig, "x", "s", "i"))
            dist = os.path.join(self.tmp, "dist")
            quiet(attest.build, self.src, os.path.join(dist, "a.tar.gz"), argv=[], sign_key="k")
            self.assertFalse(os.path.exists(os.path.join(dist, "SHA256SUMS.sig")))


if __name__ == "__main__":
    unittest.main()
