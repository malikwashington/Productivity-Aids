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
     "sha256:2c5ca0300ab743069b7c5bcbea3e91892753a699abad149a4e56b86fa207a8ef"),
    ({1: "x", "tags": {"b", "a"}}, "sha256:8df293449807527c1c29efaaafa21fe1328fefbdb1999d181772c5404dfd6be7"),
    ([], "sha256:4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"),
]
# The same inputs under unify_numbers=True: an integral float reads as the int, which was the only
# behaviour before X1, so these are the literals recorded then.
GOLDEN_DIGESTS_UNIFIED = [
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
        self.assertEqual(cj.canonical({"k": 1.0}, defaults={"k": 1}), {"k": 1.0})
        self.assertEqual(cj.canonical({"k": 1.0}, defaults={"k": 1}, unify_numbers=True), {})
        self.assertEqual(cj.canonical({"k": 1}, defaults={"k": 1.0}, unify_numbers=True), {})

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
        for value, expected in GOLDEN_DIGESTS_UNIFIED:
            with self.subTest(value=value, unify_numbers=True):
                self.assertEqual(cj.digest(value, unify_numbers=True), expected)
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



class TestIntDigitLimit(unittest.TestCase):
    """I1(a): the 4300-digit limit is the kit's, not the interpreter's, so every Python agrees."""

    def test_limit_is_explicit_whatever_the_interpreter(self):
        edge = 10 ** 4300 - 1                           # 4300 digits: allowed
        for n in (edge, -edge):
            self.assertEqual(len(cj.encode(n)), len(str(n)))
            self.assertTrue(cj.encode_parts([n]))
            self.assertTrue(cj.encode({"n": [n]}))
        for n in (edge + 1, -(edge + 1), 10 ** 5000):   # 4301 digits and more: refused
            for call in (lambda: cj.encode(n), lambda: cj.encode({"n": n}), lambda: cj.encode_parts([n]),
                         lambda: cj.encode({n: 1})):
                with self.assertRaisesRegex(cj.InputError, "4300 digits"):
                    call()


class TestIntegralFloats(unittest.TestCase):
    """X1 (Malik, 2026-12-26): a contract value's type is part of the value, so 1.0 is not 1 unless the
    caller passes unify_numbers=True."""

    def test_an_integral_float_keeps_its_type_by_default(self):
        self.assertEqual(cj.encode({"n": 1.0}), b'{"n":1.0}')
        self.assertEqual(cj.encode({"n": 1}), b'{"n":1}')
        self.assertNotEqual(cj.digest({"n": 1.0}), cj.digest({"n": 1}))
        self.assertIs(type(cj.canonical(1.0)), float)
        self.assertEqual(cj.encode([-0.0, 1e20, 2.5]), b'[-0.0,1e+20,2.5]')

    def test_unify_numbers_reads_an_integral_float_as_the_int(self):
        self.assertEqual(cj.encode({"n": 1.0}, unify_numbers=True), b'{"n":1}')
        self.assertIs(type(cj.canonical(1.0, unify_numbers=True)), int)
        self.assertEqual(cj.digest({"n": 1.0}, unify_numbers=True), cj.digest({"n": 1}))
        self.assertEqual(cj.encode([-0.0, 1e20, 2.5], unify_numbers=True), b'[0,100000000000000000000,2.5]')

    def test_the_flag_reaches_every_depth(self):
        value = {"list": [1.0, {"inner": (2.0,)}], "set": {3.0, "a"}}
        self.assertEqual(cj.encode(value), b'{"list":[1.0,{"inner":[2.0]}],"set":["a",3.0]}')
        self.assertEqual(cj.encode(value, unify_numbers=True), b'{"list":[1,{"inner":[2]}],"set":["a",3]}')

    def test_mapping_keys_follow_the_flag(self):
        self.assertEqual(cj.encode({1.0: "x"}), b'{"1.0":"x"}')
        self.assertEqual(cj.encode({1.0: "x"}, unify_numbers=True), b'{"1":"x"}')
        self.assertEqual(cj.encode({"1": "a", 1.0: "b"}), b'{"1":"a","1.0":"b"}')
        with self.assertRaises(cj.NotCanonical):
            cj.encode({"1": "a", 1.0: "b"}, unify_numbers=True)

    def test_bool_and_non_finite_are_unchanged_by_the_flag(self):
        for unify in (False, True):
            with self.subTest(unify_numbers=unify):
                self.assertNotEqual(cj.digest({"n": True}, unify_numbers=unify), cj.digest({"n": 1}))
                for bad in (float("nan"), float("inf")):
                    with self.assertRaises(cj.NotCanonical):
                        cj.encode({"n": bad}, unify_numbers=unify)

    def test_without_an_integral_float_the_flag_changes_nothing(self):
        """Byte identity: only an integral float's bytes moved in X1."""
        for value in ({"a": 1, "b": [1.5, -2.25, None, True, "x"], 3: {"s": {"q", 7}}}, [0.1, 1e-07, 10 ** 30],
                      "José", 7, {"k": 1}):
            with self.subTest(value=value):
                self.assertEqual(cj.encode(value), cj.encode(value, unify_numbers=True))
                self.assertEqual(cj.digest(value, algorithm="sha512"),
                                 cj.digest(value, algorithm="sha512", unify_numbers=True))

    def test_the_flag_is_keyword_only_and_a_bool(self):
        with self.assertRaises(TypeError):
            cj.encode({"n": 1.0}, None, (), True)
        for bad in (1, "yes", None):
            with self.subTest(unify_numbers=bad), self.assertRaises(cj.InputError):
                cj.digest({"n": 1.0}, unify_numbers=bad)

    def test_encode_parts_refuses_any_float(self):
        """Parts take no floats at all, so there is nothing to unify and no flag to pass."""
        for part in (1.0, 1.5):
            with self.subTest(part=part), self.assertRaises(cj.NotCanonical):
                cj.encode_parts([part])


class TestFileDigest(unittest.TestCase):
    def test_file_digest_matches_bytes_digest(self):
        """A file longer than several chunks, so the loop runs more than once."""
        import os
        import tempfile
        data = bytes(range(256)) * 1000
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "big.bin")
            with open(path, "wb") as handle:
                handle.write(data)
            self.assertEqual(cj.file_digest(path, chunk=1000), cj.bytes_digest(data))
            self.assertEqual(cj.file_digest(path), cj.bytes_digest(data))
            self.assertEqual(cj.file_digest(path, algorithm="md5", chunk=7), cj.bytes_digest(data, algorithm="md5"))

    def test_an_empty_file_digests_like_empty_bytes(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "e")
            open(path, "wb").close()
            self.assertEqual(cj.file_digest(path), cj.bytes_digest(b""))

    def test_a_bad_path_or_chunk_is_input_error(self):
        for args, kwargs in ((("/nonexistent/x",), {}), ((None,), {}), (("/",), {}), (("x",), {"chunk": 0}),
                             (("x",), {"chunk": True})):
            with self.subTest(args=args, kwargs=kwargs):
                with self.assertRaises(cj.InputError):
                    cj.file_digest(*args, **kwargs)


if __name__ == "__main__":
    unittest.main()
