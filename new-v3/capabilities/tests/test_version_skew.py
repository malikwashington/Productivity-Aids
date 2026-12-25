import unittest

from version_skew import (
    CONTENT_ERROR,
    DIVERGENT_RESULT,
    FOUND,
    NOT_CHECKED,
    PROVEN,
    REGRESSION,
    SKEW,
    Pair,
    audit,
    require_no_skew,
    skew_only,
)

REVISION = "rev-abc123"


def current_loader(content):
    """Today's loader: understands the newer 'scope' field."""
    if not isinstance(content, dict):
        raise TypeError("expected a mapping")
    return {key: content[key] for key in sorted(content)}


def deployed_loader(content):
    """The deployed loader: rejects anything carrying 'scope'."""
    if not isinstance(content, dict):
        raise TypeError("expected a mapping")
    if "scope" in content:
        raise KeyError("unknown field 'scope'")
    return {key: content[key] for key in sorted(content)}


OLD = Pair("old.json", {"name": "a"})
NEW = Pair("new.json", {"name": "b", "scope": "wide"})
BROKEN = Pair("broken.json", "not a mapping")


class TheOneDirectionalFailure(unittest.TestCase):
    def test_content_only_the_deployed_revision_rejects_is_skew(self):
        # The defining property: today's loader reading older content is what
        # everybody tests; the deployed loader reading newer content is what
        # breaks.
        report = audit(
            [NEW],
            load_current=current_loader,
            load_deployed=deployed_loader,
            deployed_revision=REVISION,
        )
        self.assertEqual(report.status, FOUND)
        finding = report.of_kind(SKEW)[0]
        self.assertEqual(finding.name, "new.json")
        self.assertIn(REVISION, finding.detail)
        self.assertIn("scope", finding.detail)

    def test_content_both_revisions_accept_is_clean(self):
        report = audit(
            [OLD],
            load_current=current_loader,
            load_deployed=deployed_loader,
            deployed_revision=REVISION,
        )
        self.assertTrue(report.ok)
        self.assertEqual(report.checked, 1)


class ClassesAreSeparated(unittest.TestCase):
    def test_content_both_revisions_reject_is_a_content_defect(self):
        report = audit(
            [BROKEN],
            load_current=current_loader,
            load_deployed=deployed_loader,
            deployed_revision=REVISION,
        )
        finding = report.of_kind(CONTENT_ERROR)[0]
        self.assertIn("rather than skew", finding.detail)

    def test_content_only_todays_loader_rejects_is_a_regression(self):
        def strict_current(content):
            raise ValueError("today's loader got stricter")

        report = audit(
            [OLD],
            load_current=strict_current,
            load_deployed=deployed_loader,
            deployed_revision=REVISION,
        )
        self.assertEqual(report.of_kind(REGRESSION)[0].name, "old.json")

    def test_skew_only_filters_to_the_one_class(self):
        report = audit(
            [OLD, NEW, BROKEN],
            load_current=current_loader,
            load_deployed=deployed_loader,
            deployed_revision=REVISION,
        )
        self.assertEqual([f.name for f in skew_only(report)], ["new.json"])
        self.assertEqual(len(report.findings), 2)


class DivergentResults(unittest.TestCase):
    def test_a_quiet_divergence_is_reported_when_asked_for(self):
        # Both loaders accept it and produce different values; nothing fails,
        # and the deployed behaviour is the one that ships.
        report = audit(
            [OLD],
            load_current=current_loader,
            load_deployed=lambda content: {"name": "different"},
            deployed_revision=REVISION,
            compare_results=True,
        )
        self.assertEqual(report.of_kind(DIVERGENT_RESULT)[0].name, "old.json")

    def test_results_are_not_compared_by_default(self):
        report = audit(
            [OLD],
            load_current=current_loader,
            load_deployed=lambda content: {"name": "different"},
            deployed_revision=REVISION,
        )
        self.assertTrue(report.ok)


class NothingCheckedIsNotClean(unittest.TestCase):
    def test_an_empty_pair_set_does_not_pass(self):
        report = audit(
            [],
            load_current=current_loader,
            load_deployed=deployed_loader,
            deployed_revision=REVISION,
        )
        self.assertEqual(report.status, NOT_CHECKED)
        self.assertIn("is not a clean one", report.reason)
        self.assertFalse(report.ok)


class TheRevisionIsNamed(unittest.TestCase):
    def test_an_unnamed_deployed_revision_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            audit([OLD], load_current=current_loader, load_deployed=deployed_loader, deployed_revision="")
        self.assertIn("is not evidence", str(caught.exception))

    def test_the_revision_travels_into_the_report(self):
        report = audit(
            [OLD],
            load_current=current_loader,
            load_deployed=deployed_loader,
            deployed_revision=REVISION,
        )
        self.assertEqual(report.deployed_revision, REVISION)
        self.assertIn(REVISION, report.reason)


class BothLoadersAreInjected(unittest.TestCase):
    def test_every_pair_reaches_both_loaders(self):
        seen = []
        audit(
            [OLD, NEW],
            load_current=lambda c: seen.append(("current", c)) or c,
            load_deployed=lambda c: seen.append(("deployed", c)) or c,
            deployed_revision=REVISION,
        )
        self.assertEqual(len(seen), 4)


class RequireNoSkew(unittest.TestCase):
    def test_raises_on_skew(self):
        with self.assertRaises(ValueError) as caught:
            require_no_skew(
                [NEW],
                load_current=current_loader,
                load_deployed=deployed_loader,
                deployed_revision=REVISION,
            )
        self.assertIn("new.json", str(caught.exception))

    def test_raises_on_an_empty_pair_set(self):
        with self.assertRaises(ValueError):
            require_no_skew(
                [],
                load_current=current_loader,
                load_deployed=deployed_loader,
                deployed_revision=REVISION,
            )

    def test_a_readable_set_does_not_raise(self):
        self.assertTrue(
            require_no_skew(
                [OLD],
                load_current=current_loader,
                load_deployed=deployed_loader,
                deployed_revision=REVISION,
            ).ok
        )


if __name__ == "__main__":
    unittest.main()
