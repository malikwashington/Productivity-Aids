"""Tests for single_root.

The defining behaviour: a name with two existing candidates is refused rather than resolved, because
no choice here can match what every resolver will do. A suite that validated the resolved value would
pass against a green static check that checked a different program from the one that runs.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import single_root as sr  # noqa: E402


def existing(*paths):
    present = set(paths)
    return lambda candidate: candidate in present


class TestAmbiguityIsRefused(unittest.TestCase):
    def test_two_existing_candidates_are_ambiguous(self):
        """The defining behaviour: the typechecker and the runtime loader may disagree."""
        got = sr.check(
            {"@pages": ["src/pages", "src/legacy-pages"]},
            exists=existing("src/pages", "src/legacy-pages"),
        )
        reasons = {finding.reason for finding in got}
        self.assertIn("ambiguous", reasons)

    def test_one_existing_candidate_is_fine(self):
        got = sr.check({"@pages": ["src/pages", "src/fallback"]}, exists=existing("src/pages"))
        self.assertEqual(got, [])

    def test_resolve_refuses_rather_than_picking(self):
        """No third opinion helps when two resolvers already choose differently."""
        with self.assertRaises(sr.Ambiguous) as caught:
            sr.resolve(
                "@pages",
                {"@pages": ["src/pages", "src/other-pages"]},
                exists=existing("src/pages", "src/other-pages"),
            )
        self.assertIn("no choice here can match", str(caught.exception))

    def test_resolve_returns_the_single_live_candidate(self):
        got = sr.resolve(
            "@pages", {"@pages": ["src/pages", "src/fallback"]}, exists=existing("src/pages")
        )
        self.assertEqual(got, "src/pages")

    def test_a_non_existent_candidate_is_not_ambiguity(self):
        """A mapping may legitimately list fallbacks; only the present ones compete."""
        got = sr.check(
            {"@pages": ["src/pages", "src/not-there", "src/also-not-there"]},
            exists=existing("src/pages"),
        )
        self.assertEqual(got, [])


class TestRetiredTargets(unittest.TestCase):
    def test_a_retired_looking_target_is_reported_even_when_alone(self):
        """Resolving into a superseded tree is a defect whether or not anything competes."""
        got = sr.check({"@pages": ["src/pages-backup"]}, exists=existing("src/pages-backup"))
        self.assertEqual([finding.reason for finding in got], ["retired"])

    def test_the_markers_cover_the_usual_spellings(self):
        for marker in ("backup", "retired", "legacy", "old", "deprecated", "archive", "_bak"):
            got = sr.check({"@x": [f"src/{marker}-thing"]}, exists=existing(f"src/{marker}-thing"))
            self.assertTrue(got, f"{marker} should be flagged")

    def test_matching_is_case_insensitive(self):
        got = sr.check({"@x": ["src/LEGACY"]}, exists=existing("src/LEGACY"))
        self.assertTrue(got)

    def test_an_ambiguous_retired_pair_reports_both_problems(self):
        got = sr.check(
            {"@pages": ["src/pages", "src/pages-old"]},
            exists=existing("src/pages", "src/pages-old"),
        )
        self.assertEqual({finding.reason for finding in got}, {"ambiguous", "retired"})

    def test_a_clean_target_is_not_flagged(self):
        got = sr.check({"@pages": ["src/pages"]}, exists=existing("src/pages"))
        self.assertEqual(got, [])

    def test_custom_markers_can_be_supplied(self):
        got = sr.check(
            {"@x": ["src/v1"]}, exists=existing("src/v1"), retired_markers=("v1",)
        )
        self.assertEqual([finding.reason for finding in got], ["retired"])


class TestMissingTargets(unittest.TestCase):
    def test_a_name_with_no_live_candidate_is_reported(self):
        got = sr.check({"@gone": ["src/nowhere"]}, exists=existing())
        self.assertEqual([finding.reason for finding in got], ["missing"])

    def test_resolve_raises_for_it(self):
        with self.assertRaises(sr.Ambiguous) as caught:
            sr.resolve("@gone", {"@gone": ["src/nowhere"]}, exists=existing())
        self.assertIn("nothing resolves it", str(caught.exception))

    def test_an_unknown_name_raises(self):
        with self.assertRaises(sr.Ambiguous):
            sr.resolve("@unknown", {"@pages": ["src/pages"]}, exists=existing("src/pages"))


class TestReporting(unittest.TestCase):
    def test_findings_are_sorted_by_name(self):
        got = sr.check(
            {"@z": ["z-backup"], "@a": ["a-backup"]}, exists=existing("z-backup", "a-backup")
        )
        self.assertEqual([finding.name for finding in got], ["@a", "@z"])

    def test_describe_explains_the_ambiguous_case(self):
        got = sr.check({"@p": ["one", "two"]}, exists=existing("one", "two"))
        text = got[0].describe()
        self.assertIn("may disagree", text)
        self.assertIn("one", text)

    def test_describe_explains_the_retired_case(self):
        got = sr.check({"@p": ["p-legacy"]}, exists=existing("p-legacy"))
        self.assertIn("retired-looking", got[0].describe())

    def test_describe_explains_the_missing_case(self):
        got = sr.check({"@p": ["nope"]}, exists=existing())
        self.assertIn("nothing resolves it", got[0].describe())

    def test_the_candidates_are_carried(self):
        got = sr.check({"@p": ["one", "two"]}, exists=existing("one", "two"))
        self.assertEqual(got[0].candidates, ["one", "two"])

    def test_an_empty_mapping_gives_no_findings(self):
        self.assertEqual(sr.check({}, exists=existing()), [])


class TestNonPathNames(unittest.TestCase):
    def test_it_works_for_environment_resolution(self):
        """The 'five different answers to which environment am I running against' case."""
        resolvers = {"env": ["ENV_VAR:APP_ENV", "file:config/env.json"]}
        got = sr.check(
            resolvers, exists=existing("ENV_VAR:APP_ENV", "file:config/env.json"),
            retired_markers=(),
        )
        self.assertEqual([finding.reason for finding in got], ["ambiguous"])

    def test_one_resolver_is_fine(self):
        resolvers = {"env": ["ENV_VAR:APP_ENV", "file:config/env.json"]}
        self.assertEqual(
            sr.resolve("env", resolvers, exists=existing("ENV_VAR:APP_ENV")), "ENV_VAR:APP_ENV"
        )


if __name__ == "__main__":
    unittest.main()
