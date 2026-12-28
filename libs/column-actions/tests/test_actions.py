"""column_actions.actions: vocabulary, strictness and value rules.

Values that come from the key (hmac, preserve, fake, date_shift) are goldens recorded on
2026-12-26 from the old code: redact.fake_value, mask-clone's Masker and _tokenizer.py.
"""
import unittest

import _libpath  # noqa: F401
from column_actions import actions
from column_actions.actions import ActionError

K = b"0123456789abcdef0123456789abcdef"


def apply(value, action, **kw):
    kw.setdefault("key", K)
    kw.setdefault("label", "EMAIL")
    return actions.apply(value, action, **kw)


class TestNormalise(unittest.TestCase):
    def test_unknown_action_raises(self):
        with self.assertRaisesRegex(ActionError, "x: unknown action 'tokenize'"):
            actions.normalise("tokenize", where="x")

    def test_string_becomes_action_object(self):
        self.assertEqual(actions.normalise("hmac", where="x"), {"action": "hmac"})

    def test_unknown_param_raises(self):
        with self.assertRaisesRegex(ActionError, "c: mask takes no param 'mode'"):
            actions.normalise({"action": "mask", "mode": "token"}, where="c")

    def test_bad_values_raise(self):
        for spec in ({"action": "generalize"}, {"action": "generalize", "how": "decade"},
                     {"action": "generalize", "how": "bucket"}, {"action": "mask", "keep_last": -1},
                     {"action": "mask", "keep_last": True}, {"action": "date_shift"},
                     {"action": "date_shift", "key_column": "id", "span_days": 0},
                     {"action": "redact", "scope": "row"}, {"action": "fake", "kind": "address"},
                     {"action": "hmac", "label": ""}, {"action": "preserve", "letters": "yes"},
                     {"kind": "email"}, 42):
            with self.subTest(spec=spec), self.assertRaises(ActionError):
                actions.normalise(spec, where="c")

    def test_vocabulary_and_strictness_cover_each_other(self):
        self.assertEqual(set(actions.STRICTNESS) - {"redact:detected"}, set(actions.VOCABULARY))
        self.assertEqual(set(actions.PARAMS), set(actions.VOCABULARY))


class TestStrictness(unittest.TestCase):
    def test_order_is_the_ruling(self):
        self.assertEqual(actions.STRICTNESS, ("drop", "null", "redact", "hmac", "fake", "mask", "preserve",
                                              "date_shift", "generalize", "redact:detected", "keep"))

    def test_detected_redact_ranks_just_above_keep(self):
        detected = {"action": "redact", "scope": "detected"}
        self.assertEqual(actions.rank(detected), actions.rank({"action": "keep"}) - 1)
        self.assertLess(actions.rank({"action": "redact"}), actions.rank({"action": "hmac"}))
        self.assertEqual(actions.stricter(detected, {"action": "generalize", "how": "year"})["action"], "generalize")

    def test_stricter_keeps_the_first_on_a_tie(self):
        a, b = {"action": "hmac", "label": "A"}, {"action": "hmac", "label": "B"}
        self.assertIs(actions.stricter(a, b), a)
        self.assertEqual(actions.stricter(b, {"action": "drop"}), {"action": "drop"})

    def test_require_supported(self):
        actions.require_supported({"action": "hmac"}, {"hmac", "keep"}, tool="mask-clone", where="users.email")
        with self.assertRaisesRegex(ActionError, "users.email: mask-clone does not support action drop"):
            actions.require_supported({"action": "drop"}, {"hmac"}, tool="mask-clone", where="users.email")
        with self.assertRaisesRegex(ActionError, "does not support action redact:detected"):
            actions.require_supported({"action": "redact", "scope": "detected"}, {"redact"}, tool="t", where="c")


class TestApply(unittest.TestCase):
    def test_empty_and_none_pass_through(self):
        for spec in ("keep", "null", "redact", "hmac", "mask", {"action": "fake", "kind": "name"}):
            with self.subTest(spec=spec):
                self.assertEqual(apply("", spec), "")
                self.assertIsNone(apply(None, spec))

    def test_drop_raises(self):
        with self.assertRaisesRegex(ActionError, "drop"):
            apply("x", "drop")

    def test_keep_null_redact(self):
        self.assertEqual(apply("v", "keep"), "v")
        self.assertIsNone(apply("v", "null"))
        self.assertEqual(apply("v", "redact"), "[REDACTED]")
        self.assertEqual(apply("v", {"action": "redact", "text": "<gone>"}), "<gone>")

    def test_mask_keep_last_and_domain(self):
        self.assertEqual(actions.apply("4111111111111111", {"action": "mask", "keep_last": 4}, key=None, label="CARD"),
                         "************1111")
        self.assertEqual(actions.apply("bob@example.com", {"action": "mask", "keep_domain": True}, key=None, label="EMAIL"),
                         "***@example.com")

    def test_mask_shows_nothing_when_keep_last_covers_the_value(self):
        self.assertEqual(apply("0101", {"action": "mask", "keep_last": 4}), "****")
        self.assertEqual(apply("M-0101", {"action": "mask", "keep_last": 4}), "**0101")
        self.assertEqual(apply("secret", "mask"), "******")

    def test_detected_scope_needs_scrub(self):
        detected = {"action": "redact", "scope": "detected"}
        with self.assertRaisesRegex(ActionError, "scrub"):
            apply("mail a@example.com", detected)
        self.assertEqual(apply("mail a@example.com", detected, scrub=lambda s: s.replace("a@example.com", "<EMAIL>")),
                         "mail <EMAIL>")

    def test_keyed_actions_need_a_key(self):
        for spec in ("hmac", "preserve", "fake", {"action": "date_shift", "key_column": "id"}):
            with self.subTest(spec=spec), self.assertRaisesRegex(ActionError, "key"):
                apply("v", spec, key=None, row={"id": "1"})

    def test_hmac_and_preserve_golden(self):
        self.assertEqual(apply("alice@example.com", "hmac"), "EMAIL_e2143b6a7492")
        self.assertEqual(apply("alice@example.com", {"action": "hmac", "label": "EMAIL"}, label="other"),
                         "EMAIL_e2143b6a7492")
        self.assertEqual(apply("4111111111111111", {"action": "preserve", "keep_last": 4}, label="CARD"),
                         "0476530587831111")
        self.assertEqual(apply("AB-12cd", {"action": "preserve", "letters": True}, label="ID"), "AM-84ir")

    def test_fake_golden(self):
        cases = {"email": "user.82d6dc76@example.com", "name": "Casey Dummy", "phone": "555-0194",
                 "text": "email_82d6dc7640"}
        for kind, want in cases.items():
            with self.subTest(kind=kind):
                self.assertEqual(apply("alice@example.com", {"action": "fake", "kind": kind}), want)
        self.assertEqual(apply("alice@example.com", "fake"), "email_82d6dc7640")
        self.assertEqual(apply("555-0100", {"action": "fake", "kind": "digits"}), "271-3920")

    def test_date_shift_golden(self):
        spec = {"action": "date_shift", "key_column": "cust"}
        self.assertEqual(apply("2024-03-15", spec, row={"cust": "cust-1"}), "2024-04-02")
        self.assertEqual(apply("2024-03-15T10:00:00", dict(spec, span_days=5), row={"cust": "cust-2"}),
                         "2024-03-11T10:00:00")

    def test_date_shift_fails_safe(self):
        spec = {"action": "date_shift", "key_column": "cust"}
        self.assertIsNone(apply("15/03/2024", spec, row={"cust": "cust-1"}))
        self.assertIsNone(apply("2024-03-15", spec, row={"cust": ""}))
        self.assertIsNone(apply("2024-03-15", spec, row=None))

    def test_generalize(self):
        g = lambda value, how, **kw: apply(value, dict({"action": "generalize", "how": how}, **kw))  # noqa: E731
        self.assertEqual(g("born 1984-7-02", "year"), "1984")
        self.assertEqual(g("born 1984-7-02", "month"), "1984-07")
        self.assertEqual(g("in 1984", "year"), "1984")
        self.assertIsNone(g("in 1984", "month"))
        self.assertIsNone(g("unknown", "year"))
        self.assertEqual(g("SW1A 1AA", "zip3"), "SW1")
        self.assertEqual(g("02139-4307", "zip3"), "021")
        self.assertEqual(g("ACME-99", "prefix"), "ACM")
        self.assertEqual(g("ACME-99", "prefix", n=5), "ACME-")
        self.assertEqual(g("47", "bucket", n=10), "40-49")
        self.assertEqual(g("47.5", "bucket", n=5), "45-49")
        self.assertIsNone(g("n/a", "bucket", n=10))


if __name__ == "__main__":
    unittest.main()
