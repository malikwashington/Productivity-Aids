"""Helpers for unittest suites: exact comparison of JSON-like results, an in-process
ASGI server, patching module constants, and catching leaked resources.

    from devtools.testkit import assert_matches, serve_asgi, patched_constants
    assert_matches(self, result, {"id": "F-1", "value": 0.1, "ok": True})

`serve_asgi` needs uvicorn, imported only when it is called; everything else is stdlib.
"""
from __future__ import annotations

import gc
import io
import math
import sys
import threading
import time
import warnings
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from unittest import mock

__all__ = ["assert_matches", "serve_asgi", "patched_constants", "collect_garbage",
           "captured_output", "no_resource_warnings"]


def assert_matches(case, actual, expected, path: str = "result") -> None:
    """Fail `case` unless `actual` equals `expected` exactly: the same dict keys, the same
    list length and order, the same type for strings, integers, booleans and None, and
    floats equal to twelve places. Each failure message names the path, e.g.
    `result['rows'][2]['value']`.

    Stricter than assertEqual on purpose: `True == 1` and `1 == 1.0` are true in Python,
    so assertEqual lets a flag serialised as 1 or a count turned into a float slip
    through. An expected tuple matches only a list, because that is what JSON gives back.
    An expected float accepts an int of the same value; an expected int does not accept
    a float. NaN matches NaN (assertAlmostEqual alone never lets it)."""
    if isinstance(expected, dict):
        case.assertIsInstance(actual, dict, path)
        case.assertEqual(set(actual), set(expected), path)
        for key, value in expected.items():
            assert_matches(case, actual[key], value, f"{path}[{key!r}]")
    elif isinstance(expected, (list, tuple)):
        case.assertIsInstance(actual, list, path)
        case.assertEqual(len(actual), len(expected), path)
        for index, value in enumerate(expected):
            assert_matches(case, actual[index], value, f"{path}[{index}]")
    elif isinstance(expected, float):
        case.assertIsInstance(actual, (int, float), path)
        case.assertNotIsInstance(actual, bool, path)
        if math.isnan(expected):
            case.assertTrue(math.isnan(actual), f"{path}: {actual!r} is not NaN")
        else:
            case.assertAlmostEqual(actual, expected, places=12, msg=path)
    else:
        case.assertIs(type(actual), type(expected), path)
        case.assertEqual(actual, expected, path)


@contextmanager
def serve_asgi(app, path: str = "", *, timeout: float = 10.0):
    """Serve an ASGI app with uvicorn on a free loopback port in a thread, and yield its
    base URL plus `path`. The app's lifespan runs, and one event loop serves every request,
    as it would in production; a test client that calls the app directly skips both.

    Raises AssertionError when the server does not start or stop within `timeout`.
    Skip the test when uvicorn is missing: `unittest.skipUnless(importlib.util.find_spec
    ("uvicorn"), ...)`."""
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="critical",
                                           access_log=False, lifespan="on"))
    # A startup failure ends uvicorn with sys.exit inside the thread, which kills only the
    # thread; the loop below sees it die instead of waiting out the deadline.
    thread = threading.Thread(target=server.run, name="testkit-asgi", daemon=True)
    thread.start()
    failed = False
    try:
        deadline = time.monotonic() + timeout
        while not server.started:
            if time.monotonic() > deadline or not thread.is_alive():
                raise AssertionError("the in-process server did not start")
            time.sleep(0.005)
        host, port = server.servers[0].sockets[0].getsockname()[:2]
        yield f"http://{host}:{port}{path}"
    except BaseException:
        failed = True
        raise
    finally:
        server.should_exit = True
        thread.join(timeout)
        # Raised only when the body did not fail: its own error says more than this one.
        if thread.is_alive() and not failed:
            raise AssertionError("the in-process server did not stop")


@contextmanager
def patched_constants(module, *restore: str, **values):
    """Set module-level constants for the body and put the old values back on exit.

    `values` are set on entry. Names in `restore` are left as they are but restored on
    exit, for code under test that reassigns them itself (a `use_root()` that rewrites
    path constants). A name the module does not have is an AttributeError, so a typo
    cannot patch nothing."""
    current = {name: getattr(module, name) for name in restore}
    with mock.patch.multiple(module, **{**current, **values}):
        yield module


def collect_garbage() -> None:
    """Finalize unreachable objects now. A connection or file a previous test leaked is
    closed when the collector gets to it, and its ResourceWarning is printed then; call
    this before capturing stderr, or that warning lands in the capture of whichever test
    happens to be running, and an assertion that stderr is empty fails only in some
    test orders."""
    gc.collect()


@contextmanager
def captured_output():
    """Redirect stdout and stderr to StringIO objects, after collecting garbage (see
    `collect_garbage`). Yields (stdout, stderr)."""
    collect_garbage()
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        yield out, err


@contextmanager
def no_resource_warnings(case):
    """Fail `case` if anything in the body leaks a file, socket or connection.

    Garbage is collected before the body (so earlier leaks are not blamed on it) and
    after (so its own leaks in reference cycles are found). Leak warnings are raised from
    finalizers, where an "error" warnings filter cannot turn them into exceptions; they
    surface through sys.unraisablehook instead, so both routes are watched."""
    collect_garbage()
    seen: list[str] = []
    previous_hook = sys.unraisablehook

    def hook(unraisable):
        if unraisable.exc_type is not None and issubclass(unraisable.exc_type, ResourceWarning):
            seen.append(str(unraisable.exc_value))
        else:
            previous_hook(unraisable)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        sys.unraisablehook = hook
        try:
            yield
            collect_garbage()
        finally:
            sys.unraisablehook = previous_hook
    for item in caught:
        if issubclass(item.category, ResourceWarning):
            seen.append(str(item.message))
        else:
            warnings.warn_explicit(item.message, item.category, item.filename, item.lineno)
    if seen:
        case.fail("resources left open:\n  " + "\n  ".join(seen))
