"""Offline tests for mcp_stdio.py, mcp_probe.py and http/mcp_http.py (loopback servers only)."""
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "http"))
import mcp_stdio as m  # noqa: E402
import mcp_http  # noqa: E402
import mcp_probe  # noqa: E402
import logging  # noqa: E402

logging.disable(logging.CRITICAL)  # keep test output clean; servers log to stderr


def init(server, version="2025-06-18"):
    s = m.Session()
    r = server.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                       "params": {"protocolVersion": version, "capabilities": {}}}, s)
    server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, s)
    return s, r


def req(server, s, method, params=None, rid=1):
    msg = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        msg["params"] = params
    return server.handle(msg, s)


class StatusApi(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if "redirect" in self.path:
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.end_headers()
            return
        body = json.dumps({"path": self.path, "auth": self.headers.get("Authorization")}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "sql").mkdir()
        (self.tmp / "sql" / "find.sql").write_text(
            "-- find\nSELECT name FROM items WHERE name LIKE '%' || :term || '%' ORDER BY name;", encoding="utf-8")
        conn = sqlite3.connect(str(self.tmp / "db.sqlite"))
        conn.execute("CREATE TABLE items (name TEXT)")
        conn.executemany("INSERT INTO items VALUES (?)", [("alpha",), ("beta",), ("alphabet",)])
        conn.commit()
        conn.close()
        (self.tmp / "doc.md").write_text("# doc\nhello resource", encoding="utf-8")
        self.api = ThreadingHTTPServer(("127.0.0.1", 0), StatusApi)
        threading.Thread(target=self.api.serve_forever, daemon=True).start()
        self.api_base = f"http://127.0.0.1:{self.api.server_address[1]}/api/"
        tools = {"tools": [
            {"name": "echo", "kind": "command", "argv": ["${python}", "-c", "import sys; print(sys.argv[1])", "{text}"],
             "inputSchema": {"type": "object", "properties": {"text": {"type": "string", "maxLength": 20}},
                             "required": ["text"], "additionalProperties": False}},
            {"name": "fail", "kind": "command", "argv": ["${python}", "-c", "import sys; sys.exit(3)"]},
            {"name": "find", "kind": "sql", "sql_file": "sql/find.sql", "sqlite": "db.sqlite", "max_rows": 1,
             "inputSchema": {"type": "object", "properties": {"term": {"type": "string"}}, "required": ["term"]}},
            {"name": "find_dbapi", "kind": "sql", "sql_file": "sql/find.sql",
             "dbapi": {"module": "sqlite3", "connect": {"database": str(self.tmp / "db.sqlite")}}},
            {"name": "status", "kind": "http_get", "base_url": self.api_base, "path": "status/{svc}",
             "query": ["verbose"], "headers_env": {"Authorization": "MCP_TEST_TOKEN"}},
            {"name": "redir", "kind": "http_get", "base_url": self.api_base, "path": "../redirect"},
            {"name": "redir2", "kind": "http_get", "base_url": self.api_base, "path": "redirect"},
        ]}
        (self.tmp / "tools.json").write_text(json.dumps(tools), encoding="utf-8")
        self.cfg = {"server": {"name": "test-server"}, "tools_file": "tools.json", "audit_log": "audit.jsonl",
                    "http_allowlist": [self.api_base],
                    "resources": [{"uri": "docs://doc", "name": "doc", "path": "doc.md", "mimeType": "text/markdown"}],
                    "prompts": [{"name": "p", "template": "Topic {topic} for {who}.",
                                 "arguments": [{"name": "topic", "required": True}, {"name": "who"}]}]}
        self.cfg_path = self.tmp / "cfg.json"
        self.cfg_path.write_text(json.dumps(self.cfg), encoding="utf-8")
        os.environ["MCP_TEST_TOKEN"] = "Bearer t0k"

    def tearDown(self):
        self.api.shutdown()
        self.api.server_close()
        os.environ.pop("MCP_TEST_TOKEN", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def server(self, handlers=True, **over):
        if over:
            cfg = dict(self.cfg, **over)
            self.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        hs = [str(HERE / "example" / "handlers.py")] if handlers else []
        return m.build_server(str(self.cfg_path), hs)


class ProtocolTests(Base):
    def test_version_negotiation(self):
        srv = self.server()
        for asked, got in (("2025-06-18", "2025-06-18"), ("2025-03-26", "2025-03-26"), ("2099-01-01", "2025-06-18")):
            _, r = init(srv, asked)
            self.assertEqual(r["result"]["protocolVersion"], got)
        self.assertEqual(r["result"]["serverInfo"]["name"], "test-server")
        self.assertIn("tools", r["result"]["capabilities"])

    def test_error_codes(self):
        srv = self.server()
        s = m.Session()
        self.assertEqual(srv.handle_line("{nope", s)["error"]["code"], -32700)
        self.assertEqual(srv.handle_line("[]", s)["error"]["code"], -32600)
        self.assertEqual(srv.handle({"id": 1, "method": "ping"}, s)["error"]["code"], -32600)
        self.assertEqual(req(srv, s, "tools/list")["error"]["code"], -32600)  # before initialize
        self.assertEqual(req(srv, s, "ping")["result"], {})
        s, _ = init(srv)
        self.assertEqual(req(srv, s, "nope/method")["error"]["code"], -32601)
        self.assertEqual(req(srv, s, "tools/call", {"name": "missing"})["error"]["code"], -32602)
        self.assertEqual(req(srv, s, "tools/call", {"name": "echo", "arguments": {}})["error"]["code"], -32602)
        self.assertIsNone(srv.handle({"jsonrpc": "2.0", "method": "notifications/cancelled"}, s))

    def test_internal_error(self):
        srv = self.server()
        s, _ = init(srv)
        srv.resource_handlers["docs://doc"] = lambda: 1 / 0
        self.assertEqual(req(srv, s, "resources/read", {"uri": "docs://doc"})["error"]["code"], -32603)

    def test_tools_list_and_readonly_default(self):
        srv = self.server()
        s, _ = init(srv)
        tools = {t["name"]: t for t in req(srv, s, "tools/list")["result"]["tools"]}
        self.assertTrue(tools["echo"]["annotations"]["readOnlyHint"])
        self.assertIn("add_numbers", tools)
        self.assertNotIn("append_note", tools)  # write tool hidden by default

    def test_write_tool_opt_in(self):
        srv = self.server(allow_write_tools=True)
        s, _ = init(srv)
        names = [t["name"] for t in req(srv, s, "tools/list")["result"]["tools"]]
        self.assertIn("append_note", names)
        r = req(srv, s, "tools/call", {"name": "append_note", "arguments": {"line": "x"}})
        self.assertFalse(r["result"]["isError"])
        self.assertTrue((self.tmp / "notes.txt").exists())

    def test_resources_and_prompts(self):
        srv = self.server()
        s, _ = init(srv)
        self.assertEqual(req(srv, s, "resources/list")["result"]["resources"][0]["uri"], "docs://doc")
        r = req(srv, s, "resources/read", {"uri": "docs://doc"})
        self.assertIn("hello resource", r["result"]["contents"][0]["text"])
        self.assertEqual(req(srv, s, "resources/read", {"uri": "file:///etc/passwd"})["error"]["code"], -32602)
        self.assertEqual(req(srv, s, "prompts/list")["result"]["prompts"][0]["name"], "p")
        r = req(srv, s, "prompts/get", {"name": "p", "arguments": {"topic": "t"}})
        self.assertEqual(r["result"]["messages"][0]["content"]["text"], "Topic t for .")
        self.assertEqual(req(srv, s, "prompts/get", {"name": "p", "arguments": {}})["error"]["code"], -32602)

    def test_serve_stdio_stream(self):
        srv = self.server()
        lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                             "params": {"protocolVersion": "2025-03-26"}}),
                 json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}), "",
                 json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                             "params": {"name": "word_count", "arguments": {"text": "a b c"}}})]
        out = io.BytesIO()
        srv.serve_stdio(io.BytesIO(("\n".join(lines) + "\n").encode()), out)
        resps = [json.loads(x) for x in out.getvalue().decode().splitlines()]
        self.assertEqual(len(resps), 2)  # notification gets no reply; handler print() went to stderr
        self.assertIn('"words": 3', resps[1]["result"]["content"][0]["text"])


class ToolKindTests(Base):
    def call(self, name, args):
        return self.server().call_tool(name, args)

    def test_command(self):
        r = self.call("echo", {"text": "hi there"})
        self.assertEqual(r["content"][0]["text"].strip(), "hi there")
        self.assertTrue(self.call("fail", {})["isError"])

    def test_sql_readonly_and_truncation(self):
        r = self.call("find", {"term": "alpha"})
        data = json.loads(r["content"][0]["text"])
        self.assertEqual(data["rows"], [["alpha"]])
        self.assertTrue(data["truncated"])
        data = json.loads(self.call("find_dbapi", {"term": "bet"})["content"][0]["text"])
        self.assertEqual(sorted(x[0] for x in data["rows"]), ["alphabet", "beta"])

    def test_sql_mutation_refused_at_load(self):
        for bad in ("DELETE FROM items", "SELECT 1; DROP TABLE items", "WITH x AS (SELECT 1) DELETE FROM items"):
            with self.assertRaises(m.ConfigError):
                m.check_read_only_sql(bad)
        self.assertTrue(m.check_read_only_sql("SELECT 'update me' AS note"))

    def test_http_get_allowlisted(self):
        r = self.call("status", {"svc": "a b/c", "verbose": True})
        self.assertFalse(r["isError"], r)
        body = json.loads(r["content"][0]["text"])
        self.assertEqual(body["path"], "/api/status/a%20b%2Fc?verbose=True")
        self.assertEqual(body["auth"], "Bearer t0k")
        self.assertTrue(self.call("redir", {})["isError"])  # '..' escapes the base -> refused
        r = self.call("redir2", {})
        self.assertTrue(r["isError"])
        self.assertIn("redirect", r["content"][0]["text"])

    def test_http_base_outside_allowlist_rejected(self):
        with self.assertRaises(m.ConfigError):
            self.server(http_allowlist=["http://127.0.0.1:1/other/"])
        self.assertFalse(m.url_allowed("http://127.0.0.1:9/api/../x", ["http://127.0.0.1:9/api/"]))
        self.assertFalse(m.url_allowed("http://127.0.0.1:9/apiX", ["http://127.0.0.1:9/api/"]))

    def test_audit_written(self):
        srv = self.server()
        srv.call_tool("echo", {"text": "secret-value"})
        with self.assertRaises(m.RpcError):
            srv.call_tool("echo", {"text": "x" * 50})
        events = [json.loads(x) for x in (self.tmp / "audit.jsonl").read_text().splitlines()]
        self.assertEqual([e["outcome"] for e in events], ["ok", "rejected"])
        self.assertNotIn("secret-value", (self.tmp / "audit.jsonl").read_text())

    def test_schema_subset(self):
        sch = {"type": "object", "properties": {"n": {"type": "integer", "minimum": 1}, "e": {"enum": ["a"]},
                                                "l": {"type": "array", "items": {"type": "string"}}}}
        self.assertEqual(m.check_args({"n": 2, "e": "a", "l": ["x"]}, sch), [])
        self.assertEqual(len(m.check_args({"n": True, "e": "b", "l": [1]}, sch)), 3)

    def test_validator_is_structured_output(self):
        self.assertFalse(hasattr(m, "validate_schema"))
        self.assertEqual(m.structured_output().__name__, "mcp_stdio_structured_output")

    def test_empty_required_argument_is_rejected_through_structured_output(self):
        # The old local validator let "" through a required string; the owner reports it missing.
        srv = self.server()
        with self.assertRaises(m.RpcError) as cm:
            srv.call_tool("echo", {"text": ""})
        self.assertEqual(cm.exception.data["errors"], ["/: missing required property 'text'"])
        sch = {"type": "object", "required": ["text"],
               "properties": {"text": {"type": "string", "minLength": 0}}}
        self.assertEqual(m.check_args({"text": ""}, sch), [])


class ProbeSubprocessTests(Base):
    def run_probe(self, calls):
        cp = self.tmp / "calls.jsonl"
        cp.write_text("\n".join(json.dumps(c) for c in calls), encoding="utf-8")
        argv = [sys.executable, str(HERE / "mcp_probe.py"), "--calls", str(cp), "--expect-tools", "echo,find",
                "--junit", str(self.tmp / "probe.xml"), "--timeout", "30", "--",
                sys.executable, str(HERE / "mcp_stdio.py"), "serve", "--config", str(self.cfg_path),
                "--handlers", str(HERE / "example" / "handlers.py")]
        return subprocess.run(argv, capture_output=True, text=True, timeout=120)

    def test_probe_passes(self):
        p = self.run_probe([
            {"id": "echo", "tool": "echo", "arguments": {"text": "ok"}, "expect": {"equals": "ok"}},
            {"id": "bad", "tool": "echo", "arguments": {}, "expect": {"error_code": -32602}},
            {"id": "find", "tool": "find", "arguments": {"term": "beta"}, "expect": {"contains": ["beta"]}},
            {"id": "res", "method": "resources/read", "params": {"uri": "docs://doc"}, "expect": {"contains": ["hello"]}},
        ])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("9/9 checks passed", p.stdout)
        self.assertIn('failures="0"', (self.tmp / "probe.xml").read_text())

    def test_probe_mismatch_exits_1(self):
        p = self.run_probe([{"id": "wrong", "tool": "echo", "arguments": {"text": "ok"}, "expect": {"equals": "nope"}}])
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("FAIL  wrong", p.stdout)

    def test_probe_bad_input(self):
        self.assertEqual(mcp_probe.main(["--calls", "x.jsonl"]), 2)


class HttpTransportTests(Base):
    def setUp(self):
        super().setUp()
        self.httpd = mcp_http.make_server(self.server(), "127.0.0.1", 0, ["http://localhost"], "tok", 4096)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/mcp"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def post(self, body, sid=None, headers=None, method="POST"):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "Authorization": "Bearer tok"}
        if sid:
            h["Mcp-Session-Id"] = sid
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.url, data=data, headers=h, method=method)
        try:
            with self.opener.open(r, timeout=10) as resp:
                raw = resp.read()
                return resp.status, dict(resp.headers), (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            try:
                raw = e.read()
                return e.code, dict(e.headers), (json.loads(raw) if raw else None)
            finally:
                e.close()

    def test_session_flow(self):
        code, hdr, body = self.post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                     "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(code, 200)
        sid = hdr.get("Mcp-Session-Id")
        self.assertTrue(sid)
        self.assertEqual(self.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)[0], 202)
        code, _, body = self.post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                   "params": {"name": "add_numbers", "arguments": {"a": 1, "b": 2}}}, sid,
                                  {"MCP-Protocol-Version": "2025-06-18"})
        self.assertIn('"sum": 3', body["result"]["content"][0]["text"])
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 3, "method": "ping"})[0], 400)  # no session
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 3, "method": "ping"}, "bogus")[0], 404)
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 3, "method": "ping"}, sid,
                                   {"MCP-Protocol-Version": "1999-01-01"})[0], 400)
        self.assertEqual(self.post(None, sid, method="GET")[0], 405)
        self.assertEqual(self.post(None, sid, method="DELETE")[0], 200)
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 4, "method": "ping"}, sid)[0], 404)

    def test_guards(self):
        init_msg = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        self.assertEqual(self.post(init_msg, headers={"Origin": "http://evil.example.com"})[0], 403)
        self.assertEqual(self.post(init_msg, headers={"Authorization": "Bearer wrong"})[0], 401)
        self.assertEqual(self.post({"jsonrpc": "2.0", "id": 1, "method": "x", "params": {"p": "y" * 5000}})[0], 413)
        self.assertEqual(self.post(init_msg, headers={"Origin": "http://localhost"})[0], 200)


if __name__ == "__main__":
    unittest.main()
