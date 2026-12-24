import unittest

from catalog_parity import (
    FIELD_ABSENT,
    MANIFEST_WITHOUT_ROW,
    MISMATCH,
    ROW_WITHOUT_MANIFEST,
    assert_parity,
    compare,
)

MANIFESTS = {
    "alpha": {"version": "2.0", "owner": "data-owner"},
    "beta": {"version": "1.4", "owner": "reviewer"},
}
CATALOG = {
    "alpha": {"version": "2.0", "owner": "data-owner"},
    "beta": {"version": "1.4", "owner": "reviewer"},
}


class BothDirections(unittest.TestCase):
    def test_matching_sides_are_clean(self):
        report = compare(MANIFESTS, CATALOG, fields=("version", "owner"))
        self.assertTrue(report.ok)
        self.assertEqual(report.checked, 2)

    def test_a_catalog_row_with_no_manifest_is_its_own_class(self):
        catalog = dict(CATALOG, gamma={"version": "0.1", "owner": "reviewer"})
        report = compare(MANIFESTS, catalog, fields=("version",))
        defect = report.of_kind(ROW_WITHOUT_MANIFEST)[0]
        self.assertEqual(defect.name, "gamma")
        self.assertIn("cannot see this at all", defect.detail)

    def test_a_manifest_with_no_catalog_row_is_its_own_class(self):
        manifests = dict(MANIFESTS, delta={"version": "0.1", "owner": "reviewer"})
        report = compare(manifests, CATALOG, fields=("version",))
        defect = report.of_kind(MANIFEST_WITHOUT_ROW)[0]
        self.assertEqual(defect.name, "delta")
        self.assertIn("only see the catalog", defect.detail)

    def test_both_one_sided_classes_appear_together(self):
        manifests = dict(MANIFESTS, delta={"version": "0.1"})
        catalog = dict(CATALOG, gamma={"version": "0.1"})
        report = compare(manifests, catalog, fields=("version",))
        self.assertEqual(len(report.of_kind(ROW_WITHOUT_MANIFEST)), 1)
        self.assertEqual(len(report.of_kind(MANIFEST_WITHOUT_ROW)), 1)


class NeitherSideIsAuthoritative(unittest.TestCase):
    def test_a_mismatch_reports_both_values(self):
        catalog = dict(CATALOG, alpha={"version": "2.1", "owner": "data-owner"})
        report = compare(MANIFESTS, catalog, fields=("version", "owner"))
        defect = report.of_kind(MISMATCH)[0]
        self.assertEqual((defect.manifest_value, defect.catalog_value), ("2.0", "2.1"))
        self.assertIn("which one a consumer believes", defect.detail)

    def test_the_mismatch_names_the_field(self):
        catalog = dict(CATALOG, beta={"version": "1.4", "owner": "someone-else"})
        report = compare(MANIFESTS, catalog, fields=("version", "owner"))
        self.assertEqual(report.of_kind(MISMATCH)[0].field, "owner")


class MissingFields(unittest.TestCase):
    def test_a_declared_field_absent_from_one_side_is_a_defect(self):
        catalog = dict(CATALOG, alpha={"version": "2.0"})
        report = compare(MANIFESTS, catalog, fields=("version", "owner"))
        defect = report.of_kind(FIELD_ABSENT)[0]
        self.assertEqual(defect.field, "owner")
        self.assertIn("the catalog row", defect.detail)

    def test_an_absent_field_on_the_manifest_side_says_so(self):
        manifests = dict(MANIFESTS, alpha={"version": "2.0"})
        report = compare(manifests, CATALOG, fields=("version", "owner"))
        self.assertIn("the manifest", report.of_kind(FIELD_ABSENT)[0].detail)


class UnverifiableRowsAreCountedNotSkipped(unittest.TestCase):
    def test_a_declared_external_row_is_counted_and_reported(self):
        # The defining property: excluding what could not be checked turns
        # "we checked 2 of 3" into "we checked everything".
        catalog = dict(CATALOG, remote={"version": "9.9"})
        report = compare(
            MANIFESTS, catalog, fields=("version",), external=("remote",)
        )
        self.assertTrue(report.ok)
        self.assertEqual(report.unverifiable, ("remote",))
        self.assertIn("1 unverifiable", report.describe())

    def test_an_external_name_that_does_have_a_manifest_is_still_compared(self):
        report = compare(MANIFESTS, CATALOG, fields=("version",), external=("alpha",))
        self.assertEqual(report.checked, 2)
        self.assertEqual(report.unverifiable, ())

    def test_the_describe_line_separates_checked_from_unverifiable(self):
        catalog = dict(CATALOG, remote={"version": "9.9"})
        line = compare(
            MANIFESTS, catalog, fields=("version",), external=("remote",)
        ).describe()
        self.assertIn("2 name(s) checked", line)


class FieldsMustBeDeclared(unittest.TestCase):
    def test_comparing_over_no_fields_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            compare(MANIFESTS, CATALOG, fields=())
        self.assertIn("passes on every pair", str(caught.exception))


class AssertParity(unittest.TestCase):
    def test_raises_with_the_unverifiable_count_in_the_message(self):
        catalog = dict(CATALOG, alpha={"version": "2.1", "owner": "data-owner"}, remote={})
        with self.assertRaises(ValueError) as caught:
            assert_parity(
                MANIFESTS, catalog, fields=("version",), external=("remote",)
            )
        message = str(caught.exception)
        self.assertIn("unverifiable", message)
        self.assertIn("alpha.version", message)

    def test_returns_the_report_on_parity(self):
        report = assert_parity(MANIFESTS, CATALOG, fields=("version", "owner"))
        self.assertTrue(report.ok)


if __name__ == "__main__":
    unittest.main()
