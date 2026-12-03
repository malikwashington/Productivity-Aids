import importlib.util
import socket
import sys
import threading
import types
import unittest
import warnings
import weakref
from unittest import mock

from devtools import testkit
from devtools.testkit import assert_matches, no_resource_warnings, patched_constants


class Recorder(unittest.TestCase):
    """A TestCase whose assertions can be run and caught from another test."""

    def runTest(self):
        pass


def failure(actual, expected):
    try:
        assert_matches(Recorder(), actual, expected)
    except AssertionError as error:
        return str(error)
    return None


class AssertMatchesTests(unittest.TestCase):
    def test_equal_structures_match(self):
        value = {"a": [1, "x", None, True, {"b": 0.1 + 0.2}], "c": {}}
        self.assertIsNone(failure(value, {"a": [1, "x", None, True, {"b": 0.3}], "c": {}}))

    def test_bool_never_matches_int(self):
        self.assertIsNotNone(failure(1, True))
        self.assertIsNotNone(failure(True, 1))
        self.assertIsNotNone(failure(True, 1.0))

    def test_int_is_not_a_float_but_a_float_may_be_an_int(self):
        self.assertIsNotNone(failure(1.0, 1))
        self.assertIsNone(failure(1, 1.0))

    def test_floats_match_to_twelve_places(self):
        self.assertIsNone(failure(1.0 + 1e-13, 1.0))
        self.assertIsNotNone(failure(1.0 + 1e-10, 1.0))

    def test_nan_matches_nan(self):
        self.assertIsNone(failure(float("nan"), float("nan")))
        self.assertIsNotNone(failure(0.0, float("nan")))

    def test_order_and_length_matter(self):
        self.assertIsNotNone(failure([2, 1], [1, 2]))
        self.assertIsNotNone(failure([1], [1, 1]))

    def test_tuple_expects_a_list(self):
        self.assertIsNone(failure([1, 2], (1, 2)))
        self.assertIsNotNone(failure((1, 2), (1, 2)))

    def test_extra_or_missing_keys_fail(self):
        self.assertIsNotNone(failure({"a": 1, "b": 2}, {"a": 1}))
        self.assertIsNotNone(failure({}, {"a": 1}))

    def test_message_names_the_path(self):
        message = failure({"rows": [{"v": 1}, {"v": 2}]}, {"rows": [{"v": 1}, {"v": 3}]})
        self.assertIn("result['rows'][1]['v']", message)


class PatchedConstantsTests(unittest.TestCase):
    def setUp(self):
        self.module = types.ModuleType("fake_config")
        self.module.ROOT = "/real"
        self.module.LIMIT = 5

    def test_values_are_set_and_restored(self):
        with patched_constants(self.module, ROOT="/tmp/x"):
            self.assertEqual(self.module.ROOT, "/tmp/x")
            self.assertEqual(self.module.LIMIT, 5)
        self.assertEqual(self.module.ROOT, "/real")

    def test_restore_only_names_are_put_back_after_the_body_reassigns_them(self):
        with patched_constants(self.module, "ROOT", LIMIT=1):
            self.module.ROOT = "/elsewhere"
        self.assertEqual((self.module.ROOT, self.module.LIMIT), ("/real", 5))

    def test_restored_after_an_error(self):
        with self.assertRaises(KeyError):
            with patched_constants(self.module, ROOT="/tmp/x"):
                raise KeyError
        self.assertEqual(self.module.ROOT, "/real")

    def test_unknown_name_is_an_error(self):
        with self.assertRaises(AttributeError):
            with patched_constants(self.module, ROTO="/tmp/x"):
                pass


class ResourceWarningTests(unittest.TestCase):
    def test_captured_output_collects_earlier_leaks_first(self):
        holder = {"fh": open(__file__, encoding="utf-8")}
        holder["self"] = holder
        handle = weakref.ref(holder["fh"])
        del holder
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            with testkit.captured_output() as (out, err):
                print("hello")
        self.assertIsNone(handle())
        self.assertEqual(out.getvalue(), "hello\n")
        self.assertEqual(err.getvalue(), "")
        self.assertEqual([w.category for w in caught], [ResourceWarning])

    def test_a_leak_in_the_block_fails(self):
        with self.assertRaises(AssertionError) as caught:
            with no_resource_warnings(self):
                fh = open(__file__, encoding="utf-8")
                del fh
        self.assertIn("unclosed file", str(caught.exception))

    def test_a_leak_in_a_cycle_is_found(self):
        with self.assertRaises(AssertionError):
            with no_resource_warnings(self):
                box = {"fh": open(__file__, encoding="utf-8")}
                box["self"] = box
                del box

    def test_a_closed_resource_passes(self):
        with no_resource_warnings(self):
            with open(__file__, encoding="utf-8") as fh:
                fh.read(1)

    def test_a_leak_under_an_error_filter_is_still_found(self):
        with warnings.catch_warnings():
            warnings.simplefilter("error", ResourceWarning)
            with self.assertRaises(AssertionError):
                with no_resource_warnings(self):
                    fh = open(__file__, encoding="utf-8")
                    del fh


class FakeServer:
    """Enough of uvicorn.Server for serve_asgi: binds a real loopback socket."""

    fail_start = False
    instances = []

    def __init__(self, config):
        self.config, self.started, self.should_exit, self.servers = config, False, False, []
        FakeServer.instances.append(self)

    def run(self):
        if self.fail_start:
            sys.exit(1)
        sock = socket.socket()
        sock.bind((self.config.host, self.config.port))
        sock.listen()
        self.servers = [types.SimpleNamespace(sockets=[sock])]
        self.started = True
        try:
            while not self.should_exit:
                threading.Event().wait(0.005)
        finally:
            sock.close()


def fake_uvicorn():
    module = types.ModuleType("uvicorn")
    module.Server = FakeServer
    module.Config = lambda app, **options: types.SimpleNamespace(app=app, **options)
    return module


class ServeAsgiTests(unittest.TestCase):
    def setUp(self):
        FakeServer.fail_start = False
        FakeServer.instances = []
        patcher = mock.patch.dict(sys.modules, {"uvicorn": fake_uvicorn()})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_yields_the_bound_address_and_stops_on_exit(self):
        with testkit.serve_asgi(object(), "/mcp") as url:
            host_port = url[len("http://"):-len("/mcp")]
            host, port = host_port.rsplit(":", 1)
            self.assertEqual(host, "127.0.0.1")
            with socket.create_connection((host, int(port)), timeout=5):
                pass
        [server] = FakeServer.instances
        self.assertTrue(server.should_exit)
        self.assertEqual((server.config.host, server.config.port, server.config.lifespan), ("127.0.0.1", 0, "on"))

    def test_a_server_that_dies_at_startup_fails_fast(self):
        FakeServer.fail_start = True
        with self.assertRaisesRegex(AssertionError, "did not start"):
            with testkit.serve_asgi(object(), timeout=30):
                pass

    def test_an_error_in_the_body_is_the_error_raised(self):
        with self.assertRaises(KeyError):
            with testkit.serve_asgi(object()):
                raise KeyError


@unittest.skipUnless(importlib.util.find_spec("uvicorn"), "uvicorn not installed")
class ServeAsgiRealTests(unittest.TestCase):
    def test_serves_a_minimal_app(self):
        import urllib.request

        async def app(scope, receive, send):
            if scope["type"] == "lifespan":
                while True:
                    message = await receive()
                    if message["type"] == "lifespan.startup":
                        await send({"type": "lifespan.startup.complete"})
                    elif message["type"] == "lifespan.shutdown":
                        await send({"type": "lifespan.shutdown.complete"})
                        return
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        with testkit.serve_asgi(app, "/") as url:
            with urllib.request.urlopen(url, timeout=5) as response:
                self.assertEqual(response.read(), b"ok")


if __name__ == "__main__":
    unittest.main()
