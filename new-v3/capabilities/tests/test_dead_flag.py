import unittest

from dead_flag import (
    READ,
    READ_ONLY,
    TEST_ONLY_READER,
    WRITE,
    WRITE_ONLY,
    Site,
    assert_no_dead_flags,
    audit,
)


class WritesAndReadsAreSeparate(unittest.TestCase):
    def test_a_key_set_everywhere_and_read_nowhere_is_dead(self):
        # The defining property: three references look like life to a
        # reference-counting lint.
        sites = [
            Site("deploy/a.yaml", "RETRY_LIMIT", WRITE),
            Site("deploy/b.yaml", "RETRY_LIMIT", WRITE),
            Site("deploy/c.yaml", "RETRY_LIMIT", WRITE),
        ]
        report = audit(sites)
        finding = report.of_kind(WRITE_ONLY)[0]
        self.assertEqual(finding.key, "RETRY_LIMIT")
        self.assertEqual(len(finding.write_paths), 3)
        self.assertIn("conclude the problem is elsewhere", finding.detail)

    def test_a_key_both_written_and_read_is_alive(self):
        sites = [
            Site("deploy/a.yaml", "RETRY_LIMIT", WRITE),
            Site("src/client.py", "RETRY_LIMIT", READ),
        ]
        self.assertTrue(audit(sites).ok)

    def test_a_key_read_and_never_set_always_takes_its_fallback(self):
        sites = [Site("src/client.py", "RETRY_LIMIT", READ)]
        finding = audit(sites).of_kind(READ_ONLY)[0]
        self.assertIn("always takes its fallback", finding.detail)


class TestsDoNotCountAsReaders(unittest.TestCase):
    def test_a_flag_read_only_by_its_own_test_is_its_own_finding(self):
        # The exact shape a removed feature leaves behind.
        sites = [
            Site("deploy/a.yaml", "LEGACY_MODE", WRITE),
            Site("tests/test_legacy.py", "LEGACY_MODE", READ),
        ]
        report = audit(sites)
        finding = report.of_kind(TEST_ONLY_READER)[0]
        self.assertEqual(finding.read_paths, ("tests/test_legacy.py",))
        self.assertIn("removed feature leaves behind", finding.detail)

    def test_a_shipping_reader_alongside_a_test_reader_is_alive(self):
        sites = [
            Site("deploy/a.yaml", "MODE", WRITE),
            Site("tests/test_mode.py", "MODE", READ),
            Site("src/app.py", "MODE", READ),
        ]
        self.assertTrue(audit(sites).ok)

    def test_the_test_path_markers_are_configurable(self):
        sites = [
            Site("deploy/a.yaml", "MODE", WRITE),
            Site("spec/mode_spec.rb", "MODE", READ),
        ]
        self.assertTrue(audit(sites).ok)
        self.assertFalse(audit(sites, test_path_markers=("spec",)).ok)

    def test_a_test_only_read_is_not_silently_dropped(self):
        # It is recorded and reported as test-only, which is a different finding
        # from dead.
        sites = [
            Site("deploy/a.yaml", "MODE", WRITE),
            Site("tests/test_mode.py", "MODE", READ),
        ]
        report = audit(sites)
        self.assertEqual(report.of_kind(WRITE_ONLY), ())
        self.assertEqual(len(report.of_kind(TEST_ONLY_READER)), 1)


class SeveralKeys(unittest.TestCase):
    def test_each_key_is_judged_independently(self):
        sites = [
            Site("deploy/a.yaml", "ALIVE", WRITE),
            Site("src/app.py", "ALIVE", READ),
            Site("deploy/a.yaml", "DEAD", WRITE),
            Site("src/app.py", "GHOST", READ),
        ]
        report = audit(sites)
        self.assertEqual(report.keys_examined, 3)
        self.assertEqual(report.of_kind(WRITE_ONLY)[0].key, "DEAD")
        self.assertEqual(report.of_kind(READ_ONLY)[0].key, "GHOST")

    def test_an_empty_site_set_is_clean(self):
        report = audit([])
        self.assertTrue(report.ok)
        self.assertEqual(report.keys_examined, 0)


class SiteValidation(unittest.TestCase):
    def test_an_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            audit([Site("a", "K", "reference")])
        self.assertIn("reference", str(caught.exception))


class AssertNoDeadFlags(unittest.TestCase):
    def test_raises_naming_the_key(self):
        with self.assertRaises(ValueError) as caught:
            assert_no_dead_flags([Site("deploy/a.yaml", "RETRY_LIMIT", WRITE)])
        message = str(caught.exception)
        self.assertIn("RETRY_LIMIT", message)
        self.assertIn("1 of 1 key(s)", message)

    def test_a_live_key_does_not_raise(self):
        assert_no_dead_flags(
            [Site("deploy/a.yaml", "K", WRITE), Site("src/app.py", "K", READ)]
        )


if __name__ == "__main__":
    unittest.main()
