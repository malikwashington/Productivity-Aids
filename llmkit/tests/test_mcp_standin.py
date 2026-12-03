import contextlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from llmkit import grounded, mcp_standin
from llmkit.mcp_standin import ToolServerRefused, substitute_handles

HAVE_SERVER = all(importlib.util.find_spec(name) is not None for name in ("mcp", "uvicorn"))


def call(payload, status="completed"):
    return {"type": "mcp_call", "status": status,
            "output": None if payload is None else json.dumps(payload)}


CALLS = [
    call({"evidence": [{"handle": "a#0", "text": "x"}, {"handle": "a#1", "text": "y"}]}),
    call(None, status="failed"),
    call({"items": [{"id": 7}]}),
]


class SubstituteHandlesTest(unittest.TestCase):
    def test_replaces_whole_strings_anywhere_in_the_reply(self):
        reply = {"parts": [{"text": "see $handle:0:1"}, {"ref": "$handle:0:1"}],
                 "more": ["$handle:0:0", 3, None]}
        self.assertEqual(substitute_handles(reply, CALLS),
                         {"parts": [{"text": "see $handle:0:1"}, {"ref": "a#1"}],
                          "more": ["a#0", 3, None]})

    def test_field_and_items_key_are_parameters(self):
        self.assertEqual(substitute_handles("$handle:2:0", CALLS, field="id", items_key="items"),
                         7)

    def test_unresolvable_references_raise(self):
        for ref in ("$handle:0:2", "$handle:1:0", "$handle:3:0", "$handle:-1:0",
                    "$handle:0:-1", "$handle:2:0"):
            with self.assertRaises(ValueError, msg=ref):
                substitute_handles({"ref": ref}, CALLS)

    def test_output_that_is_not_json_raises_value_error(self):
        with self.assertRaises(ValueError):
            substitute_handles("$handle:0:0", [{"output": "plain text"}])


class HelpersTest(unittest.TestCase):
    def test_refusal_is_found_inside_nested_groups(self):
        class Group(Exception):
            def __init__(self, *exceptions):
                super().__init__("group")
                self.exceptions = exceptions

        refusal = ToolServerRefused("closed")
        wrapped = Group(RuntimeError("other"), Group(ValueError("x"), refusal))
        self.assertIs(mcp_standin._find_refusal(wrapped), refusal)
        try:
            try:
                raise refusal
            except ToolServerRefused as exc:
                raise RuntimeError("transport closed") from exc
        except RuntimeError as outer:
            self.assertIs(mcp_standin._find_refusal(outer), refusal)
        self.assertIsNone(mcp_standin._find_refusal(Group(ValueError("x"))))

    def test_tool_error_text_need_not_be_json(self):
        # Regression: a failed call's text was parsed as JSON {"error": ...}, so the
        # plain-text message an MCP SDK sends for a tool exception crashed the run.
        self.assertEqual(mcp_standin._result_error("Error executing tool boom"),
                         {"message": "Error executing tool boom"})
        self.assertEqual(mcp_standin._result_error('{"error": {"code": "timeout"}}'),
                         {"code": "timeout"})
        self.assertEqual(mcp_standin._result_error('["x"]'), {"message": '["x"]'})

    def test_missing_mcp_names_the_package(self):
        with mock.patch.dict(sys.modules, {"mcp": None}):
            with self.assertRaisesRegex(ImportError, "pip install mcp"):
                mcp_standin._import_mcp()

    def test_request_without_an_mcp_tool(self):
        provider = mcp_standin.ScriptedProvider({"calls": [], "reply": {}})
        with self.assertRaises(ValueError):
            provider.create_response({"tools": [{"type": "function", "name": "f"}]})


GOOD_KEY = "Bearer test-key"


def build_app(budget, session_key):
    """A small MCP server whose search tool is metered by a toolbudget.Budget, behind a
    check that answers 401 to any other bearer token."""
    from mcp.server.mcpserver import MCPServer

    # MCPServer calls logging.basicConfig at its log_level; CRITICAL hides the
    # traceback the broken tool would log.
    server = MCPServer("standin-test", log_level="CRITICAL")

    @server.tool()
    def search(query: str) -> str:
        call_id, _ = budget.admit(session_key, "search", {"query": query})
        payload = {"evidence": [{"handle": f"doc1#p{i}", "text": f"Passage {i} on {query}."}
                                for i in range(2)]}
        budget.record(call_id, "served", payload, handles=["doc1#p0", "doc1#p1"])
        return grounded.canonical(payload).decode("utf-8")

    @server.tool()
    def broken(x: int) -> str:
        raise ValueError("no such thing")

    app = server.streamable_http_app()

    async def guarded(scope, receive, send):
        if scope["type"] == "http" and \
                dict(scope["headers"]).get(b"authorization") != GOOD_KEY.encode():
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body",
                        "body": json.dumps({"error": "unknown_key"}).encode()})
            return
        await app(scope, receive, send)

    return guarded


@contextlib.contextmanager
def loopback(app):
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0,
                                           log_level="critical", lifespan="on"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            if time.monotonic() > deadline or not thread.is_alive():
                raise AssertionError("the test MCP server did not start")
            time.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        server.should_exit = True
        thread.join(10)


@unittest.skipUnless(HAVE_SERVER, "needs the optional mcp and uvicorn packages (Python 3.10+)")
class EndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from llmkit.toolbudget import Budget

        cls.dir = tempfile.mkdtemp()
        cls.budget = Budget(os.path.join(cls.dir, "tools.sqlite"))
        cls.key = cls.budget.open_session("task", max_calls=10, max_chars=10_000,
                                          ttl_seconds=600)
        cls.server = loopback(build_app(cls.budget, cls.key))
        cls.url = cls.server.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)
        shutil.rmtree(cls.dir, ignore_errors=True)

    def request(self, key=GOOD_KEY):
        return {"model": "scripted", "input": "question",
                "tools": [{"type": "mcp", "server_label": "docs", "server_url": self.url,
                           "headers": {"Authorization": key}}]}

    def test_scripted_reply_passes_the_grounded_check(self):
        script = {
            "calls": [{"tool": "search", "arguments": {"query": "widgets"}},
                      {"tool": "broken", "arguments": {"x": 1}}],
            "reply": {"sections": [{"kind": "summary", "claims": [{"parts": [
                {"text": "The source says "}, {"ref": "$handle:0:1"}]}]}],
                "not_found": []},
        }
        provider = mcp_standin.ScriptedProvider(script)
        response = provider.create_response(self.request())
        kinds = [item["type"] for item in response["output"]]
        self.assertEqual(kinds, ["mcp_list_tools", "mcp_call", "mcp_call", "message"])
        listing = response["output"][0]
        self.assertEqual(sorted(t["name"] for t in listing["tools"]), ["broken", "search"])
        self.assertEqual(listing["tools"][0]["input_schema"]["type"], "object")
        failed = response["output"][2]
        self.assertEqual((failed["status"], failed["output"]), ("failed", None))
        self.assertIn("message", failed["error"])

        payloads = grounded.responses_mcp_payloads(response)
        self.assertEqual(len(payloads), 1)
        evidence = grounded.served(self.budget.entries("task"), payloads)
        self.assertEqual(sorted(evidence), ["doc1#p0", "doc1#p1"])
        reply = json.loads(response["output"][-1]["content"][0]["text"])
        checked = grounded.check(reply, evidence)
        self.assertEqual(checked["outcome"], "answered")
        self.assertEqual(grounded.to_text(grounded.render(checked, evidence)),
                         "The source says Passage 1 on widgets.")

    def test_unknown_handle_reference_fails_the_script(self):
        script = {"calls": [{"tool": "search", "arguments": {"query": "q"}}],
                  "reply": {"ref": "$handle:0:5"}}
        with self.assertRaises(ValueError):
            mcp_standin.ScriptedProvider(script).create_response(self.request())

    def test_refusal_is_typed_and_unwrapped(self):
        with self.assertRaises(ToolServerRefused) as ctx:
            mcp_standin.run_calls(self.url, [], headers={"Authorization": "Bearer wrong"})
        self.assertEqual(ctx.exception.reason, "unknown_key")


if __name__ == "__main__":
    unittest.main()
