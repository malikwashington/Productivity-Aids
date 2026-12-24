import unittest

from intent_pin import MASKED, assert_same_shape, differences, shape, shape_hash

INTENT = {
    "endpoint": "<endpoint>",
    "retries": 3,
    "auth": {"token": "REDACTED", "scheme": "bearer"},
    "hosts": ["<host-a>", "<host-b>"],
}

DEPLOYED = {
    "endpoint": "https://service.example.com/v1",
    "retries": 5,
    "auth": {"token": "a-real-token", "scheme": "bearer"},
    "hosts": ["one.example.com", "two.example.com"],
}


class ValuesMayDifferShapesMayNot(unittest.TestCase):
    def test_a_redacted_record_matches_its_deployed_copy(self):
        # The defining property: byte-identity cannot express this relation, and
        # strict structural comparison fails at every masked leaf.
        self.assertEqual(differences(INTENT, DEPLOYED), [])

    def test_a_field_the_record_never_had_is_a_difference(self):
        deployed = dict(DEPLOYED, extra_flag=True)
        found = differences(INTENT, deployed)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].path, "extra_flag")
        self.assertIn("right only", found[0].detail)

    def test_a_field_the_deployed_copy_dropped_is_a_difference(self):
        deployed = {k: v for k, v in DEPLOYED.items() if k != "retries"}
        found = differences(INTENT, deployed)
        self.assertEqual(found[0].path, "retries")
        self.assertIn("left only", found[0].detail)

    def test_a_changed_scalar_kind_is_a_difference(self):
        deployed = dict(DEPLOYED, retries="5")
        found = differences(INTENT, deployed)
        self.assertEqual(found[0].path, "retries")
        self.assertIn("int", found[0].detail)
        self.assertIn("str", found[0].detail)


class MaskingRule(unittest.TestCase):
    def test_the_recognised_placeholder_shapes_mask(self):
        for placeholder in ("<name>", "{{name}}", "${NAME}", "****", "REDACTED", "xxxx"):
            with self.subTest(placeholder=placeholder):
                self.assertEqual(shape(placeholder)["$"], MASKED)

    def test_ordinary_text_is_not_masked(self):
        self.assertEqual(shape("a real value")["$"], "str")

    def test_a_placeholder_compares_equal_to_any_scalar_kind(self):
        self.assertEqual(differences({"n": "<count>"}, {"n": 7}), [])

    def test_a_placeholder_standing_where_a_structure_belongs_is_a_difference(self):
        found = differences({"block": "<block>"}, {"block": {"a": 1}})
        self.assertTrue(found)
        self.assertEqual(found[0].path, "block")

    def test_masking_is_not_keyed_on_the_field_name(self):
        # A field that stopped being a secret is no longer masked, because the
        # rule is about the value's shape rather than the key.
        self.assertEqual(shape({"token": "plain"})["token"], "str")

    def test_the_placeholder_set_can_be_replaced(self):
        self.assertEqual(shape("@@fill@@", placeholders=(r"^@@.+@@$",))["$"], MASKED)
        self.assertEqual(shape("<name>", placeholders=(r"^@@.+@@$",))["$"], "str")


class Sequences(unittest.TestCase):
    def test_a_lost_element_is_a_shape_change(self):
        found = differences({"hosts": ["<a>", "<b>"]}, {"hosts": ["one"]})
        self.assertEqual(found[0].path, "hosts[1]")

    def test_reordering_differing_kinds_is_a_shape_change(self):
        found = differences({"x": [1, "a"]}, {"x": ["a", 1]})
        self.assertEqual(len(found), 2)

    def test_an_empty_list_still_records_its_kind(self):
        self.assertEqual(shape({"x": []})["x"], "list")


class ShapeOutput(unittest.TestCase):
    def test_nested_paths_are_dotted(self):
        reduced = shape(INTENT)
        self.assertEqual(reduced["auth.scheme"], "str")
        self.assertEqual(reduced["auth"], "map")

    def test_a_bare_scalar_is_recorded_at_the_root(self):
        self.assertEqual(shape(7), {"$": "int"})

    def test_a_boolean_is_not_an_integer(self):
        self.assertEqual(shape(True)["$"], "bool")

    def test_none_has_its_own_kind(self):
        self.assertEqual(shape(None)["$"], "null")


class ShapeHash(unittest.TestCase):
    def test_a_kind_keeping_digest_does_not_cross_the_masking_relation(self):
        # A digest is an equality and masking is an equivalence, so the default
        # digest cannot carry it.  It pins one copy's own shape over time.
        self.assertNotEqual(shape_hash(INTENT), shape_hash(DEPLOYED))
        self.assertEqual(shape_hash(INTENT), shape_hash(dict(INTENT)))

    def test_collapsing_scalars_makes_the_digest_usable_across_copies(self):
        self.assertEqual(
            shape_hash(INTENT, collapse_scalars=True),
            shape_hash(DEPLOYED, collapse_scalars=True),
        )

    def test_a_collapsed_digest_no_longer_notices_a_kind_change(self):
        # The stated cost of collapsing: use differences() when the kinds matter.
        self.assertEqual(
            shape_hash({"n": 1}, collapse_scalars=True),
            shape_hash({"n": "one"}, collapse_scalars=True),
        )

    def test_a_collapsed_digest_still_notices_a_structural_change(self):
        self.assertNotEqual(
            shape_hash({"n": 1}, collapse_scalars=True),
            shape_hash({"n": {"v": 1}}, collapse_scalars=True),
        )

    def test_the_hash_is_independent_of_key_order(self):
        self.assertEqual(shape_hash({"a": 1, "b": 2}), shape_hash({"b": 2, "a": 1}))

    def test_the_hash_changes_when_the_shape_changes(self):
        self.assertNotEqual(shape_hash(INTENT), shape_hash(dict(INTENT, extra=1)))


class AssertSameShape(unittest.TestCase):
    def test_raises_naming_every_differing_path(self):
        with self.assertRaises(ValueError) as caught:
            assert_same_shape(INTENT, dict(DEPLOYED, extra=1))
        self.assertIn("extra", str(caught.exception))

    def test_a_matching_pair_does_not_raise(self):
        assert_same_shape(INTENT, DEPLOYED)


if __name__ == "__main__":
    unittest.main()
