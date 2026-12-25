import unittest

from secret_sink import (
    LOG,
    MASK,
    SecretInSink,
    Vault,
    audit_sinks,
    check_outbound,
    require_clean_sinks,
    scrub_for_log,
)

TOKEN = "tok-abcdef123456"
PASSWORD = "pw-zyxwvu987654"


def vault():
    store = Vault()
    store.record("api_token", TOKEN)
    store.record("db_password", PASSWORD)
    return store


class TheRuleInvertsAtTheBoundary(unittest.TestCase):
    def test_a_resolved_secret_in_a_url_raises_rather_than_masking(self):
        # The defining property: masking at a non-log sink makes a credential in
        # a URL look handled, and the author never learns.
        with self.assertRaises(SecretInSink) as caught:
            check_outbound(
                "https://service.example.com/x?token=%s" % TOKEN,
                vault=vault(),
                sink="navigation",
            )
        message = str(caught.exception)
        self.assertIn("api_token", message)
        self.assertIn("navigation", message)

    def test_the_exception_never_reproduces_the_value(self):
        # This message will itself be logged.
        with self.assertRaises(SecretInSink) as caught:
            check_outbound(TOKEN, vault=vault(), sink="upload")
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_a_clean_value_passes_through_unchanged(self):
        value = "https://service.example.com/x"
        self.assertEqual(check_outbound(value, vault=vault(), sink="navigation"), value)

    def test_the_log_sink_is_refused_by_the_raising_path(self):
        with self.assertRaises(ValueError) as caught:
            check_outbound("anything", vault=vault(), sink=LOG)
        self.assertIn("stops the logging", str(caught.exception))

    def test_an_unnamed_sink_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            check_outbound("x", vault=vault(), sink="")
        self.assertIn("has to say where", str(caught.exception))


class MaskingIsForLogsOnly(unittest.TestCase):
    def test_a_log_value_is_masked_and_returned(self):
        line = scrub_for_log("connecting with %s" % TOKEN, vault=vault())
        self.assertNotIn(TOKEN, line)
        self.assertIn(MASK, line)

    def test_every_resolved_secret_is_masked(self):
        line = scrub_for_log("%s and %s" % (TOKEN, PASSWORD), vault=vault())
        self.assertEqual(line, "%s and %s" % (MASK, MASK))

    def test_a_secret_containing_another_is_masked_whole(self):
        store = Vault()
        store.record("outer", "abcd-efgh-ijkl")
        store.record("inner", "efgh")
        self.assertEqual(scrub_for_log("abcd-efgh-ijkl", vault=store), MASK)

    def test_a_clean_line_is_unchanged(self):
        self.assertEqual(scrub_for_log("nothing here", vault=vault()), "nothing here")


class TheVaultIsTheAuthority(unittest.TestCase):
    def test_recording_returns_the_value_so_it_sits_on_the_resolve_path(self):
        store = Vault()
        self.assertEqual(store.record("k", "abcdef"), "abcdef")

    def test_the_keys_are_reportable_and_the_values_are_not_exposed(self):
        self.assertEqual(vault().keys, ("api_token", "db_password"))

    def test_a_short_value_is_refused_as_untrackable(self):
        # It would match ordinary text and turn every sink check into a false
        # positive.
        with self.assertRaises(ValueError) as caught:
            Vault().record("k", "ab")
        self.assertIn("false positive", str(caught.exception))

    def test_a_keyless_or_empty_record_is_refused(self):
        with self.assertRaises(ValueError):
            Vault().record("", "abcdefgh")
        with self.assertRaises(ValueError):
            Vault().record("k", "")

    def test_an_unknown_secret_shape_is_not_matched(self):
        # The vault is the authority; patterns are not guessed at.
        store = Vault()
        self.assertEqual(store.hits("AKIAEXAMPLEKEYSHAPE"), ())

    def test_a_non_string_value_is_not_scanned(self):
        self.assertEqual(vault().hits(None), ())


class BatchPreflight(unittest.TestCase):
    def test_every_offending_sink_is_reported_rather_than_the_first(self):
        hits = audit_sinks(
            {"navigation": TOKEN, "upload": PASSWORD, "attachment": "clean"},
            vault=vault(),
        )
        self.assertEqual(
            sorted((hit.key, hit.sink) for hit in hits),
            [("api_token", "navigation"), ("db_password", "upload")],
        )

    def test_the_log_sink_is_skipped_in_a_batch(self):
        self.assertEqual(audit_sinks({LOG: TOKEN}, vault=vault()), ())

    def test_require_clean_sinks_raises_listing_every_hit(self):
        with self.assertRaises(SecretInSink) as caught:
            require_clean_sinks({"navigation": TOKEN, "upload": PASSWORD}, vault=vault())
        message = str(caught.exception)
        self.assertIn("2 resolved secret(s)", message)
        self.assertNotIn(TOKEN, message)

    def test_clean_sinks_do_not_raise(self):
        require_clean_sinks({"navigation": "https://service.example.com"}, vault=vault())


if __name__ == "__main__":
    unittest.main()
