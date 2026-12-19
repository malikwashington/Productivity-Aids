import base64
import contextlib
import copy
import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import tf_bootstrap as tb  # noqa: E402

FX = HERE / "fixtures"
CFG = {
    "project": "demo", "backend": "s3", "tenants": ["t1", "t2"], "envs": ["dev", "prod"], "prod_envs": ["prod"],
    "state": {"default": {"region": "us-east-1"},
              "nonprod": {"bucket": "demo-state-nonprod"},
              "prod": {"bucket": "demo-state-prod", "kms_key_id": "alias/{project}-prod"}},
    "lock_platforms": ["linux_amd64", "windows_amd64"],
    "mirror": {"path": "/opt/tf/providers"},
}


def quiet(*args):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return tb.main(list(args))


def codes(findings):
    return sorted(f["code"] for f in findings)


class TestRender(unittest.TestCase):
    def test_one_state_per_tenant_env(self):
        files = tb.render(CFG)
        self.assertEqual(sorted(files), ["t1/dev/backend.hcl", "t1/prod/backend.hcl", "t2/dev/backend.hcl", "t2/prod/backend.hcl"])
        prod = files["t2/prod/backend.hcl"]
        self.assertIn('bucket               = "demo-state-prod"', prod)
        self.assertIn('key                  = "demo/t2/prod/terraform.tfstate"', prod)
        self.assertIn('kms_key_id           = "alias/demo-prod"', prod)
        self.assertIn("use_lockfile         = true", prod)
        self.assertIn("encrypt              = true", prod)
        self.assertIn('"demo-state-nonprod"', files["t1/dev/backend.hcl"])

    def test_prod_and_nonprod_never_share(self):
        cfg = copy.deepcopy(CFG)
        cfg["state"]["prod"]["bucket"] = "demo-state-nonprod"
        with self.assertRaises(tb.InputError):
            tb.render(cfg)
        cfg["allow_shared_state_location"] = True
        self.assertEqual(len(tb.render(cfg)), 4)

    def test_duplicate_key_rejected(self):
        cfg = copy.deepcopy(CFG)
        cfg["key_template"] = "{project}/{env}/terraform.tfstate"     # drops tenant
        with self.assertRaises(tb.InputError):
            tb.render(cfg)

    def test_placeholders_and_missing_keys(self):
        cfg = copy.deepcopy(CFG)
        cfg["state"]["default"]["region"] = "<region>"
        with self.assertRaises(tb.InputError):
            tb.render(cfg)
        cfg = copy.deepcopy(CFG)
        del cfg["state"]["default"]
        with self.assertRaises(tb.InputError):
            tb.render(cfg)

    def test_azurerm_and_gcs(self):
        az = {"project": "p", "backend": "azurerm", "tenants": ["t"], "envs": ["dev", "prod"],
              "state": {"default": {"container_name": "tfstate"},
                        "nonprod": {"resource_group_name": "rg-np", "storage_account_name": "stnp"},
                        "prod": {"resource_group_name": "rg-p", "storage_account_name": "stp"}}}
        f = tb.render(az)["t/prod/backend.hcl"]
        self.assertIn("use_azuread_auth     = true", f)
        self.assertIn('"stp"', f)
        g = {"project": "p", "backend": "gcs", "tenants": ["t"], "envs": ["prod"], "state": {"prod": {"bucket": "b"}}}
        self.assertIn('prefix               = "p/t/prod"', tb.render(g)["t/prod/backend.hcl"])

    def test_example_config_refuses_placeholders(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(quiet("render", "--config", str(ROOT / "tf-bootstrap.example.json"), "--out", d), 2)

    def test_cli_writes(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps(CFG))
            self.assertEqual(quiet("render", "--config", str(cfg), "--out", str(Path(d) / "envs")), 0)
            self.assertTrue((Path(d) / "envs" / "t1" / "prod" / "backend.hcl").is_file())


class TestHcl(unittest.TestCase):
    def test_strip_comments_respects_strings(self):
        self.assertEqual(tb.strip_comments('a = "x#y" # c\nb = 1 // d\n/* e */c'), 'a = "x#y" \nb = 1 \nc')

    def test_pins(self):
        for ok in ("1.9.8", "= 1.9.8", "~> 1.9", "~> 1.9.0"):
            self.assertTrue(tb.pin_ok(ok), ok)
        for bad in (">= 1.5", "> 1.0", "~> 1", "1.9", ">= 1.0, < 2.0", None, ""):
            self.assertFalse(tb.pin_ok(bad), bad)

    def test_satisfies(self):
        self.assertTrue(tb.satisfies("5.82.2", "~> 5.80"))
        self.assertFalse(tb.satisfies("6.0.0", "~> 5.80"))
        self.assertTrue(tb.satisfies("5.80.3", "~> 5.80.0"))
        self.assertFalse(tb.satisfies("5.81.0", "~> 5.80.0"))
        self.assertTrue(tb.satisfies("3.6.3", "3.6.3"))


class TestCheck(unittest.TestCase):
    def test_good(self):
        self.assertEqual(tb.check_dir(FX / "good", tb.DEFAULT_PLATFORMS), [])

    def test_loose(self):
        self.assertEqual(codes(tb.check_dir(FX / "loose", ["linux_amd64"])),
                         ["LOOSE_PROVIDER", "LOOSE_REQUIRED_VERSION", "NO_LOCK_FILE", "UNPINNED_PROVIDER"])

    def test_windows_only_lock(self):
        f = tb.check_dir(FX / "windows_lock", ["linux_amd64", "windows_amd64"])
        self.assertEqual(codes(f), ["LOCK_OUT_OF_RANGE", "PLATFORM_HASH_MISSING", "UNDECLARED_PROVIDER"])
        self.assertIn("-platform=linux_amd64", [x for x in f if x["code"] == "PLATFORM_HASH_MISSING"][0]["message"])
        self.assertEqual(quiet("check", "--dir", str(FX / "windows_lock")), 1)
        self.assertEqual(quiet("check", "--dir", str(FX / "good")), 0)
        self.assertEqual(quiet("check", "--dir", str(FX / "nope")), 2)

    def test_mirror_exact_platform_hashes(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            root, mirror = d / "root", d / "mirror"
            shutil.copytree(FX / "windows_lock", root)
            (root / ".terraform.lock.hcl").unlink()
            pkg_dir = mirror / "registry.terraform.io" / "hashicorp" / "aws"
            pkg_dir.mkdir(parents=True)
            hashes = []
            for plat in ("linux_amd64", "windows_amd64"):
                z = pkg_dir / f"terraform-provider-aws_5.80.1_{plat}.zip"
                with zipfile.ZipFile(z, "w") as zf:
                    zf.writestr(f"terraform-provider-aws_v5.80.1_{plat}", f"binary for {plat}")
                    zf.writestr("LICENSE.txt", "license")
                hashes.append(tb.h1_of_zip(z))
            lock = ('provider "registry.terraform.io/hashicorp/aws" {\n  version = "5.80.1"\n'
                    '  constraints = "~> 5.80.0"\n  hashes = [\n    "%s",\n  ]\n}\n')
            (root / ".terraform.lock.hcl").write_text(lock % hashes[1])            # windows only
            f = tb.check_dir(root, ["linux_amd64", "windows_amd64"], mirror)
            self.assertEqual(codes(f), ["PLATFORM_HASH_MISSING"])
            self.assertIn("linux_amd64", f[0]["message"])
            (root / ".terraform.lock.hcl").write_text(lock % '",\n    "'.join(hashes))
            self.assertEqual(tb.check_dir(root, ["linux_amd64", "windows_amd64"], mirror), [])
            self.assertEqual(codes(tb.check_dir(root, ["darwin_arm64"], mirror)), ["MIRROR_MISSING"])

    def test_h1_algorithm(self):
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / "p.zip"
            with zipfile.ZipFile(z, "w") as zf:
                zf.writestr("b", "2")
                zf.writestr("a", "1")
            summary = "".join(f"{hashlib.sha256(c.encode()).hexdigest()}  {n}\n" for n, c in (("a", "1"), ("b", "2")))
            want = "h1:" + base64.b64encode(hashlib.sha256(summary.encode()).digest()).decode()
            self.assertEqual(tb.h1_of_zip(z), want)


class TestMirror(unittest.TestCase):
    def test_files(self):
        files = tb.mirror_files(CFG)
        rc = files["terraform.rc"]
        self.assertIn("filesystem_mirror", rc)
        self.assertIn('"/opt/tf/providers"', rc)
        self.assertNotIn("direct", rc.split("provider_installation", 1)[1])
        self.assertIn("providers mirror -platform=linux_amd64 -platform=windows_amd64", files["mirror.sh"])
        self.assertIn("providers lock -fs-mirror", files["mirror.sh"])
        self.assertIn("'-platform=windows_amd64'", files["mirror.ps1"])
        cfg = copy.deepcopy(CFG)
        cfg["mirror"]["allow_direct"] = True
        self.assertIn("direct {", tb.mirror_files(cfg)["terraform.rc"])

    def test_requires_path(self):
        cfg = copy.deepcopy(CFG)
        del cfg["mirror"]
        with self.assertRaises(tb.InputError):
            tb.mirror_files(cfg)


class TestVendorTerraform(unittest.TestCase):
    def test_vendor_roots_are_pinned(self):
        for v in ("aws", "azure", "gcp"):
            d = ROOT / v
            self.assertTrue((d / "layout.md").is_file(), v)
            text = "\n".join(tb.strip_comments(p.read_text(encoding="utf-8")) for p in d.glob("*.tf"))
            tblocks = tb.blocks(text, "terraform")
            self.assertTrue(tblocks, v)
            rv = [tb.attr(b, "required_version") for _, b in tblocks if tb.attr(b, "required_version")]
            self.assertTrue(rv and tb.pin_ok(rv[0]), v)
            for _, b in tblocks:
                for _, rp in tb.blocks(b, "required_providers"):
                    for name, p in tb.parse_required_providers(rp).items():
                        self.assertTrue(tb.pin_ok(p["version"]), f"{v}:{name}")


if __name__ == "__main__":
    unittest.main()
