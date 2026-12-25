import unittest

from doc_claims import (
    BROKEN_PATH,
    MALFORMED_CLAIM,
    STALE_COUNT,
    UNVERIFIABLE_COUNT,
    assert_claims_hold,
    check,
    counts_claimed,
    paths_claimed,
)

TREE = frozenset({"scripts/build.sh", "docs/guide.md"})
POPULATIONS = {"modules": 23, "connectors": 4}


def exists(path):
    return path in TREE


def population(name):
    return POPULATIONS.get(name)


class PathClaims(unittest.TestCase):
    def test_an_inline_code_path_is_extracted(self):
        claims = paths_claimed("Run `scripts/build.sh` first.")
        self.assertEqual(claims[0].path, "scripts/build.sh")
        self.assertEqual(claims[0].line_number, 1)

    def test_a_link_target_is_extracted(self):
        self.assertEqual(paths_claimed("See [the guide](docs/guide.md).")[0].path, "docs/guide.md")

    def test_inline_code_without_a_separator_is_not_a_path(self):
        self.assertEqual(paths_claimed("the `verify` function"), ())

    def test_a_broken_path_is_a_finding(self):
        report = check("Run `scripts/gone.sh`.", exists=exists, population=population)
        finding = report.of_kind(BROKEN_PATH)[0]
        self.assertEqual(finding.subject, "scripts/gone.sh")
        self.assertIn("distrusts the whole document", finding.detail)

    def test_a_resolving_path_is_clean(self):
        report = check("Run `scripts/build.sh`.", exists=exists, population=population)
        self.assertTrue(report.ok)
        self.assertEqual(report.paths_checked, 1)


class CountClaimsNameTheirPopulation(unittest.TestCase):
    def test_a_comment_marker_claim_is_extracted(self):
        claims = counts_claimed("There are <!-- count: modules -->23<!-- /count --> modules.")
        self.assertEqual((claims[0].population, claims[0].declared), ("modules", 23))

    def test_a_brace_claim_is_extracted(self):
        claims = counts_claimed("Modules: {count:modules=23}")
        self.assertEqual((claims[0].population, claims[0].declared), ("modules", 23))

    def test_a_bare_number_in_prose_is_not_a_claim(self):
        # A count without a marker cannot be checked, so it is not claimed here.
        self.assertEqual(counts_claimed("There are 23 modules."), ())

    def test_a_matching_count_is_clean(self):
        report = check("{count:modules=23}", exists=exists, population=population)
        self.assertTrue(report.ok)
        self.assertEqual(report.counts_checked, 1)

    def test_a_stale_count_reports_both_numbers(self):
        report = check("{count:connectors=16}", exists=exists, population=population)
        finding = report.of_kind(STALE_COUNT)[0]
        self.assertIn("says 16", finding.detail)
        self.assertIn("holds 4", finding.detail)


class UnknownPopulationsAreNotPasses(unittest.TestCase):
    def test_a_population_that_cannot_be_recomputed_is_unverifiable(self):
        report = check("{count:widgets=5}", exists=exists, population=population)
        finding = report.of_kind(UNVERIFIABLE_COUNT)[0]
        self.assertIn("not a correct one", finding.detail)

    def test_a_genuinely_empty_population_is_checked_normally(self):
        # None means "I do not know"; zero means "there are none", and those are
        # different answers.
        report = check(
            "{count:widgets=0}", exists=exists, population=lambda name: 0
        )
        self.assertTrue(report.ok)

    def test_a_claim_of_one_against_an_empty_population_is_stale_not_unverifiable(self):
        report = check("{count:widgets=1}", exists=exists, population=lambda name: 0)
        self.assertEqual(len(report.of_kind(STALE_COUNT)), 1)

    def test_a_negative_count_is_malformed(self):
        report = check("{count:modules=-3}", exists=exists, population=population)
        self.assertEqual(len(report.of_kind(MALFORMED_CLAIM)), 1)


class ResolversAreInjected(unittest.TestCase):
    def test_neither_resolver_is_called_without_a_claim(self):
        calls = []
        check(
            "plain prose with no claims",
            exists=lambda p: calls.append(("exists", p)) or True,
            population=lambda n: calls.append(("population", n)) or 0,
        )
        self.assertEqual(calls, [])

    def test_the_population_resolver_sees_the_declared_name(self):
        seen = []
        check(
            "{count:modules=23}",
            exists=exists,
            population=lambda name: seen.append(name) or 23,
        )
        self.assertEqual(seen, ["modules"])


class LineNumbers(unittest.TestCase):
    def test_every_finding_carries_its_line(self):
        text = "intro\n\nRun `scripts/gone.sh`.\n{count:connectors=16}\n"
        report = check(text, exists=exists, population=population)
        lines = {f.line_number for f in report.findings}
        self.assertEqual(lines, {3, 4})


class AssertClaimsHold(unittest.TestCase):
    def test_raises_with_the_counts_checked(self):
        with self.assertRaises(ValueError) as caught:
            assert_claims_hold(
                "Run `scripts/gone.sh`. {count:connectors=16}",
                exists=exists,
                population=population,
            )
        message = str(caught.exception)
        self.assertIn("2 claim(s) do not hold", message)
        self.assertIn("1 path(s), 1 count(s) checked", message)

    def test_a_sound_document_does_not_raise(self):
        assert_claims_hold(
            "Run `scripts/build.sh`. {count:modules=23}",
            exists=exists,
            population=population,
        )


if __name__ == "__main__":
    unittest.main()
