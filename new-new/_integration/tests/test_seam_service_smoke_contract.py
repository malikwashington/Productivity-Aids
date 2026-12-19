"""Seam i: the Python service-skeleton, started on an ephemeral 127.0.0.1 port, is probed by
smoke-probe (probes generated from the skeleton's own OpenAPI contract, plus a /version probe that
pins the deployed commit) and validated live by contract-check against the same contract."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
SERVICE = KIT / "service-skeleton" / "python" / "service.py"
SPEC = KIT / "service-skeleton" / "contract.openapi.json"
SMOKE = KIT / "smoke-probe" / "smoke_probe.py"
CONTRACT = KIT / "contract-check" / "contract_check.py"
COMMIT = "0123abc"


def run(*argv, env=None):
    return subprocess.run([sys.executable, "-B", *map(str, argv)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120, env=env)


@unittest.skipUnless(SERVICE.is_file() and SPEC.is_file() and SMOKE.is_file() and CONTRACT.is_file(),
                     "service-skeleton, smoke-probe or contract-check missing")
class ServiceSmokeContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        env = dict(os.environ, SERVICE_HOST="127.0.0.1", SERVICE_COMMIT=COMMIT, PYTHONDONTWRITEBYTECODE="1")
        cls.proc = subprocess.Popen([sys.executable, "-B", str(SERVICE), "--port", "0"], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", env=env)
        cls.port = None
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and cls.port is None:
            line = cls.proc.stdout.readline()
            if not line:
                break
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("event") == "startup":
                cls.port = rec["port"]
        if cls.port is None:
            cls.proc.kill()
            raise RuntimeError("service-skeleton did not report a port")
        cls.base = f"http://127.0.0.1:{cls.port}"
        # keep draining the access log so a full pipe can never stall the service
        threading.Thread(target=lambda: [None for _ in cls.proc.stdout], daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(10)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_smoke_probes_from_the_contract_pass(self):
        probes = self.tmp / "probes.json"
        r = run(SMOKE, "from-openapi", SPEC, "--base-url", self.base, "--out", probes)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cfg = json.loads(probes.read_text(encoding="utf-8"))
        names = {p["name"] for p in cfg["probes"]}
        self.assertTrue({"healthz", "readyz", "version"} <= names, names)
        cfg["probes"].append({"name": "deployed-commit", "type": "version", "url": self.base + "/version",
                              "path": "$.commit", "expect_digest": COMMIT})
        probes.write_text(json.dumps(cfg), encoding="utf-8")
        r = run(SMOKE, "run", "--config", probes, "--junit", self.tmp / "smoke.xml")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.tmp / "smoke.xml").is_file())
        cfg["probes"][-1]["expect_digest"] = "fffffff"
        probes.write_text(json.dumps(cfg), encoding="utf-8")
        self.assertEqual(run(SMOKE, "run", "--config", probes, "--only", "deployed-commit").returncode, 1)

    def test_contract_check_live(self):
        cases = {"cases": [
            {"name": "healthz", "request_path": "/healthz", "method": "get", "status": 200},
            {"name": "readyz", "request_path": "/readyz", "method": "get", "status": 200},
            {"name": "version", "request_path": "/version", "method": "get", "status": 200},
            {"name": "list", "request_path": "/api/v1/items", "method": "get", "status": 200},
            {"name": "missing", "request_path": "/api/v1/items/999", "path": "/api/v1/items/{id}",
             "method": "get", "status": 404}]}
        p = self.tmp / "cases.json"
        p.write_text(json.dumps(cases), encoding="utf-8")
        r = run(CONTRACT, "validate", "--spec", SPEC, "--config", p, "--live", "--base-url", self.base)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cases["cases"][0]["status"] = 204          # the contract does not declare it
        p.write_text(json.dumps(cases), encoding="utf-8")
        r = run(CONTRACT, "validate", "--spec", SPEC, "--config", p, "--live", "--base-url", self.base)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
