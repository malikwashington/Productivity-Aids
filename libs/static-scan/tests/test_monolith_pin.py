import ast
import unittest

import _libpath  # noqa: F401
from static_scan import monolith_pin
from ground_rules.errors import InputError
from static_scan.monolith_pin import (
    ADDED,
    Changed,
    CHANGED,
    DROPPED_FIELDS,
    FIELDS,
    KEYS_CHANGED,
    NORMALISER,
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
        with self.assertRaises(InputError):
            pin("def f(:\n")


class AssertUnchanged(unittest.TestCase):
    def test_raises_listing_the_changes(self):
        changed = SOURCE.replace("return value * 2", "return value * 3")
        with self.assertRaises(Changed) as caught:
            assert_unchanged(pin(SOURCE), pin(changed))
        self.assertIn("compute", str(caught.exception))

    def test_an_unchanged_pin_does_not_raise(self):
        assert_unchanged(pin(SOURCE), pin(SOURCE))


GOLDEN_SOURCE = (
    '"""Doc."""\n'
    "A, B = 1, 2\n"
    "C += 1.0\n"
    "def f(x, *, y=None):\n"
    '    """Doc."""\n'
    "    return [i for i in range(x) if i % 2] or y\n"
    "class K(Base, metaclass=M):\n"
    "    z: int = 3\n"
    "    async def g(self):\n"
    "        await self.h(b'\\xff', 'caf\\xe9', 1j, ..., f'{self!r:>4}')\n"
)


class TheDigestDoesNotDependOnTheInterpreter(unittest.TestCase):
    """b2 D12: ast.dump changes when a node gains a field, and every old digest went with it."""

    def test_b2_D12_the_pin_records_its_normaliser_and_a_mismatch_cannot_be_diffed(self):
        a = pin(SOURCE)
        self.assertEqual(a.normaliser, NORMALISER)
        with self.assertRaises(InputError):
            diff(a, a._replace(normaliser="ast-dump"))

    def test_b2_D12_the_whole_pin_has_a_digest_that_is_stable_for_the_same_source(self):
        self.assertEqual(pin(SOURCE).digest, pin(SOURCE).digest)
        self.assertNotEqual(pin(SOURCE).digest, pin(SOURCE.replace("* 2", "* 3")).digest)

    def test_b2_D12_fields_an_older_interpreter_lacks_are_dropped_when_empty(self):
        # A 3.9 tree has no type_params and no type_comment; a 3.12+ tree has them, empty. Same digest.
        tree = ast.parse("def f(x):\n    return x\n")
        node = tree.body[0]
        plain = pin("def f(x):\n    return x\n").definitions["f"]
        for field in ("type_params", "type_comment"):
            if hasattr(node, field):
                delattr(node, field)
        self.assertEqual(monolith_pin._digest(node), plain)
        node.type_params = []
        node.type_comment = None
        self.assertEqual(monolith_pin._digest(node), plain)

    def test_b2_D12_a_non_empty_type_comment_or_ctx_does_not_matter_but_a_real_field_does(self):
        a = pin("x = 1\n").module_level_digest
        self.assertNotEqual(a, pin("x = 2\n").module_level_digest)
        self.assertNotEqual(a, pin("x = 1.0\n").module_level_digest)
        self.assertNotEqual(a, pin("x = True\n").module_level_digest)
        self.assertNotEqual(pin("x = '1'\n").module_level_digest, pin("x = 1\n").module_level_digest)
        self.assertNotEqual(pin("x = b'1'\n").module_level_digest, pin("x = '1'\n").module_level_digest)

    def test_b2_D12_a_lone_surrogate_in_a_string_digests(self):
        self.assertNotEqual(pin("x = '\\ud800'\n").module_level_digest, pin("x = '\\ud801'\n").module_level_digest)

    def test_b2_D12_every_node_this_interpreter_can_produce_is_in_the_allowlist(self):
        concrete = {name for name, cls in vars(ast).items()
                    if isinstance(cls, type) and issubclass(cls, ast.AST) and not name.startswith("_")
                    and getattr(cls, "_fields", None) is not None and name not in LEGACY_OR_ABSTRACT}
        missing = sorted(name for name in concrete if name not in FIELDS)
        self.assertEqual(missing, [])
        for name in concrete:
            fields = set(getattr(ast, name)._fields)
            self.assertEqual(sorted(fields - set(FIELDS[name]) - DROPPED_FIELDS), [], name)

    def test_b2_D12_a_node_outside_the_allowlist_is_refused_not_guessed(self):
        class Strange(ast.AST):
            _fields = ("x",)

        with self.assertRaises(InputError):
            monolith_pin._digest(Strange(x=1))

    def test_b2_D12_a_whole_module_pins_to_the_committed_literal(self):
        self.assertEqual(pin(GOLDEN_SOURCE).digest, GOLDEN_PIN)


LEGACY_OR_ABSTRACT = {"AST", "mod", "stmt", "expr", "expr_context", "boolop", "operator", "unaryop", "cmpop",
                      "excepthandler", "pattern", "type_ignore", "slice", "Suite", "AugLoad", "AugStore",
                      "Param", "Index", "ExtSlice", "Num", "Str", "Bytes", "NameConstant", "Ellipsis",
                      "Interactive", "Expression", "FunctionType", "TypeIgnore", "type_param", "Load",
                      "Store", "Del"}
GOLDEN_PIN = "sha256:4a8defb3267613461e7b3cbdf75147612b3d096cd77ab059583a16bd0dae02ed"


class DuplicateDefinitionsAreKept(unittest.TestCase):
    def test_b2_D12_a_name_defined_twice_is_pinned_twice(self):
        pinned = pin("def f():\n    return 1\n\ndef f():\n    return 2\n")
        self.assertEqual(sorted(pinned.definitions), ["f", "f#2"])
        self.assertNotEqual(pinned.definitions["f"], pinned.definitions["f#2"])

    def test_b2_D12_a_later_redefinition_is_a_change_not_a_silent_win(self):
        before = pin("def f():\n    return 1\n")
        after = pin("def f():\n    return 1\n\ndef f():\n    return 2\n")
        self.assertEqual([(c.kind, c.name) for c in diff(before, after)], [(ADDED, "f#2")])

    def test_b2_D12_the_first_of_two_definitions_changing_is_seen(self):
        before = pin("def f():\n    return 1\n\ndef f():\n    return 2\n")
        after = pin("def f():\n    return 9\n\ndef f():\n    return 2\n")
        self.assertEqual([(c.kind, c.name) for c in diff(before, after)], [(CHANGED, "f")])

    def test_b2_D12_three_definitions_are_numbered_in_order(self):
        source = "".join("def f():\n    return %d\n" % i for i in range(3))
        self.assertEqual(sorted(pin(source).definitions), ["f", "f#2", "f#3"])

    def test_b2_D12_classes_and_async_functions_share_the_numbering(self):
        self.assertEqual(sorted(pin("def f():\n    pass\nclass f:\n    pass\nasync def f():\n    pass\n").definitions),
                         ["f", "f#2", "f#3"])


class ModuleKeys(unittest.TestCase):
    def test_b2_D12_tuple_targets_are_module_keys(self):
        self.assertEqual(pin("a, (b, [c, *d]) = 1, (2, [3, 4])\n").module_keys, ("a", "b", "c", "d"))

    def test_b2_D12_an_augmented_assignment_is_a_module_key(self):
        self.assertEqual(pin("x = 1\nx += 1\ny: int = 2\nz -= 1\n").module_keys, ("x", "y", "z"))

    def test_b2_D12_an_attribute_or_subscript_target_is_not_a_key(self):
        self.assertEqual(pin("a.b = 1\nc[0] = 2\n").module_keys, ())

    def test_b2_D12_a_changed_augmented_assignment_is_seen(self):
        self.assertEqual(kinds(diff(pin("x = 1\nx += 1\n"), pin("x = 1\nx += 2\n"))), [MODULE_LEVEL_CHANGED])
        self.assertEqual(kinds(diff(pin("x = 1\n"), pin("x = 1\ny, z = 2, 3\n"))), [MODULE_LEVEL_CHANGED, KEYS_CHANGED])


class NothingPinnedIsNotUnchanged(unittest.TestCase):
    def test_two_empty_pins_are_not_comparable(self):
        with self.assertRaises(InputError):
            diff(pin(""), pin('"""Only a docstring."""\n'))

    def test_an_emptied_file_is_a_change_not_an_error(self):
        self.assertEqual(kinds(diff(pin(SOURCE), pin(""))), [REMOVED, REMOVED, MODULE_LEVEL_CHANGED, KEYS_CHANGED])

    def test_a_pin_that_is_not_a_pin_is_refused(self):
        with self.assertRaises(InputError):
            diff(pin(SOURCE), {"definitions": {}})

    def test_source_that_is_not_text_is_refused(self):
        for bad in (None, b"x = 1", ["x = 1"]):
            with self.subTest(source=bad):
                with self.assertRaises(InputError):
                    pin(bad)

    def test_an_unparseable_source_names_the_file(self):
        with self.assertRaises(InputError) as caught:
            pin("def (:\n", filename="big.py")
        self.assertIn("big.py", str(caught.exception))

    def test_a_deeply_nested_source_is_input_error_not_a_crash(self):
        with self.assertRaises(InputError):
            pin("x = " + "[" * 2000 + "]" * 2000 + "\n")


if __name__ == "__main__":
    unittest.main()
