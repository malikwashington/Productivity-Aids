"""Service contract tests for {{name}}: offline, ephemeral port, standard library only.

Run: python -m unittest discover -s tests -v   (or: python ci.py --stage test)
"""
import io
import json
import logging
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import log_kit  # noqa: E402
import service  # noqa: E402

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never route 127.0.0.1 via a proxy


def call(base, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, headers=dict(headers or {}, **({"Content-Type": "application/json"} if data else {})))
    try:
        with OPENER.open(req, timeout=5) as r:
            return r.status, dict(r.headers), json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        with e:
            return e.code, dict(e.headers), json.loads(e.read() or b"null")


class ServiceContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg, errors = service.load_config(str(ROOT / "service.json"), environ={})
        assert not errors, errors
        cfg["port"] = 0
        cls.cfg = cfg
        cls.server = service.make_server(cfg, service.default_checks(), stream=io.StringIO())
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_healthz(self):
        status, _, body = call(self.base, "/healthz")
        self.assertEqual((status, body["status"]), (200, "ok"))

    def test_readyz(self):
        status, _, body = call(self.base, "/readyz")
        self.assertEqual((status, body["status"]), (200, "ready"))

    def test_version_names_this_service(self):
        status, _, body = call(self.base, "/version")
        self.assertEqual(status, 200)
        self.assertEqual(body["name"], "{{name}}")

    def test_correlation_id_is_echoed(self):
        _, headers, _ = call(self.base, "/healthz", headers={"X-Correlation-ID": "test-123"})
        self.assertEqual({k.lower(): v for k, v in headers.items()}.get("x-correlation-id"), "test-123")

    def test_invalid_item_is_rejected(self):
        status, _, _ = call(self.base, "/api/v1/items", body={})
        self.assertEqual(status, 400)

    def test_unknown_config_key_fails_fast(self):
        _, errors = service.validate_config({"name": "{{name}}", "surprise": 1})
        self.assertTrue(any("unknown key" in e for e in errors))


class Logging(unittest.TestCase):
    def test_json_line_with_redaction(self):
        stream = io.StringIO()
        logger = logging.getLogger("forge-test")
        log_kit.setup(service="{{name}}", version="{{version}}", env="test", stream=stream, logger=logger)
        value = "-".join(["redact", "me"])  # built at run time so no scanner mistakes it for a secret
        logger.info("hello", extra={"event": "test.hello", "password": value})
        rec = json.loads(stream.getvalue().strip().splitlines()[-1])
        self.assertEqual(rec.get("event"), "test.hello")
        self.assertNotIn(value, stream.getvalue())


if __name__ == "__main__":
    unittest.main()
