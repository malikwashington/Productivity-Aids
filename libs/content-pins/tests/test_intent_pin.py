import unittest

import _libpath  # noqa: F401
from ground_rules.errors import InputError, LoneString, Unsatisfied
from content_pins.intent_pin import MASKED, assert_same_shape, differences, path_key, shape, shape_hash


def at(*names):
    """The shape key of a path of mapping keys."""
    return path_key([("key", name) for name in names])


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
                self.assertEqual(shape(placeholder)[at()], MASKED)

    def test_ordinary_text_is_not_masked(self):
        self.assertEqual(shape("a real value")[at()], "str")

    def test_a_placeholder_compares_equal_to_any_scalar_kind(self):
        self.assertEqual(differences({"n": "<count>"}, {"n": 7}), [])

    def test_a_placeholder_standing_where_a_structure_belongs_is_a_difference(self):
        found = differences({"block": "<block>"}, {"block": {"a": 1}})
        self.assertTrue(found)
        self.assertEqual(found[0].path, "block")

    def test_masking_is_not_keyed_on_the_field_name(self):
        # A field that stopped being a secret is no longer masked, because the
        # rule is about the value's shape rather than the key.
        self.assertEqual(shape({"token": "plain"})[at("token")], "str")

    def test_the_placeholder_set_can_be_replaced(self):
        self.assertEqual(shape("@@fill@@", placeholders=(r"^@@.+@@$",))[at()], MASKED)
        self.assertEqual(shape("<name>", placeholders=(r"^@@.+@@$",))[at()], "str")


class Sequences(unittest.TestCase):
    def test_a_lost_element_is_a_shape_change(self):
        found = differences({"hosts": ["<a>", "<b>"]}, {"hosts": ["one"]})
        self.assertEqual(found[0].path, "hosts[1]")

    def test_reordering_differing_kinds_is_a_shape_change(self):
        found = differences({"x": [1, "a"]}, {"x": ["a", 1]})
        self.assertEqual(len(found), 2)

    def test_an_empty_list_still_records_its_kind(self):
        self.assertEqual(shape({"x": []})[at("x")], "list")


class ShapeOutput(unittest.TestCase):
    def test_nested_paths_are_kept_apart(self):
        reduced = shape(INTENT)
        self.assertEqual(reduced[at("auth", "scheme")], "str")
        self.assertEqual(reduced[at("auth")], "map")

    def test_a_bare_scalar_is_recorded_at_the_root(self):
        self.assertEqual(shape(7), {at(): "int"})

    def test_a_boolean_is_not_an_integer(self):
        self.assertEqual(shape(True)[at()], "bool")

    def test_none_has_its_own_kind(self):
        self.assertEqual(shape(None)[at()], "null")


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
        with self.assertRaises(Unsatisfied) as caught:
            assert_same_shape(INTENT, dict(DEPLOYED, extra=1))
        self.assertIn("extra", str(caught.exception))

    def test_a_matching_pair_does_not_raise(self):
        assert_same_shape(INTENT, DEPLOYED)


class PathsDoNotCollide(unittest.TestCase):
    def test_s12_an_int_key_and_a_str_key_are_different_paths(self):
        self.assertNotEqual(set(shape({1: "x"})), set(shape({"1": "x"})))
        self.assertTrue(differences({1: "x"}, {"1": "x"}))

    def test_s12_a_dotted_key_and_a_nested_key_are_different_paths(self):
        self.assertNotEqual(set(shape({"a.b": 1})), set(shape({"a": {"b": 1}})))
        self.assertTrue(differences({"a.b": 1}, {"a": {"b": 1}}))

    def test_s12_a_list_index_and_a_key_that_looks_like_one_are_different(self):
        self.assertTrue(differences({"a": ["x"]}, {"a": {0: "x"}}))
        self.assertTrue(differences({"a": ["x"]}, {"a": {"0": "x"}}))

    def test_the_hash_tells_the_collisions_apart(self):
        self.assertNotEqual(shape_hash({1: "x"}), shape_hash({"1": "x"}))
        self.assertNotEqual(shape_hash({"a.b": 1}), shape_hash({"a": {"b": 1}}))

    def test_a_difference_names_its_path_readably(self):
        self.assertEqual(differences({"a": {"b": [1]}}, {"a": {"b": ["x"]}})[0].path, "a.b[0]")

    def test_the_shape_hash_has_a_committed_value(self):
        self.assertEqual(shape_hash({"a": 1, "b": ["x"]}), "sha256:82fcc9ae6a596f86192b365380c7a144c4dfec39350fdc8f40a1c3bfc445bbb1")

    def test_a_bare_string_of_placeholders_is_refused(self):
        with self.assertRaises(LoneString):
            shape("x", placeholders="^x$")

    def test_a_bad_placeholder_pattern_is_an_input_error(self):
        with self.assertRaises(InputError):
            shape("x", placeholders=("(",))

    def test_a_step_must_be_tagged(self):
        with self.assertRaises(InputError):
            path_key(["a"])


if __name__ == "__main__":
    unittest.main()
