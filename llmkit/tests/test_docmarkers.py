import unittest

from llmkit import docmarkers as dm

DOC = """# Title

Hand-written intro.

<!-- BEGIN GENERATED: modules — do not edit by hand -->
stale
<!-- END GENERATED: modules -->

Outro.
"""


class SpliceTest(unittest.TestCase):
    def test_replaces_only_the_block_and_is_idempotent(self):
        out = dm.splice(DOC, {"modules": "- a\n- b\n"})
        self.assertIn("- a\n- b\n<!-- END", out)
        self.assertTrue(out.startswith("# Title\n\nHand-written intro.\n"))
        self.assertTrue(out.endswith("\nOutro.\n"))
        self.assertEqual(dm.splice(out, {"modules": "- a\n- b\n"}), out)
        self.assertTrue(dm.is_current(out, {"modules": "- a\n- b"}))
        self.assertFalse(dm.is_current(DOC, {"modules": "- a"}))

    def test_malformed_pairs_raise(self):
        begin, end = dm.marker_pair("x")
        for bad in (begin, end, f"{begin}\n{begin}\n{end}",
                    f"{begin}\n<!-- END GENERATED: y -->",
                    f"{begin}\n{end}\n{begin}\n{end}"):
            with self.assertRaises(dm.MarkerError, msg=bad):
                dm.blocks(bad)

    def test_unknown_or_unrendered_section_raises(self):
        with self.assertRaises(dm.MarkerError):
            dm.splice(DOC, {})
        with self.assertRaises(dm.MarkerError):
            dm.splice(DOC, {"modules": ""}, known={"other"})


if __name__ == "__main__":
    unittest.main()
