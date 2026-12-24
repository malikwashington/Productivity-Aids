"""Tests for address_guard.

The defining behaviours: a host with one bad address among several is refused entirely (the attacker
picks which address gets dialled), an empty resolution is a refusal rather than a pass, and the
validated addresses come back so the caller dials those instead of re-resolving the name. A suite
that checked only `127.0.0.1` would pass against a hostname blocklist, which is the broken approach.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import address_guard as ag  # noqa: E402


def resolver(mapping):
    def resolve(host):
        return mapping.get(host, [])

    return resolve


class TestAnyOneBadAddressRefuses(unittest.TestCase):
    def test_a_mixed_set_is_refused(self):
        """The defining behaviour: first-address-only checks pass this about half the time."""
        problem = ag.address_problem(["98.98.98.98", "127.0.0.1"])
        self.assertEqual(problem, "loopback")

    def test_the_order_does_not_matter(self):
        self.assertEqual(ag.address_problem(["127.0.0.1", "98.98.98.98"]), "loopback")

    def test_an_all_public_set_passes(self):
        self.assertIsNone(ag.address_problem(["98.98.98.98", "99.99.99.99"]))

    def test_one_private_address_among_public_ones_refuses(self):
        self.assertEqual(ag.address_problem(["98.98.98.98", "10.0.0.5"]), "private")


class TestAbsenceIsNotPermission(unittest.TestCase):
    def test_no_addresses_is_a_refusal(self):
        """The defining behaviour: a host that resolves to nothing has not been shown to be safe."""
        self.assertEqual(ag.address_problem([]), "no_address")

    def test_an_unresolvable_host_raises(self):
        with self.assertRaises(ag.Refused) as caught:
            ag.allowed_addresses("nowhere.example.com", resolve=resolver({}))
        self.assertEqual(caught.exception.reason, "no_address")

    def test_an_empty_host_raises(self):
        with self.assertRaises(ag.Refused) as caught:
            ag.allowed_addresses("  ", resolve=resolver({}))
        self.assertEqual(caught.exception.reason, "no_host")

    def test_an_unparseable_address_is_a_refusal(self):
        self.assertEqual(ag.address_problem(["not-an-address"]), "unparseable_address")


class TestValidatedAddressesComeBack(unittest.TestCase):
    def test_the_addresses_are_returned_for_dialling(self):
        """The defining behaviour: re-resolving the name is what makes the check decorative."""
        got = ag.allowed_addresses(
            "ok.example.com", resolve=resolver({"ok.example.com": ["98.98.98.98"]})
        )
        self.assertEqual(got, ["98.98.98.98"])

    def test_every_allowed_address_is_returned(self):
        got = ag.allowed_addresses(
            "ok.example.com",
            resolve=resolver({"ok.example.com": ["98.98.98.98", "99.99.99.99"]}),
        )
        self.assertEqual(got, ["98.98.98.98", "99.99.99.99"])

    def test_the_refusal_names_the_host_but_not_the_addresses(self):
        """An address in a log line is the thing an attacker wanted confirmed."""
        with self.assertRaises(ag.Refused) as caught:
            ag.allowed_addresses("evil.example.com", resolve=resolver({"evil.example.com": ["127.0.0.1"]}))
        self.assertIn("evil.example.com", str(caught.exception))
        self.assertNotIn("127.0.0.1", str(caught.exception))


class TestAlwaysRefused(unittest.TestCase):
    def test_loopback_is_refused_under_every_policy(self):
        permissive = ag.Policy(allow_private=True, allow_public=True, allow_ranges=["0.0.0.0/0"])
        for address in ("127.0.0.1", "127.255.255.254", "::1"):
            self.assertEqual(
                ag.address_problem([address], permissive), "loopback", f"{address} must be refused"
            )

    def test_a_short_form_address_is_still_refused(self):
        """`127.1` means loopback to inet_aton but is not a parseable address here, so it is
        refused as unparseable. Either way it never passes -- which is the requirement."""
        self.assertIsNotNone(ag.address_problem(["127.1"]))

    def test_link_local_is_refused_under_every_policy(self):
        """169.254.169.254 is the cloud metadata endpoint; this is the one that matters most."""
        permissive = ag.Policy(allow_private=True, allow_ranges=["0.0.0.0/0"])
        self.assertEqual(ag.address_problem(["169.254.169.254"], permissive), "link_local")
        self.assertEqual(ag.address_problem(["fe80::1"], permissive), "link_local")

    def test_unspecified_is_refused(self):
        permissive = ag.Policy(allow_private=True, allow_ranges=["0.0.0.0/0"])
        self.assertEqual(ag.address_problem(["0.0.0.0"], permissive), "unspecified")

    def test_multicast_is_refused(self):
        permissive = ag.Policy(allow_private=True, allow_ranges=["0.0.0.0/0"])
        self.assertEqual(ag.address_problem(["224.0.0.1"], permissive), "multicast")

    def test_integer_form_of_loopback_is_caught(self):
        """2130706433 is 127.0.0.1; a string blocklist never catches this."""
        self.assertEqual(ag.address_problem([2130706433]), "loopback")

    def test_a_boolean_is_not_read_as_an_address(self):
        """bool is an int subclass, so True would otherwise parse as 0.0.0.1."""
        self.assertEqual(ag.address_problem([True]), "unparseable_address")


class TestPolicy(unittest.TestCase):
    def test_private_is_refused_by_default(self):
        self.assertEqual(ag.address_problem(["10.0.0.5"]), "private")
        self.assertEqual(ag.address_problem(["192.168.1.1"]), "private")
        self.assertEqual(ag.address_problem(["172.16.0.1"]), "private")
        self.assertEqual(ag.address_problem(["fd00::1"]), "private")

    def test_private_can_be_allowed_for_internal_probing(self):
        internal = ag.Policy(allow_private=True)
        self.assertIsNone(ag.address_problem(["10.0.0.5"], internal))

    def test_a_named_range_is_allowed_without_opening_all_private(self):
        """How a carrier-grade or overlay range gets in on its own."""
        policy = ag.Policy(allow_private=False, allow_ranges=["100.120.0.0/16"])
        self.assertIsNone(ag.address_problem(["100.120.3.4"], policy))
        self.assertEqual(ag.address_problem(["10.0.0.5"], policy), "private")

    def test_a_named_range_does_not_override_the_always_refused_classes(self):
        policy = ag.Policy(allow_ranges=["127.0.0.0/8"])
        self.assertEqual(ag.address_problem(["127.0.0.1"], policy), "loopback")

    def test_public_can_be_refused_for_an_internal_only_probe(self):
        policy = ag.Policy(allow_private=True, allow_public=False)
        self.assertEqual(ag.address_problem(["98.98.98.98"], policy), "public")
        self.assertIsNone(ag.address_problem(["10.0.0.5"], policy))

    def test_a_bad_cidr_raises(self):
        with self.assertRaises(ValueError):
            ag.address_problem(["10.0.0.1"], ag.Policy(allow_ranges=["not-a-cidr"]))

    def test_reserved_and_documentation_space_is_refused_by_default(self):
        """Not globally routable, so the default policy refuses it under the 'private' slug."""
        for address in ("240.0.0.1", "198.51.100.7", "203.0.113.1", "100.64.0.1"):
            self.assertEqual(ag.address_problem([address]), "private", f"{address}")


class TestReasonSlugs(unittest.TestCase):
    def test_reasons_are_stable_slugs(self):
        """So a dashboard can count them without parsing prose."""
        self.assertEqual(ag.address_problem(["127.0.0.1"]), "loopback")
        self.assertEqual(ag.address_problem([]), "no_address")
        try:
            ag.allowed_addresses("h", resolve=resolver({"h": ["127.0.0.1"]}))
        except ag.Refused as exc:
            self.assertEqual(exc.reason, "loopback")


if __name__ == "__main__":
    unittest.main()
