import unittest

from supersession_sweep import (
    Exemption,
    Term,
    assert_retired,
    dated_record,
    quoted_material,
    sweep,
    validate_terms,
)

TERMS = [Term(retired="old-name", replacement="new-name", since="2026-03-02")]


class CurrentTextIsSwept(unittest.TestCase):
    def test_a_retired_term_in_instructional_text_is_a_hit(self):
        report = sweep({"guide.md": "Register the job with old-name."}, TERMS)
        self.assertFalse(report.ok)
        self.assertEqual(report.hits[0].line_number, 1)
        self.assertEqual(report.hits[0].replacement, "new-name")

    def test_matching_is_word_bounded(self):
        report = sweep({"g.md": "the old-names-registry is unrelated"}, TERMS)
        self.assertTrue(report.ok)

    def test_matching_ignores_case(self):
        self.assertFalse(sweep({"g.md": "Old-Name here"}, TERMS).ok)

    def test_clean_text_is_clean(self):
        self.assertTrue(sweep({"g.md": "Register the job with new-name."}, TERMS).ok)


class HistoryKeepsItsWord(unittest.TestCase):
    def test_a_dated_line_is_exempt_rather_than_flagged(self):
        # The defining property: "on 2026-03-02 we chose old-name" is true and
        # must keep saying old-name; a sweep that flags it gets switched off.
        documents = {"decisions.md": "On 2026-03-02 we chose old-name."}
        report = sweep(documents, TERMS, exempt_regions=(dated_record(),))
        self.assertTrue(report.ok)
        self.assertEqual(len(report.skips), 1)

    def test_quoted_material_is_exempt(self):
        documents = {"thread.md": "> we are standardising on old-name"}
        report = sweep(documents, TERMS, exempt_regions=(quoted_material(),))
        self.assertTrue(report.ok)

    def test_the_supersession_notice_itself_may_name_the_term(self):
        documents = {"docs/supersessions.md": "old-name is replaced by new-name"}
        report = sweep(documents, TERMS, exempt_paths=("supersessions.md",))
        self.assertTrue(report.ok)
        self.assertIn("path exempt", report.skips[0].reason)

    def test_an_exemption_does_not_cover_neighbouring_lines(self):
        documents = {"d.md": "On 2026-03-02 we chose old-name.\nUse old-name going forward."}
        report = sweep(documents, TERMS, exempt_regions=(dated_record(),))
        self.assertEqual(len(report.hits), 1)
        self.assertEqual(report.hits[0].line_number, 2)


class SkipsAreReported(unittest.TestCase):
    def test_every_skip_carries_the_rule_that_excused_it(self):
        # An exemption nobody can see is an exemption nobody retires.
        documents = {"d.md": "On 2026-03-02 we chose old-name."}
        report = sweep(
            documents, TERMS, exempt_regions=(Exemption(r"\d{4}-\d{2}-\d{2}", "dated"),)
        )
        self.assertEqual(report.skips[0].reason, "dated")
        self.assertEqual(report.skips[0].term, "old-name")


class TermDeclarations(unittest.TestCase):
    def test_a_term_with_no_replacement_is_rejected(self):
        with self.assertRaises(ValueError) as caught:
            validate_terms([Term("old-name", "")])
        self.assertIn("no replacement", str(caught.exception))

    def test_a_term_that_is_its_own_replacement_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_terms([Term("old-name", "OLD-NAME")])

    def test_an_empty_retired_term_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_terms([Term("  ", "new-name")])

    def test_a_sound_term_validates(self):
        validate_terms(TERMS)


class NothingIsEdited(unittest.TestCase):
    def test_the_documents_are_returned_unchanged(self):
        documents = {"g.md": "old-name"}
        sweep(documents, TERMS)
        self.assertEqual(documents, {"g.md": "old-name"})


class AssertRetired(unittest.TestCase):
    def test_raises_naming_the_replacement(self):
        with self.assertRaises(ValueError) as caught:
            assert_retired({"g.md": "use old-name"}, TERMS)
        message = str(caught.exception)
        self.assertIn("new-name", message)
        self.assertIn("g.md:1", message)

    def test_exempt_text_does_not_raise(self):
        assert_retired(
            {"d.md": "On 2026-03-02 we chose old-name."},
            TERMS,
            exempt_regions=(dated_record(),),
        )


if __name__ == "__main__":
    unittest.main()
