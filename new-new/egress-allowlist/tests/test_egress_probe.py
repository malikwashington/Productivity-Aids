import contextlib
import io
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import egress_probe as ep  # noqa: E402


class Server:
    """Tiny TCP server on 127.0.0.1. mode='plain' accepts and closes; mode='proxy' speaks CONNECT."""

    def __init__(self, mode="plain", allow=()):
        self.mode, self.allow = mode, set(allow)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.seen = []
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()

    def _loop(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            with c:
                if self.mode == "proxy":
                    data = c.recv(4096).decode()
                    target = data.split()[1] if data else ""
                    self.seen.append(target)
                    c.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n" if target in self.allow
                              else b"HTTP/1.1 403 Forbidden\r\n\r\n")
                else:
                    try:
                        c.recv(16)
                    except OSError:
                        pass

    def close(self):
        self.sock.close()


def closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def write_cfg(d, cfg):
    p = Path(d) / "egress.json"
    p.write_text(json.dumps(cfg))
    return str(p)


def entry(dest, port, **kw):
    e = {"destination": dest, "port": port, "purpose": "test", "owner": "platform-owner", "env": "*", "tls": False}
    e.update(kw)
    return e


def run(*args):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return ep.main(list(args))


class TestConfig(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(ep.kind("10.0.0.0/8"), "cidr")
        self.assertEqual(ep.kind("10.0.0.1"), "ip")
        self.assertEqual(ep.kind("pypi.example.com"), "fqdn")
        self.assertEqual(ep.kind("*.example.com"), "wildcard")
        with self.assertRaises(ep.InputError):
            ep.kind("not a host!")

    def test_validation(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run("list", "--config", write_cfg(d, {"entries": [{"destination": "a.example.com", "port": 443}]}), "--env", "dev"), 2)
            self.assertEqual(run("list", "--config", write_cfg(d, {"entries": [entry("0.0.0.0/0", 443)]}), "--env", "dev"), 2)
            self.assertEqual(run("list", "--config", write_cfg(d, {"entries": [entry("a.example.com", 70000)]}), "--env", "dev"), 2)
        self.assertEqual(run("list", "--config", str(ROOT / "egress.example.json"), "--env", "prod"), 0)

    def test_env_filter(self):
        es = [entry("a.example.com", 1, env=["prod"]), entry("b.example.com", 1, env="*"), entry("c.example.com", 1, env=["dev"])]
        self.assertEqual([e["destination"] for e in ep.for_env(es, "prod")], ["a.example.com", "b.example.com"])

    def test_proxy_credentials_refused(self):
        with self.assertRaises(ep.InputError):
            ep.parse_proxy("http://user:pw@proxy.example.com:3128")


class TestProbe(unittest.TestCase):
    def setUp(self):
        self.srv = Server()

    def tearDown(self):
        self.srv.close()

    def test_allowed_and_denied(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"entries": [entry("127.0.0.1", self.srv.port)],
                   "must_deny": [{"destination": "127.0.0.1", "port": closed_port(), "purpose": "blocked"}]}
            out = Path(d) / "ev.json"
            self.assertEqual(run("probe", "--config", write_cfg(d, cfg), "--env", "dev", "--out", str(out), "--timeout", "2"), 0)
            ev = json.loads(out.read_text())
            self.assertEqual(ev["summary"], {"pass": 2, "fail": 0, "skipped": 0})
            self.assertEqual(len(ev["allowlist_sha256"]), 64)
            self.assertTrue(ev["results"][0]["tcp"])
            self.assertRegex(ev["results"][1]["detail"], r"^(refused|timeout)")  # Windows retries SYN on RST

    def test_must_deny_reachable_fails(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"entries": [entry("127.0.0.1", closed_port())],
                   "must_deny": [{"destination": "127.0.0.1", "port": self.srv.port}]}
            out = Path(d) / "ev.json"
            self.assertEqual(run("probe", "--config", write_cfg(d, cfg), "--env", "dev", "--out", str(out)), 1)
            st = [r["status"] for r in json.loads(out.read_text())["results"]]
            self.assertEqual(st, ["fail", "fail"])

    def test_tls_required_but_not_offered(self):
        r = ep.probe_one("127.0.0.1", self.srv.port, True, 2)
        self.assertTrue(r["tcp"])
        self.assertFalse(r["tls_ok"])
        self.assertIn("tls failed", r["detail"])

    def test_cidr_skipped(self):
        cfg = {"entries": [entry("10.0.0.0/8", 5432)]}
        ev = ep.run_probe(cfg, "x", "dev", 1)
        self.assertEqual(ev["results"][0]["status"], "skipped")


class TestProxy(unittest.TestCase):
    def test_connect_through_proxy(self):
        proxy = Server("proxy", allow={"allowed.example.com:443"})
        try:
            cfg = {"entries": [entry("allowed.example.com", 443)],
                   "must_deny": [{"destination": "example.org", "port": 443}]}
            ev = ep.run_probe(cfg, "x", "dev", 2, proxy_url=f"http://127.0.0.1:{proxy.port}")
            self.assertTrue(ev["via_proxy"])
            self.assertEqual([r["status"] for r in ev["results"]], ["pass", "pass"])
            self.assertIn("403", ev["results"][1]["detail"])
            self.assertEqual(proxy.seen, ["allowed.example.com:443", "example.org:443"])
        finally:
            proxy.close()


class TestRender(unittest.TestCase):
    def setUp(self):
        cfg, _ = ep.load(str(ROOT / "egress.example.json"))
        self.entries = ep.for_env(cfg["entries"], "prod")

    def test_aws(self):
        doc = ep.render_aws(self.entries)
        sg = doc["resource"]["aws_vpc_security_group_egress_rule"]
        self.assertEqual({r.get("cidr_ipv4") for r in sg.values()}, {"10.20.0.0/16", "10.30.1.10/32"})
        targets = doc["resource"]["aws_networkfirewall_rule_group"]["egress_domains"]["rule_group"]["rules_source"]["rules_source_list"]["targets"]
        self.assertIn(".api.example.com", targets)
        self.assertIn("pypi-mirror.example.com", targets)
        for name in sg:
            self.assertRegex(name, r"^[a-z_][a-z0-9_]*$")

    def test_azure(self):
        rcg = ep.render_azure(self.entries)["resource"]["azurerm_firewall_policy_rule_collection_group"]["egress"]
        fqdns = [f for r in rcg["application_rule_collection"][0]["rule"] for f in r["destination_fqdns"]]
        self.assertIn("*.api.example.com", fqdns)
        self.assertEqual(rcg["network_rule_collection"][0]["rule"][0]["destination_ports"], ["5432"])

    def test_gcp(self):
        doc = ep.render_gcp(self.entries)
        fw = doc["resource"]["google_compute_firewall"]
        self.assertEqual(fw["deny_all_egress"]["priority"], 65000)
        self.assertTrue(any("wildcards" in w for w in doc["//"]))
        self.assertEqual(len(doc["resource"]["google_compute_network_firewall_policy_rule"]), 3)

    def test_committed_renders_are_current(self):
        for v in ("aws", "azure", "gcp"):
            got = json.loads((ROOT / v / "egress.tf.json").read_text())
            self.assertEqual(got, ep.RENDERERS[v](self.entries), v)

    def test_no_placeholders_in_mirrors_except_vars(self):
        import re
        for p in (ROOT / "mirrors").iterdir():
            text = p.read_text(encoding="utf-8")
            for var in re.findall(r"\{\{(\w+)\}\}", text):
                self.assertRegex(var, r"^[a-z_]+$")


if __name__ == "__main__":
    unittest.main()
