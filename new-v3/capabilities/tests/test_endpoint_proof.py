"""Tests for endpoint_proof.

The defining behaviour: an endpoint that has not proven its identity cannot be read as evidence that
a record is absent, and a probe answer that any generic 404 page could produce is not a proof. A
suite that only checked the happy path would pass against a capability gutted to `return True`.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import endpoint_proof as ep  # noqa: E402


class TestAbsenceNeedsProof(unittest.TestCase):
    def test_unproven_endpoint_refuses_to_interpret_absence(self):
        """The defining behaviour: a 404 from an unproven base URL means nothing."""
        with self.assertRaises(ep.ProofMissing):
            ep.require_proof({}, key="https://example.com")

    def test_proven_endpoint_permits_it(self):
        proved = {}
        ep.prove(lambda: {"layout_version": 7}, marker="layout_version", proved=proved,
                 key="https://example.com")
        ep.require_proof(proved, key="https://example.com")  # must not raise

    def test_proof_does_not_carry_to_another_endpoint(self):
        """Two differently-configured clients in one process must not vouch for each other."""
        proved = {}
        ep.prove(lambda: {"layout_version": 7}, marker="layout_version", proved=proved,
                 key="https://a.example.com")
        with self.assertRaises(ep.ProofMissing):
            ep.require_proof(proved, key="https://b.example.com")


class TestWhatCountsAsProof(unittest.TestCase):
    def test_answer_without_the_marker_is_not_the_service(self):
        """The field's presence is what a generic 404 page cannot fake."""
        with self.assertRaises(ep.NotTheService) as caught:
            ep.prove(lambda: {"error": "not_found"}, marker="layout_version")
        self.assertIn("layout_version", str(caught.exception))

    def test_non_mapping_answer_is_not_the_service(self):
        with self.assertRaises(ep.NotTheService):
            ep.prove(lambda: "<html>404</html>", marker="layout_version")
        with self.assertRaises(ep.NotTheService):
            ep.prove(lambda: None, marker="layout_version")

    def test_wrong_marker_value_is_not_the_service(self):
        with self.assertRaises(ep.NotTheService):
            ep.prove(lambda: {"service": "other"}, marker="service", expect="expected")

    def test_expected_marker_value_proves(self):
        body = ep.prove(lambda: {"service": "expected"}, marker="service", expect="expected")
        self.assertEqual(body, {"service": "expected"})

    def test_marker_present_with_a_falsy_value_still_proves(self):
        """Presence, not truthiness: version 0 is a version."""
        proved = {}
        ep.prove(lambda: {"layout_version": 0}, marker="layout_version", proved=proved)
        self.assertTrue(proved[""])

    def test_a_raising_probe_is_not_swallowed(self):
        def probe():
            raise RuntimeError("network")

        with self.assertRaises(RuntimeError):
            ep.prove(probe, marker="layout_version")


class TestProbeIsCalledOncePerKey(unittest.TestCase):
    def test_cached_proof_skips_the_probe(self):
        calls = []

        def probe():
            calls.append(1)
            return {"layout_version": 1}

        proved = {}
        ep.prove(probe, marker="layout_version", proved=proved, key="k")
        ep.prove(probe, marker="layout_version", proved=proved, key="k")
        self.assertEqual(len(calls), 1)

    def test_without_a_cache_every_call_probes(self):
        calls = []

        def probe():
            calls.append(1)
            return {"layout_version": 1}

        ep.prove(probe, marker="layout_version")
        ep.prove(probe, marker="layout_version")
        self.assertEqual(len(calls), 2)

    def test_a_failed_proof_is_not_cached(self):
        """A cold start that answers wrongly once must not be remembered as proven."""
        proved = {}
        with self.assertRaises(ep.NotTheService):
            ep.prove(lambda: {}, marker="layout_version", proved=proved, key="k")
        self.assertEqual(proved, {})
        with self.assertRaises(ep.ProofMissing):
            ep.require_proof(proved, key="k")


class TestNoHiddenState(unittest.TestCase):
    def test_proof_is_not_held_at_module_level(self):
        """Two separate caller dicts must be independent; nothing is remembered between them."""
        first = {}
        ep.prove(lambda: {"layout_version": 1}, marker="layout_version", proved=first, key="k")
        second = {}
        with self.assertRaises(ep.ProofMissing):
            ep.require_proof(second, key="k")


class TestArgumentGuards(unittest.TestCase):
    def test_empty_marker_raises(self):
        with self.assertRaises(ValueError):
            ep.prove(lambda: {"x": 1}, marker="")


if __name__ == "__main__":
    unittest.main()
