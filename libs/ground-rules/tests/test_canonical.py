"""ground_rules.canonical: what changed from new-v3's canonical_json, and the digests it must keep.

The moved canonical_json tests stay in test_canonical_json.py (they are in the v3 ledger); these were
added with the move and are not.
"""
import unittest

import _libpath  # noqa: F401
from ground_rules import canonical as cj



def _split(joined, sep, escape="\\"):
    """Inverse of escape_join, written here so the round trip is checked against an independent reader."""
    parts, current, chars = [], [], iter(joined)
    for ch in chars:
        if ch == escape:
            current.append(next(chars))
        elif ch == sep:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return parts


# Made by hand from the encoding rules (compact JSON, UTF-8; tag + length + ":" + bytes), not by this
# module, so a change in the module's bytes cannot also change the expectation.
GOLDEN_DIGESTS = [
    ({"name": "José", "a": [1, {"b": 2.0}]},
     "sha256:c55178f2fc1f35377a361213b429a635c9298bf25376bc80459e2b6bed4d0054"),
    ({1: "x", "tags": {"b", "a"}}, "sha256:8df293449807527c1c29efaaafa21fe1328fefbdb1999d181772c5404dfd6be7"),
    ([], "sha256:4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"),
]
GOLDEN_PARTS = [
    (["a|b", None, 7, True, "é"], "sha256:c80a6dfca930bae2492f4733fbcac5d5e2b5a0e843ec071c699b1d921c71b741"),
    ([], "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
]
COLLISION_PAIRS = [(("a|b", "c"), ("a", "b|c")), (("a\x1fb", "c"), ("a", "b\x1fc")), ((None,), ("",)),
                   ((1,), ("1",)), ((True,), (1,)), (("a@1", "2"), ("a", "1@2"))]


class TestGroundRulesChanges(unittest.TestCase):
    def test_b1_D3_key_collision_raises(self):
        """Two keys that stringify alike would silently keep one value."""
        with self.assertRaises(cj.NotCanonical):
            cj.canonical({1: "a", "1": "b"})
        with self.assertRaises(cj.NotCanonical):
            cj.digest({"outer": {True: 1, "True": 2}})

    def test_b1_D3_default_compares_type(self):
        """True == 1 in Python, so an int default used to swallow an explicit bool."""
        self.assertEqual(cj.canonical({"k": True}, defaults={"k": 1}), {"k": True})
        self.assertEqual(cj.canonical({"k": 1}, defaults={"k": 1}), {})
        self.assertEqual(cj.canonical({"k": 1.0}, defaults={"k": 1}), {})

    def test_sets_sort_by_encoded_bytes(self):
        """repr order is interpreter-defined; the order of the encoded bytes is not."""
        # repr("it's") starts with a double quote and repr("b") with a single one, so repr order puts
        # it's first; in the encoded bytes both start with a double quote and b comes first.
        self.assertEqual(cj.encode({"it's", "b"}), b'["b","it\'s"]')
        self.assertEqual(cj.encode({"b", "a", "ab"}), b'["a","ab","b"]')
        self.assertEqual(cj.encode({10, 9, "9"}), b'["9",10,9]')
        self.assertEqual(cj.encode(frozenset({frozenset({"b"}), frozenset({"a", "c"})})),
                         b'[["a","c"],["b"]]')

    def test_a_key_that_is_not_a_scalar_is_refused(self):
        """str() of a frozenset key follows its hash order, so the digest would follow the hash seed."""
        with self.assertRaises(cj.NotCanonical):
            cj.encode({frozenset({"a", "b"}): 1})

    def test_drop_removes_keys_at_any_depth(self):
        value = {"id": 1, "updated_at": "x", "inner": [{"updated_at": "y", "n": 2}]}
        self.assertEqual(cj.canonical(value, drop=["updated_at"]), {"id": 1, "inner": [{"n": 2}]})
        self.assertEqual(cj.digest(value, drop=("updated_at",)), cj.digest({"id": 1, "inner": [{"n": 2}]}))

    def test_digest_is_algorithm_prefixed(self):
        self.assertTrue(cj.digest({"a": 1}).startswith("sha256:"))
        self.assertTrue(cj.digest({"a": 1}, algorithm="sha512").startswith("sha512:"))
        self.assertEqual(cj.bytes_digest(b"abc"),
                         "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        self.assertEqual(len(cj.parts_digest(["a"], length=12)), len("sha256:") + 12)
        for bad in ("md-unknown", "shake_128"):
            with self.subTest(bad=bad), self.assertRaises(cj.InputError):
                cj.digest({"a": 1}, algorithm=bad)
        with self.assertRaises(cj.InputError):
            cj.bytes_digest("abc")

    def test_encode_parts_distinct_for_collision_pairs(self):
        """The spec's P8 pairs: each would collide under a plain join or str()."""
        for left, right in COLLISION_PAIRS:
            with self.subTest(left=left, right=right):
                self.assertNotEqual(cj.encode_parts(left), cj.encode_parts(right))
                self.assertNotEqual(cj.parts_digest(left), cj.parts_digest(right))
        with self.assertRaises(cj.NotCanonical):
            cj.encode_parts([1.5])
        with self.assertRaises(cj.InputError):
            cj.encode_parts("ab")

    def test_escape_join_round_trips_sep_and_escape(self):
        for parts in (["a|b", "c"], ["a", "b|c"], ["x\\", "|y"], ["\\|", ""], ["plain"], ["", ""]):
            with self.subTest(parts=parts):
                joined = cj.escape_join(parts, sep="|")
                self.assertEqual(_split(joined, "|"), parts)
        self.assertEqual(cj.escape_join(["a|b", "c\\d"], sep="|"), "a\\|b|c\\\\d")
        self.assertNotEqual(cj.escape_join(["a|b", "c"], sep="|"), cj.escape_join(["a", "b|c"], sep="|"))
        for bad in (dict(parts=["a", None], sep="|"), dict(parts=[], sep="|"), dict(parts="ab", sep="|"),
                    dict(parts=["a"], sep="||"), dict(parts=["a"], sep="|", escape="|")):
            with self.subTest(bad=bad), self.assertRaises(cj.InputError):
                cj.escape_join(**bad)

    def test_golden_digests(self):
        for value, expected in GOLDEN_DIGESTS:
            with self.subTest(value=value):
                self.assertEqual(cj.digest(value), expected)
        for parts, expected in GOLDEN_PARTS:
            with self.subTest(parts=parts):
                self.assertEqual(cj.parts_digest(parts), expected)

    def test_bad_input_is_input_error_not_type_error(self):
        """b2 D28: only InputError escapes on bad input."""
        for call in (lambda: cj.encode({"n": 10 ** 5000}), lambda: cj.encode_parts([10 ** 5000]),
                     lambda: cj.encode_parts(["\ud800"]), lambda: cj.encode("\ud800"),
                     lambda: cj.canonical({"a": 1}, drop="a"), lambda: cj.canonical({"a": 1}, defaults=[1])):
            with self.assertRaises(cj.InputError):
                call()


if __name__ == "__main__":
    unittest.main()
