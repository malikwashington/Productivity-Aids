"""Tests for tool_schema.

The defining behaviours: the schema is fetched from the pinned tool rather than copied, a cached
schema from another version refuses to answer, and an absent schema is never read as "no rules". A
suite that only checked the cache hit would pass against a plain dict.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tool_schema as ts  # noqa: E402


def fetcher(schemas, calls=None):
    def fetch(kind):
        if calls is not None:
            calls.append(kind)
        return schemas.get(kind)

    return fetch


class TestFetchedOncePerKind(unittest.TestCase):
    def test_the_binary_is_asked_once_and_cached(self):
        calls = []
        schemas = ts.VersionedSchemas("3.1.0")
        fetch = fetcher({"route": {"type": "object"}}, calls)
        first = schemas.get("route", fetch)
        second = schemas.get("route", fetch)
        self.assertEqual(first, second)
        self.assertEqual(calls, ["route"], "the pinned binary should be invoked once per kind")

    def test_each_kind_is_fetched_separately(self):
        calls = []
        schemas = ts.VersionedSchemas("3.1.0")
        fetch = fetcher({"route": {}, "service": {}}, calls)
        schemas.get("route", fetch)
        schemas.get("service", fetch)
        self.assertEqual(sorted(calls), ["route", "service"])
        self.assertEqual(schemas.kinds(), ["route", "service"])


class TestStaleCacheRefuses(unittest.TestCase):
    def test_a_schema_from_another_version_raises(self):
        """The defining behaviour: a stale schema answering is worse than no cache at all."""
        schemas = ts.VersionedSchemas("3.1.0")
        schemas.get("route", fetcher({"route": {"v": 1}}))
        # Simulate a cache shared across a version change.
        schemas.tool_version = "3.2.0"
        with self.assertRaises(ts.StaleSchema) as caught:
            schemas.get("route", fetcher({"route": {"v": 2}}))
        self.assertIn("3.1.0", str(caught.exception))
        self.assertIn("3.2.0", str(caught.exception))

    def test_rebind_carries_nothing_over(self):
        schemas = ts.VersionedSchemas("3.1.0")
        schemas.get("route", fetcher({"route": {"v": 1}}))
        upgraded = schemas.rebind("3.2.0")
        self.assertEqual(upgraded.kinds(), [])
        self.assertEqual(upgraded.tool_version, "3.2.0")

    def test_rebind_leaves_the_original_consistent(self):
        """An in-flight validation holding the old instance keeps reporting the version it used."""
        schemas = ts.VersionedSchemas("3.1.0")
        schemas.get("route", fetcher({"route": {"v": 1}}))
        schemas.rebind("3.2.0")
        self.assertEqual(schemas.evidence()["tool_version"], "3.1.0")
        self.assertEqual(schemas.kinds(), ["route"])


class TestAbsentSchemaIsNotNoRules(unittest.TestCase):
    def test_a_tool_returning_nothing_raises(self):
        """The defining behaviour: 'no schema' must not pass every document of that kind."""
        schemas = ts.VersionedSchemas("3.1.0")
        with self.assertRaises(ValueError) as caught:
            schemas.get("unknown", fetcher({}))
        self.assertIn("not an empty one", str(caught.exception))

    def test_a_genuinely_empty_schema_is_allowed(self):
        """An empty object is a real schema the tool chose to publish; None is not."""
        schemas = ts.VersionedSchemas("3.1.0")
        self.assertEqual(schemas.get("anything", fetcher({"anything": {}})), {})

    def test_a_failed_fetch_is_not_cached(self):
        schemas = ts.VersionedSchemas("3.1.0")
        with self.assertRaises(ValueError):
            schemas.get("route", fetcher({}))
        self.assertEqual(schemas.kinds(), [])


class TestEvidence(unittest.TestCase):
    def test_evidence_states_the_version_and_the_coverage(self):
        """'Passed' without this is an assertion; with it, a reader can check what was checked."""
        schemas = ts.VersionedSchemas("3.1.0")
        schemas.get("route", fetcher({"route": {}}))
        schemas.get("service", fetcher({"service": {}}))
        self.assertEqual(
            dict(schemas.evidence()),
            {"tool_version": "3.1.0", "kinds": ["route", "service"]},
        )

    def test_evidence_on_a_run_that_checked_nothing_is_empty(self):
        schemas = ts.VersionedSchemas("3.1.0")
        self.assertEqual(schemas.evidence()["kinds"], [])


class TestVersionGuard(unittest.TestCase):
    def test_an_empty_version_is_refused(self):
        """An unkeyed cache is precisely the drift this exists to prevent."""
        for bad in ("", "   "):
            with self.assertRaises(ValueError):
                ts.VersionedSchemas(bad)

    def test_the_version_is_trimmed(self):
        self.assertEqual(ts.VersionedSchemas(" 3.1.0\n").tool_version, "3.1.0")


if __name__ == "__main__":
    unittest.main()
