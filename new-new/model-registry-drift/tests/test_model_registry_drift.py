"""Offline, deterministic tests for model-registry-drift. Stats are checked against hand-computed values."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import drift  # noqa: E402
import model_registry as mr  # noqa: E402
import model_registry_drift as dispatch  # noqa: E402
import serve_stub  # noqa: E402


def quiet(fn, *a, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fn(*a, **kw)
    return rc, out.getvalue(), err.getvalue()


class StatsTests(unittest.TestCase):
    def test_psi_hand_computed(self):
        # shares 0.5/0.5 -> 0.4/0.6: (-.1)ln(.8) + (.1)ln(1.2)
        expected = -0.1 * math.log(0.8) + 0.1 * math.log(1.2)
        self.assertAlmostEqual(drift.psi_from_counts([50, 50], [40, 60]), expected, places=12)
        self.assertAlmostEqual(expected, 0.0405465, places=6)

    def test_psi_identical_is_zero_and_empty_bin_finite(self):
        self.assertEqual(drift.psi_from_counts([10, 20, 30], [1, 2, 3]), 0.0)
        v = drift.psi_from_counts([50, 50], [100, 0])
        self.assertTrue(math.isfinite(v) and v > 1)

    def test_quantile_matches_linear_interpolation(self):
        self.assertEqual(drift.quantile([1, 2, 3, 4], 0.5), 2.5)
        self.assertEqual(drift.bin_edges([1, 2, 3, 4], 2), [2.5])
        self.assertEqual(drift.bin_edges([0, 10], 4, "equal"), [2.5, 5.0, 7.5])
        self.assertEqual(drift.bin_edges([1, 1, 1, 1], 4), [1])  # ties collapse

    def test_bucketize(self):
        self.assertEqual(drift.bucketize([1, 2.5, 3, 4], [2.5]), [2, 2])

    def test_ks_statistic_hand_computed(self):
        self.assertAlmostEqual(drift.ks_statistic([1, 2, 3, 4], [3, 4, 5, 6]), 0.5)
        self.assertEqual(drift.ks_statistic([1, 2, 3], [1, 2, 3]), 0.0)
        self.assertEqual(drift.ks_statistic([1, 2], [5, 6]), 1.0)

    def test_ks_pvalue_bounds_and_reference(self):
        self.assertEqual(drift.ks_pvalue(0.0, 100, 100), 1.0)
        # lambda = (sqrt(50)+0.12+0.11/sqrt(50))*0.2 ; Q = 2*sum(-1)^(j-1) exp(-2 j^2 lam^2)
        en = math.sqrt(50)
        lam = (en + 0.12 + 0.11 / en) * 0.2
        ref = 2 * sum((-1) ** (j - 1) * math.exp(-2 * j * j * lam * lam) for j in range(1, 50))
        self.assertAlmostEqual(drift.ks_pvalue(0.2, 100, 100), ref, places=10)
        self.assertTrue(0.02 < ref < 0.05)  # scipy's asymptotic value for this case is ~0.03

    def test_chi_square_hand_computed(self):
        stat, dof, p = drift.chi_square({"a": 30, "b": 70}, {"a": 50, "b": 50})
        self.assertAlmostEqual(stat, 25 / 3, places=10)  # 5 + 10/3
        self.assertEqual(dof, 1)
        self.assertAlmostEqual(p, math.erfc(math.sqrt(stat / 2)), places=10)

    def test_chi2_sf_dof2_is_exp(self):
        for x in (0.5, 3.0, 12.0):
            self.assertAlmostEqual(drift.chi2_sf(x, 2), math.exp(-x / 2), places=10)
        self.assertAlmostEqual(drift.chi2_sf(3.841458820694124, 1), 0.05, places=8)

    def test_infer_kind_and_null_rate(self):
        self.assertEqual(drift.infer_kind(["1", "2.5", None]), "numeric")
        self.assertEqual(drift.infer_kind(["1", "x"]), "categorical")
        self.assertEqual(drift.null_rate(["1", None, None, "2"]), 0.5)


class DriftCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def csv(self, name, rows):
        p = self.tmp / name
        p.write_text("\n".join(rows) + "\n", encoding="utf-8")
        return str(p)

    def test_example_samples(self):
        ex = HERE / "example"
        rc, out, _ = quiet(drift.main, ["compare", "--baseline", str(ex / "baseline.csv"),
                                        "--current", str(ex / "current_stable.csv"), "--config", str(ex / "config.json")])
        self.assertEqual(rc, 0, out)
        js = self.tmp / "r.json"
        rc, out, _ = quiet(drift.main, ["compare", "--baseline", str(ex / "baseline.csv"),
                                        "--current", str(ex / "current_drifted.csv"), "--config", str(ex / "config.json"),
                                        "--json", str(js)])
        self.assertEqual(rc, 1)
        rep = json.loads(js.read_text())
        self.assertEqual(rep["schema"]["added"], ["region"])
        self.assertIn("tenure_months", rep["features_drifted"])
        self.assertIn("DRIFT", out)

    def test_schema_and_null_and_per_feature_override(self):
        b = self.csv("b.csv", ["x,c,gone"] + [f"{i},a,1" for i in range(20)])
        c = self.csv("c.csv", ["x,c"] + [f"{i}," for i in range(20)])
        rc, out, _ = quiet(drift.main, ["compare", "--baseline", b, "--current", c])
        self.assertEqual(rc, 1)
        self.assertIn("removed: gone", out)
        self.assertIn("null_rate_delta 1.0 > 0.05", out)
        cfg = self.tmp / "cfg.json"
        cfg.write_text(json.dumps({"drift": {"schema_change_fails": False, "ignore": ["gone"],
                                             "features": {"c": {"null_rate_delta": None, "chi2_pvalue": None, "psi": None}}}}))
        rc, out, _ = quiet(drift.main, ["compare", "--baseline", b, "--current", c, "--config", str(cfg)])
        self.assertEqual(rc, 0, out)

    def test_bad_input_exit_2(self):
        rc, _, err = quiet(drift.main, ["compare", "--baseline", str(self.tmp / "nope.csv"), "--current", "x.csv"])
        self.assertEqual(rc, 2)
        self.assertIn("not found", err)
        self.assertEqual(quiet(drift.main, ["bogus"])[0], 2)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        ex = HERE / "example"
        for f in ("model.json", "metrics.json", "params.json", "baseline.csv"):
            shutil.copy(ex / f, self.tmp / f)
        cfg = json.loads((ex / "config.json").read_text())
        self.cfg = self.tmp / "config.json"
        self.cfg.write_text(json.dumps(cfg))
        self.t = str(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def reg(self, *args):
        return quiet(mr.main, list(args))

    def register(self, version="1", metrics="metrics.json"):
        return self.reg("register", "--config", str(self.cfg), "--name", "churn", "--version", version,
                        "--artifact", f"{self.t}/model.json", "--data", f"{self.t}/baseline.csv",
                        "--metrics", f"{self.t}/{metrics}", "--params", f"{self.t}/params.json",
                        "--owner-role", "model-owner")

    def registry(self):
        return json.loads((self.tmp / "registry.json").read_text())

    def test_register_records_hashes_and_profile(self):
        rc, out, err = self.register()
        self.assertEqual(rc, 0, err)
        e = self.registry()["models"]["churn"]["versions"]["1"]
        self.assertEqual(e["artifact"]["sha256"], hashlib.sha256((self.tmp / "model.json").read_bytes()).hexdigest())
        prof = e["data_fingerprint"]["files"][0]["profile"]
        self.assertEqual(prof["rows"], 400)
        self.assertIn("usage_score", prof["null_counts"])
        self.assertEqual(e["stage"], "none")
        # immutable versions
        self.assertEqual(self.register()[0], 2)

    def test_promotion_gates_and_attribution(self):
        self.register()
        args = ["promote", "--config", str(self.cfg), "--name", "churn", "--version", "1"]
        rc, out, _ = self.reg(*args, "--stage", "prod", "--by", "release-approver")
        self.assertEqual(rc, 1)
        self.assertIn("prod requires staging first", out)
        self.assertEqual(self.reg(*args, "--stage", "staging", "--by", "release-approver")[0], 0)
        self.assertEqual(self.reg(*args, "--stage", "prod", "--by", "release-approver", "--note", "cab ok")[0], 0)
        e = self.registry()["models"]["churn"]["versions"]["1"]
        self.assertEqual(e["stage"], "prod")
        events = [(h["event"], h.get("stage"), h.get("by")) for h in e["history"]]
        self.assertIn(("promoted", "prod", "release-approver"), events)
        self.assertIn(("promotion_refused", "prod", "release-approver"), events)

    def test_metrics_below_threshold_refused(self):
        (self.tmp / "weak.json").write_text(json.dumps({"auc": 0.6, "calibration_error": 0.2}))
        self.register("2", "weak.json")
        rc, out, _ = self.reg("promote", "--config", str(self.cfg), "--name", "churn", "--version", "2",
                              "--stage", "staging", "--by", "release-approver")
        self.assertEqual(rc, 1)
        self.assertIn("auc: 0.6 < min 0.7", out)
        self.assertIn("calibration_error: 0.2 > max 0.1", out)

    def test_missing_metric_and_ungated_stage(self):
        self.assertEqual(mr.check_thresholds({}, {"auc": {"min": 0.5}}), ["auc: missing (required by threshold)"])
        cfg = json.loads(self.cfg.read_text())
        del cfg["promotion"]["staging"]
        self.cfg.write_text(json.dumps(cfg))
        self.register()
        rc, _, err = self.reg("promote", "--config", str(self.cfg), "--name", "churn", "--version", "1",
                              "--stage", "staging", "--by", "x")
        self.assertEqual(rc, 2)
        self.assertIn("ungated", err)

    def test_new_prod_archives_old(self):
        self.register("1")
        self.register("2")
        for v in ("1", "2"):
            for s in ("staging", "prod"):
                self.assertEqual(self.reg("promote", "--config", str(self.cfg), "--name", "churn", "--version", v,
                                          "--stage", s, "--by", "release-approver")[0], 0)
        vs = self.registry()["models"]["churn"]["versions"]
        self.assertEqual((vs["1"]["stage"], vs["2"]["stage"]), ("archived", "prod"))

    def test_verify_hash(self):
        self.register()
        self.reg("promote", "--config", str(self.cfg), "--name", "churn", "--version", "1", "--stage", "staging", "--by", "r")
        good = hashlib.sha256((self.tmp / "model.json").read_bytes()).hexdigest()
        base = ["verify", "--config", str(self.cfg), "--name", "churn"]
        self.assertEqual(self.reg(*base, "--version", "1", "--deployed-hash", good)[0], 0)
        self.assertEqual(self.reg(*base, "--stage", "staging", "--deployed-file", f"{self.t}/model.json")[0], 0)
        self.assertEqual(self.reg(*base, "--version", "1", "--deployed-hash", "0" * 64)[0], 1)
        self.assertEqual(self.reg(*base, "--version", "1", "--deployed-hash", "abc")[0], 2)
        self.assertEqual(self.reg(*base, "--stage", "prod", "--deployed-hash", good)[0], 2)

    def test_card(self):
        self.register()
        out_md = self.tmp / "CARD.md"
        rc, _, _ = self.reg("card", "--config", str(self.cfg), "--name", "churn", "--version", "1", "--out", str(out_md))
        self.assertEqual(rc, 0)
        text = out_md.read_text()
        self.assertIn("# Model card: churn v1", text)
        self.assertIn("| auc | 0.81 | min 0.7 | min 0.78 |", text)
        self.assertIn("baseline.csv", text)

    def test_export_presets_render_and_not_executed(self):
        self.register()
        for vendor in ("mlflow", "sagemaker", "vertex", "azure-ml"):
            rc, out, err = self.reg("export", "--config", str(self.cfg), "--name", "churn", "--version", "1",
                                    "--vendor", vendor)
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            self.assertFalse(data["executed"])
            self.assertNotIn("{{", out)
            self.assertIn("NOT EXECUTED", err)
        with self.assertRaises(mr.BadInput):
            mr.render_strict(["{{nope}}"], {})

    def test_bad_config(self):
        bad = self.tmp / "bad.json"
        bad.write_text(json.dumps({"promotion": {"qa": {}}}))
        self.assertEqual(self.reg("list", "--config", str(bad))[0], 2)
        self.assertEqual(self.reg("list", "--config", str(self.tmp / "missing.json"))[0], 2)

    def test_dispatcher(self):
        self.register()
        rc, out, _ = quiet(dispatch.main, ["registry", "list", "--config", str(self.cfg)])
        self.assertEqual(rc, 0)
        self.assertIn("churn\tv1\tnone", out)
        self.assertEqual(quiet(dispatch.main, ["nothing"])[0], 2)


class ServeStubTests(unittest.TestCase):
    def test_predict_local(self):
        srv = serve_stub.make_server(str(HERE / "example" / "model.json"), "127.0.0.1", 0)
        srv.RequestHandlerClass.log_message = lambda *a: None
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            port = srv.server_port
            req = urllib.request.Request(f"http://127.0.0.1:{port}/predict", method="POST",
                                         data=json.dumps({"features": {"tenure_months": 0, "usage_score": 0}}).encode())
            body = json.loads(urllib.request.urlopen(req, timeout=5).read())
            self.assertAlmostEqual(body["predictions"][0], 1 / (1 + math.exp(0.3)), places=12)
            self.assertTrue(body["demo"])
            health = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5).read())
            self.assertEqual(health["model_sha256"],
                             hashlib.sha256((HERE / "example" / "model.json").read_bytes()).hexdigest())
            bad = urllib.request.Request(f"http://127.0.0.1:{port}/predict", method="POST",
                                         data=json.dumps({"features": {}}).encode())
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(bad, timeout=5)
            self.assertEqual(cm.exception.code, 400)
            cm.exception.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_rejects_non_linear(self):
        with self.assertRaises(ValueError):
            serve_stub.LinearModel({"type": "pickle"})


if __name__ == "__main__":
    unittest.main()
