import unittest

from monolith_pin import (
    ADDED,
    CHANGED,
    KEYS_CHANGED,
    MODULE_LEVEL_CHANGED,
    REMOVED,
    assert_unchanged,
    diff,
    pin,
)

SOURCE = '''\
"""Module docstring."""
THRESHOLD = 30

def compute(value):
    """Doc."""
    # a comment
    return value * 2

class Holder:
    def get(self):
        return 1
'''


def kinds(changes):
    return [c.kind for c in changes]


class NothingIsImported(unittest.TestCase):
    def test_a_file_with_import_time_side_effects_can_still_be_pinned(self):
        # The defining property: this is the class of file nothing else checks.
        source = "import sys\nsys.exit(1)\n\ndef f():\n    return 1\n"
        pinned = pin(source)
        self.assertIn("f", pinned.definitions)


class FormattingDoesNotMoveThePin(unittest.TestCase):
    def test_changing_a_docstring_does_not_change_the_digest(self):
        changed = SOURCE.replace('"""Doc."""', '"""A much longer explanation."""')
        self.assertEqual(pin(SOURCE).definitions["compute"], pin(changed).definitions["compute"])

    def test_changing_a_comment_does_not_change_the_digest(self):
        changed = SOURCE.replace("# a comment", "# a different comment")
        self.assertEqual(diff(pin(SOURCE), pin(changed)), ())

    def test_adding_blank_lines_does_not_change_the_digest(self):
        changed = SOURCE.replace("    return value * 2", "\n    return value * 2\n")
        self.assertEqual(diff(pin(SOURCE), pin(changed)), ())

    def test_the_module_docstring_does_not_affect_the_module_digest(self):
        changed = SOURCE.replace('"""Module docstring."""', '"""Rewritten."""')
        self.assertEqual(pin(SOURCE).module_level_digest, pin(changed).module_level_digest)


class BehaviourMovesThePin(unittest.TestCase):
    def test_a_changed_function_body_is_reported(self):
        changed = SOURCE.replace("return value * 2", "return value * 3")
        changes = diff(pin(SOURCE), pin(changed))
        self.assertEqual(kinds(changes), [CHANGED])
        self.assertEqual(changes[0].name, "compute")

    def test_an_added_definition_is_reported(self):
        changed = SOURCE + "\ndef extra():\n    return 0\n"
        changes = diff(pin(SOURCE), pin(changed))
        self.assertEqual(kinds(changes), [ADDED])
        self.assertEqual(changes[0].name, "extra")

    def test_a_removed_definition_is_reported(self):
        changed = SOURCE.replace("class Holder:\n    def get(self):\n        return 1\n", "")
        self.assertIn(REMOVED, kinds(diff(pin(SOURCE), pin(changed))))

    def test_a_changed_method_moves_its_class_digest(self):
        changed = SOURCE.replace("return 1", "return 2")
        changes = diff(pin(SOURCE), pin(changed))
        self.assertEqual([c.name for c in changes], ["Holder"])


class ModuleLevelOrderMatters(unittest.TestCase):
    def test_an_inserted_module_level_conditional_is_a_change(self):
        # Module scope is where import-time side effects live, so this is a
        # behavioural change even though every function is untouched.
        changed = SOURCE.replace(
            "THRESHOLD = 30", "import os\nif os.environ.get('X'):\n    pass\nTHRESHOLD = 30"
        )
        changes = diff(pin(SOURCE), pin(changed))
        self.assertIn(MODULE_LEVEL_CHANGED, kinds(changes))

    def test_a_reordered_module_level_block_is_a_change(self):
        source = "A = 1\nif A:\n    pass\n"
        reordered = "if True:\n    pass\nA = 1\n"
        self.assertIn(MODULE_LEVEL_CHANGED, kinds(diff(pin(source), pin(reordered))))

    def test_an_added_module_level_name_is_reported(self):
        changed = SOURCE.replace("THRESHOLD = 30", "THRESHOLD = 30\nMARGIN = 5")
        changes = diff(pin(SOURCE), pin(changed))
        self.assertIn(KEYS_CHANGED, kinds(changes))
        self.assertIn("MARGIN", next(c.detail for c in changes if c.kind == KEYS_CHANGED))

    def test_an_annotated_module_level_name_is_captured(self):
        self.assertIn("LIMIT", pin("LIMIT: int = 5\n").module_keys)

    def test_changing_a_module_level_value_changes_the_module_digest(self):
        changed = SOURCE.replace("THRESHOLD = 30", "THRESHOLD = 90")
        self.assertIn(MODULE_LEVEL_CHANGED, kinds(diff(pin(SOURCE), pin(changed))))


class EmptyAndIdentical(unittest.TestCase):
    def test_an_identical_source_produces_no_changes(self):
        self.assertEqual(diff(pin(SOURCE), pin(SOURCE)), ())

    def test_an_empty_source_pins_cleanly(self):
        pinned = pin("")
        self.assertEqual(pinned.definitions, {})
        self.assertEqual(pinned.module_keys, ())

    def test_unparseable_source_raises(self):
        with self.assertRaises(SyntaxError):
            pin("def f(:\n")


class AssertUnchanged(unittest.TestCase):
    def test_raises_listing_the_changes(self):
        changed = SOURCE.replace("return value * 2", "return value * 3")
        with self.assertRaises(ValueError) as caught:
            assert_unchanged(pin(SOURCE), pin(changed))
        self.assertIn("compute", str(caught.exception))

    def test_an_unchanged_pin_does_not_raise(self):
        assert_unchanged(pin(SOURCE), pin(SOURCE))


if __name__ == "__main__":
    unittest.main()
