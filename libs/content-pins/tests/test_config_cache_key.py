import os
import sys
import unittest

import _libpath  # noqa: F401

# The P6 subprocess imports this module as `tests.<name>` from this lib, so this lib's folder must come
# before ground-rules on the path it inherits: both folders hold a `tests` package.
_LIB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _LIB in sys.path:
    sys.path.remove(_LIB)
sys.path.insert(0, _LIB)
from ground_rules.contract import Param, Subject, seed_digests
from ground_rules.errors import EmptyInput, InputError, LoneString
from content_pins.config_cache_key import MASK, differs, explain, key

CONTRACT = {
    "query": "monthly-rollup",
    "rounding": "half-even",
    "threshold": 30,
    "account": "123456789012",
    "tenant": "tenant-alpha",
}

IDENTIFYING = ("account", "tenant")


class TheWholeContractGoesIn(unittest.TestCase):
    def test_a_changed_setting_changes_the_key(self):
        # The defining property: otherwise the cache serves the old answer and the
        # bug reproduces only on a cold cache.
        other = dict(CONTRACT, rounding="half-up")
        self.assertNotEqual(
            key(CONTRACT, identifying=IDENTIFYING), key(other, identifying=IDENTIFYING)
        )

    def test_a_changed_threshold_changes_the_key(self):
        other = dict(CONTRACT, threshold=90)
        self.assertNotEqual(
            key(CONTRACT, identifying=IDENTIFYING), key(other, identifying=IDENTIFYING)
        )

    def test_an_identical_contract_produces_an_identical_key(self):
        self.assertEqual(
            key(CONTRACT, identifying=IDENTIFYING),
            key(dict(CONTRACT), identifying=IDENTIFYING),
        )

    def test_key_order_does_not_affect_the_key(self):
        reordered = {field: CONTRACT[field] for field in reversed(list(CONTRACT))}
        self.assertEqual(
            key(CONTRACT, identifying=IDENTIFYING), key(reordered, identifying=IDENTIFYING)
        )

    def test_an_empty_contract_is_refused(self):
        with self.assertRaises(EmptyInput) as caught:
            key({})
        self.assertIn("no configuration change", str(caught.exception))


class IdentifiersNeverAppearInTheKey(unittest.TestCase):
    def test_the_account_number_is_not_in_the_key_text(self):
        # Keys are visible in logs, metrics, filenames and support tickets.
        produced = key(CONTRACT, identifying=IDENTIFYING)
        self.assertNotIn("123456789012", produced)
        self.assertNotIn("tenant-alpha", produced)

    def test_the_key_still_changes_when_an_identifier_changes(self):
        other = dict(CONTRACT, account="999999999999")
        self.assertNotEqual(
            key(CONTRACT, identifying=IDENTIFYING), key(other, identifying=IDENTIFYING)
        )

    def test_an_identifying_field_contributes_a_masked_digest(self):
        contributions = explain(CONTRACT, identifying=IDENTIFYING)
        self.assertTrue(contributions["account"].startswith(MASK))
        self.assertNotIn("123456789012", contributions["account"])

    def test_a_non_identifying_field_contributes_its_text(self):
        contributions = explain(CONTRACT, identifying=IDENTIFYING)
        self.assertIn("monthly-rollup", contributions["query"])

    def test_naming_an_absent_field_as_identifying_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            key(CONTRACT, identifying=("account", "missing"))
        self.assertIn("not what the caller thinks", str(caught.exception))


class KeyShape(unittest.TestCase):
    def test_a_prefix_can_be_applied(self):
        self.assertTrue(key(CONTRACT, identifying=IDENTIFYING, prefix="rollup:").startswith("rollup:"))

    def test_the_length_is_configurable(self):
        self.assertEqual(len(key(CONTRACT, identifying=IDENTIFYING, length=16)), 16)

    def test_a_length_below_eight_is_refused(self):
        with self.assertRaises(ValueError):
            key(CONTRACT, identifying=IDENTIFYING, length=4)

    def test_nested_values_are_canonicalised(self):
        left = {"filters": {"a": 1, "b": 2}}
        right = {"filters": {"b": 2, "a": 1}}
        self.assertEqual(key(left), key(right))


class ExplainingACacheMiss(unittest.TestCase):
    def test_the_differing_fields_are_reported(self):
        other = dict(CONTRACT, rounding="half-up", threshold=90)
        changed = differs(CONTRACT, other, identifying=IDENTIFYING)
        self.assertEqual(len(changed), 2)
        self.assertTrue(any("rounding" in item for item in changed))

    def test_an_identifying_field_is_named_without_its_values(self):
        other = dict(CONTRACT, account="999999999999")
        changed = differs(CONTRACT, other, identifying=IDENTIFYING)
        self.assertIn("values not shown", changed[0])
        self.assertNotIn("999999999999", changed[0])

    def test_identical_contracts_differ_in_nothing(self):
        self.assertEqual(differs(CONTRACT, dict(CONTRACT), identifying=IDENTIFYING), ())

    def test_a_field_present_on_one_side_only_is_reported(self):
        other = dict(CONTRACT)
        del other["threshold"]
        self.assertTrue(any("threshold" in item for item in differs(CONTRACT, other)))


SET_SUBJECT = Subject("config_cache_key.key", call=lambda contract: key(contract),
                      valid=dict(contract={"k": 1}), params={"contract": Param("parts")})


class Defects(unittest.TestCase):
    def test_b1_D8_a_set_valued_setting_gives_the_same_key_in_every_process(self):
        """default=str stringified a set in hash order, so the key changed per process."""
        value = {"tags": {"alpha", "beta", "gamma", "delta"}, "k": 1}
        self.assertEqual(len(seed_digests(SET_SUBJECT, value)), 1)

    def test_b1_D8_a_set_keys_the_same_as_its_sorted_list(self):
        self.assertEqual(key({"tags": {"b", "a"}}), key({"tags": ["a", "b"]}))

    def test_b1_D8_a_non_json_value_is_refused_not_stringified(self):
        with self.assertRaises(InputError):
            key({"when": object()})

    def test_identifying_as_a_bare_string_is_refused(self):
        with self.assertRaises(LoneString):
            key(CONTRACT, identifying="account")

    def test_a_length_past_the_digest_is_refused(self):
        with self.assertRaises(InputError):
            key(CONTRACT, length=65)

    def test_explain_refuses_an_empty_contract(self):
        with self.assertRaises(EmptyInput):
            explain({})

    def test_differs_does_not_show_a_set_in_hash_order(self):
        self.assertEqual(differs({"t": {"a", "b"}}, {"t": ["a", "b"]}), ())


if __name__ == "__main__":
    unittest.main()
