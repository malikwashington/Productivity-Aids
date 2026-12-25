import unittest

from ignore_contract import (
    LOCK_FILE,
    SECRET_SHAPED,
    TRACKED_BUT_IGNORED,
    assert_contract,
    parse_ignore,
    scan,
)


def kinds(found):
    return [v.kind for v in found]


class TheIndexIsTheEvidence(unittest.TestCase):
    def test_a_tracked_path_the_ignore_file_claims_to_exclude_is_a_violation(self):
        # The defining property: an ignore rule has no effect on a path already
        # added, so reviewing the ignore file finds nothing.
        found = scan(["build/output.bin"], ignore_patterns=("build/",))
        self.assertEqual(kinds(found), [TRACKED_BUT_IGNORED])
        self.assertIn("already added", found[0].reason)

    def test_a_bare_directory_name_matches_anywhere_in_the_path(self):
        found = scan(["src/__pycache__/x.pyc"], ignore_patterns=("__pycache__",))
        self.assertEqual(kinds(found), [TRACKED_BUT_IGNORED])

    def test_a_glob_pattern_matches_the_basename(self):
        self.assertEqual(kinds(scan(["a/b.log"], ignore_patterns=("*.log",))), [TRACKED_BUT_IGNORED])

    def test_a_path_no_pattern_covers_is_clean(self):
        self.assertEqual(scan(["src/app.py"], ignore_patterns=("build/", "*.log")), ())

    def test_one_violation_per_path_for_the_ignore_class(self):
        found = scan(["build/a.log"], ignore_patterns=("build/", "*.log"))
        self.assertEqual(len(found), 1)


class Negations(unittest.TestCase):
    def test_a_negated_pattern_excuses_a_tracked_path(self):
        # A negation re-includes a path on purpose; treating it as an ignore rule
        # would report every deliberately-tracked file.
        found = scan(
            ["build/keep.txt"], ignore_patterns=("build/",), negations=("build/keep.txt",)
        )
        self.assertEqual(found, ())

    def test_parse_ignore_separates_patterns_from_negations(self):
        text = "# comment\n\nbuild/\n*.log\n!build/keep.txt\n"
        patterns, negations = parse_ignore(text)
        self.assertEqual(patterns, ("build/", "*.log"))
        self.assertEqual(negations, ("build/keep.txt",))

    def test_comments_and_blank_lines_are_dropped(self):
        self.assertEqual(parse_ignore("# only a comment\n\n"), ((), ()))


class SecretShapedBasenames(unittest.TestCase):
    def test_a_bare_env_file_is_flagged(self):
        # The motivating miss: the usual list covers the dotted spellings.
        self.assertEqual(kinds(scan(["config/env"])), [SECRET_SHAPED])

    def test_the_dotted_spellings_are_flagged(self):
        for name in (".env", ".env.local", "service.env"):
            with self.subTest(name=name):
                self.assertEqual(kinds(scan([name])), [SECRET_SHAPED])

    def test_credential_and_registry_names_are_flagged(self):
        for name in ("credentials", "secrets", ".npmrc", ".netrc", "id_rsa"):
            with self.subTest(name=name):
                self.assertEqual(kinds(scan(["a/" + name])), [SECRET_SHAPED])

    def test_key_and_keystore_suffixes_are_flagged(self):
        for name in ("server.pem", "client.key", "store.jks", "bundle.p12"):
            with self.subTest(name=name):
                self.assertEqual(kinds(scan(["certs/" + name])), [SECRET_SHAPED])

    def test_matching_is_case_insensitive(self):
        self.assertEqual(kinds(scan(["a/CREDENTIALS"])), [SECRET_SHAPED])

    def test_an_ordinary_name_is_not_flagged(self):
        self.assertEqual(scan(["src/environment.py", "docs/keys.md"]), ())

    def test_a_secret_shaped_name_is_flagged_even_when_the_ignore_file_excuses_it(self):
        found = scan([".env"], ignore_patterns=(".env",))
        self.assertIn(SECRET_SHAPED, kinds(found))
        self.assertIn(TRACKED_BUT_IGNORED, kinds(found))


class LockFiles(unittest.TestCase):
    def test_an_office_lock_file_is_flagged(self):
        found = scan(["docs/~$plan.docx"])
        self.assertEqual(kinds(found), [LOCK_FILE])
        self.assertIn("abort a history-wide content scan", found[0].reason)

    def test_the_other_lock_spellings_are_flagged(self):
        for name in (".~lock.sheet.ods#", "notes.swp"):
            with self.subTest(name=name):
                self.assertEqual(kinds(scan(["a/" + name])), [LOCK_FILE])


class OutputIsSafeToPrint(unittest.TestCase):
    def test_no_finding_carries_file_content(self):
        # The capability never reads content, so there is none to leak; the
        # signature takes paths only.
        found = scan(["config/env"], ignore_patterns=())
        self.assertEqual(set(found[0]._fields), {"path", "reason", "kind"})


class AssertContract(unittest.TestCase):
    def test_raises_naming_the_path_and_the_count(self):
        with self.assertRaises(ValueError) as caught:
            assert_contract(["config/env", "build/x"], ignore_patterns=("build/",))
        message = str(caught.exception)
        self.assertIn("2 tracked path(s)", message)
        self.assertIn("config/env", message)

    def test_a_clean_index_does_not_raise(self):
        assert_contract(["src/app.py"], ignore_patterns=("build/",))


if __name__ == "__main__":
    unittest.main()
