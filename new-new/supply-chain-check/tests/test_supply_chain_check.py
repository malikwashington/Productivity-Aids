"""Offline tests for supply-chain-check, driven by the fixture trees in tests/fixtures/."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import license_check  # noqa: E402
import lockfiles  # noqa: E402
import mirror_manifest  # noqa: E402
import pin_check  # noqa: E402
import sbom  # noqa: E402

FX = os.path.join(HERE, "fixtures")
DIRTY = os.path.join(FX, "dirty")
CLEAN = os.path.join(FX, "clean")


def run(fn, argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fn(argv)
    return code, out.getvalue(), err.getvalue()


class TestLockfiles(unittest.TestCase):
    def test_requirements_continuation_and_hash(self):
        comps = lockfiles.parse_requirements(lockfiles.read_text(os.path.join(DIRTY, "requirements.txt")))
        by = {c["name"]: c for c in comps}
        self.assertEqual(by["requests"]["version"], "2.32.3")
        self.assertEqual(by["requests"]["hashes"][0]["content"], "a" * 64)
        self.assertIsNone(by["flask"]["version"])
        self.assertNotIn("other.txt", by)

    def test_poetry_lock(self):
        comps = lockfiles.parse_poetry_lock(lockfiles.read_text(os.path.join(DIRTY, "py2", "poetry.lock")))
        self.assertEqual([(c["name"], c["version"]) for c in comps], [("attrs", "23.2.0"), ("six", "1.16.0")])
        self.assertEqual(len(comps[0]["hashes"]), 2)

    def test_package_lock_v3_and_v1(self):
        comps = lockfiles.parse_package_lock(lockfiles.read_text(os.path.join(DIRTY, "package-lock.json")))
        names = {c["name"]: c for c in comps}
        self.assertEqual(names["@scope/util"]["purl"], "pkg:npm/%40scope/util@2.0.1")
        self.assertTrue(names["dev-tool"]["dev"])
        v1 = json.dumps({"lockfileVersion": 1, "dependencies": {
            "a": {"version": "1.0.0", "integrity": "sha512-x", "dependencies": {"b": {"version": "2.0.0"}}}}})
        self.assertEqual([(c["name"], c["version"]) for c in lockfiles.parse_package_lock(v1)],
                         [("a", "1.0.0"), ("b", "2.0.0")])

    def test_csproj_pom_terraform(self):
        cs = lockfiles.parse_csproj(lockfiles.read_text(os.path.join(DIRTY, "dotnet", "App.csproj")))
        self.assertEqual({(c["name"], c["version"]) for c in cs}, {("Serilog", "3.1.1"), ("Polly", "8.4.0")})
        pom = lockfiles.parse_pom(lockfiles.read_text(os.path.join(DIRTY, "java", "pom.xml")))
        self.assertIn(("com.fasterxml.jackson.core:jackson-databind", "2.17.1"),
                      {(c["name"], c["version"]) for c in pom})
        tf = lockfiles.parse_terraform_lock(lockfiles.read_text(os.path.join(CLEAN, "infra", ".terraform.lock.hcl")))
        self.assertEqual([(c["name"], c["version"]) for c in tf],
                         [("hashicorp/aws", "5.40.0"), ("hashicorp/random", "3.6.2")])
        self.assertIn("h1:abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG=", tf[0]["tf_hashes"])


class TestPinCheck(unittest.TestCase):
    def rules(self, root, strict=False, **kw):
        return [(f["path"], f["rule"]) for f in pin_check.scan(root, strict=strict, **kw)]

    def test_dirty_finds_every_rule(self):
        got = self.rules(DIRTY)
        for expected in [
            (".github/workflows/ci.yml", "gha-unpinned"),
            ("Dockerfile", "docker-from-unpinned"),
            ("requirements.txt", "req-unpinned"),
            ("web/package.json", "npm-no-lockfile"),
            ("package-lock.json", "npm-no-integrity"),
            ("package-lock.json", "npm-registry"),
            ("infra/main.tf", "tf-provider-version"),
            ("infra/main.tf", "tf-no-lockfile"),
            ("chart/Chart.yaml", "helm-dep-version"),
            ("dotnet/App.csproj", "dotnet-no-lockfile"),
        ]:
            self.assertIn(expected, got)
        # pinned SHA, local action, stage reference and ~> constraint are NOT findings
        self.assertEqual(got.count((".github/workflows/ci.yml", "gha-unpinned")), 2)
        self.assertEqual(got.count(("Dockerfile", "docker-from-unpinned")), 1)
        self.assertEqual(got.count(("infra/main.tf", "tf-provider-version")), 2)
        self.assertEqual(got.count(("chart/Chart.yaml", "helm-dep-version")), 2)

    def test_strict_requires_hashes(self):
        self.assertNotIn(("requirements.txt", "req-no-hash"), self.rules(DIRTY))
        self.assertIn(("requirements.txt", "req-no-hash"), self.rules(DIRTY, strict=True))

    def test_allowed_registry_and_ignores(self):
        got = self.rules(DIRTY, registries=["registry.npmjs.org", "packages.example.net"],
                         ignore_paths=["^chart/"], ignore_rules=["dotnet-no-lockfile"])
        self.assertNotIn(("package-lock.json", "npm-registry"), got)
        self.assertFalse(any(p.startswith("chart/") for p, _ in got))
        self.assertNotIn(("dotnet/App.csproj", "dotnet-no-lockfile"), got)

    def test_clean_exit_zero_dirty_exit_one(self):
        self.assertEqual(run(pin_check.main, ["--root", CLEAN, "--strict"])[0], 0)
        code, out, _ = run(pin_check.main, ["--root", DIRTY])
        self.assertEqual(code, 1)
        self.assertRegex(out, r"(?m)^Dockerfile:1 docker-from-unpinned ")

    def test_bad_input_exit_two(self):
        self.assertEqual(run(pin_check.main, ["--root", os.path.join(FX, "nope")])[0], 2)


class TestSbom(unittest.TestCase):
    def test_generate_is_cyclonedx_and_deterministic(self):
        a, _ = sbom.build(DIRTY, "app", "1.0.0")
        b, _ = sbom.build(DIRTY, "app", "1.0.0")
        self.assertEqual(json.dumps(a), json.dumps(b))
        self.assertEqual(a["specVersion"], "1.5")
        purls = [c["purl"] for c in a["components"]]
        self.assertIn("pkg:nuget/Polly@8.4.0", purls)
        self.assertIn("pkg:maven/junit/junit@4.13.2", purls)
        self.assertNotIn("pkg:npm/dev-tool@3.0.0", purls)  # dev dropped by default
        left = [c for c in a["components"] if c["name"] == "left-pad"][0]
        self.assertEqual(left["hashes"][0]["alg"], "SHA-512")
        self.assertEqual(left["licenses"], [{"license": {"id": "WTFPL"}}])
        tf, _ = sbom.build(CLEAN)
        self.assertIn("pkg:terraform/hashicorp/aws@5.40.0", [c["purl"] for c in tf["components"]])

    def test_diff(self):
        tmp = tempfile.mkdtemp()
        try:
            old, _ = sbom.build(CLEAN)
            new = json.loads(json.dumps(old))
            new["components"] = [c for c in new["components"] if "idna" not in c["purl"]]
            for c in new["components"]:
                if c["name"] == "requests":
                    c["version"], c["purl"] = "2.33.0", "pkg:pypi/requests@2.33.0"
            new["components"].append({"type": "library", "name": "extra", "version": "1.0",
                                      "purl": "pkg:pypi/extra@1.0"})
            res = sbom.diff(old, new)
            self.assertEqual(res["added"], ["pkg:pypi/extra@1.0"])
            self.assertEqual(res["removed"], ["pkg:pypi/idna@3.7"])
            self.assertEqual(res["changed"], [{"name": "pkg:pypi/requests", "from": "2.32.3", "to": "2.33.0"}])
            po, pn = os.path.join(tmp, "o.json"), os.path.join(tmp, "n.json")
            for p, d in ((po, old), (pn, new)):
                with open(p, "w") as fh:
                    json.dump(d, fh)
            self.assertEqual(run(sbom.main, ["diff", po, pn])[0], 0)
            self.assertEqual(run(sbom.main, ["diff", po, pn, "--fail-on-change"])[0], 1)
            self.assertEqual(run(sbom.main, ["diff", po, po, "--fail-on-change"])[0], 0)
        finally:
            shutil.rmtree(tmp)


class TestLicense(unittest.TestCase):
    def test_spdx_expressions(self):
        allow, deny = {"MIT", "Apache-2.0"}, {"GPL-3.0-only"}
        ev = license_check.evaluate
        self.assertEqual(ev("MIT OR GPL-3.0-only", allow, deny), "allow")
        self.assertEqual(ev("MIT AND GPL-3.0-only", allow, deny), "deny")
        self.assertEqual(ev("(MIT AND Apache-2.0)", allow, deny), "allow")
        self.assertEqual(ev("Apache-2.0 WITH LLVM-exception", allow, deny), "allow")
        self.assertEqual(ev("Zlib", allow, deny), "unknown")
        self.assertEqual(ev(None, allow, deny), "unknown")

    def test_policy_with_waivers(self):
        argv = ["--config", os.path.join(FX, "policy.json"), "--root", DIRTY,
                "--licenses-csv", os.path.join(FX, "licenses.csv"), "--today", "2026-12-18"]
        code, out, _ = run(license_check.main, argv)
        self.assertEqual(code, 1)
        self.assertIn("WAIVER-EXPIRED  closedlib@1.0", out)
        self.assertIn("WAIVED          left-pad@1.3.0", out)
        self.assertIn("DENY            no-integrity@0.1.0", out)
        self.assertNotIn("oddlib", out)  # MIT OR GPL-2.0-only passes on the MIT branch
        # after the left-pad waiver expires it fails too
        code, out, _ = run(license_check.main, argv[:-1] + ["2027-02-01"])
        self.assertIn("WAIVER-EXPIRED  left-pad@1.3.0", out)

    def test_bad_config_exit_two(self):
        tmp = tempfile.mkdtemp()
        try:
            p = os.path.join(tmp, "c.json")
            with open(p, "w") as fh:
                json.dump({"license": {"allow": [], "waivers": [{"package": "x"}]}}, fh)
            self.assertEqual(run(license_check.main, ["--config", p, "--root", DIRTY])[0], 2)
        finally:
            shutil.rmtree(tmp)


class TestMirror(unittest.TestCase):
    def test_collect(self):
        items, unpinned, _ = mirror_manifest.collect(DIRTY)
        coords = [mirror_manifest.coordinate(i) for i in items]
        self.assertIn("requests==2.32.3", coords)
        self.assertIn("@scope/util@2.0.1", coords)
        self.assertIn("junit:junit:4.13.2", coords)
        self.assertNotIn("dev-tool@3.0.0", coords)
        self.assertEqual(sorted(u["name"] for u in unpinned), ["flask", "numpy"])
        items, _, _ = mirror_manifest.collect(CLEAN, ecosystems={"terraform"})
        self.assertEqual(items[0]["address"], "registry.terraform.io/hashicorp/aws")
        self.assertTrue(any(h.startswith("h1:") for h in items[0]["hashes"]))

    def test_exit_codes_and_formats(self):
        self.assertEqual(run(mirror_manifest.main, ["--root", DIRTY])[0], 1)
        code, out, _ = run(mirror_manifest.main, ["--root", CLEAN, "--format", "json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["unpinned"], [])
        code, out, _ = run(mirror_manifest.main, ["--root", CLEAN, "--format", "csv"])
        self.assertTrue(out.startswith("ecosystem,coordinate"))


if __name__ == "__main__":
    unittest.main()
