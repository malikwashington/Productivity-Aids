import contextlib
import io
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path

from devtools import check_map

TESTS = '''
import unittest


class Base(unittest.TestCase):
    def test_inherited(self):
        pass


class StoreTests(Base):
    def test_open(self):
        pass

    def test_twice(self):
        pass

    def test_twice(self):
        pass


class Shadowed(unittest.TestCase):
    def test_a(self):
        pass


class Shadowed(unittest.TestCase):
    def test_b(self):
        pass
'''


class CheckMapTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.write("tests/store/test_store.py", TESTS)
        self.write("tests/seams/a_b/test_front.py", TESTS)

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")
        return path

    def check(self, text, **options):
        path = self.write("tests/maps/map.md", text)
        problems, total = check_map.check_map(path, self.root, **options)
        return [p.message for p in problems], total

    def test_full_paths_aliases_and_bare_names_resolve(self):
        problems, total = self.check("""
            # Map

            - `S` = `tests/store/test_store.py`

            | Requirement | What is asserted | Tests |
            |---|---|---|
            | R1 | opens | tests/store/test_store.py::StoreTests::test_open |
            | R2 | inherited | `S::StoreTests::test_inherited`<br>`S::StoreTests::test_open` |
            | R3 | bare name | `test_front.py::StoreTests::test_open` |
            | R4 | not python | `tests/web/render.test.mjs::suite::case` |
            """)
        self.assertEqual((problems, total), ([], 4))

    def test_unresolved_citations_say_why(self):
        problems, _ = self.check("""
            | Requirement | What | Tests |
            |---|---|---|
            | R1 | a | tests/store/test_gone.py::StoreTests::test_open |
            | R2 | b | tests/store/test_store.py::NoSuchTests::test_open |
            | R3 | c | tests/store/test_store.py::StoreTests::test_renamed |
            """)
        self.assertEqual(problems, [
            "unresolved tests/store/test_gone.py::StoreTests::test_open: no file tests/store/test_gone.py",
            "unresolved tests/store/test_store.py::NoSuchTests::test_open: no class NoSuchTests in tests/store/test_store.py",
            "unresolved tests/store/test_store.py::StoreTests::test_renamed: no method test_renamed on StoreTests in tests/store/test_store.py",
        ])

    def test_a_bare_name_in_two_files_is_ambiguous_when_both_match(self):
        self.write("tests/other/test_front.py", TESTS)
        problems, _ = self.check("""
            | Seam | Front |
            |---|---|
            | a_b | `test_front.py::StoreTests::test_open` |
            """)
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith("unresolved test_front.py::StoreTests::test_open: ambiguous"), problems)

    def test_duplicates(self):
        problems, _ = self.check("""
            | Requirement | What | Tests |
            |---|---|---|
            | R1 | a | `tests/store/test_store.py::StoreTests::test_twice` |
            | R1 | b | `tests/store/test_store.py::Shadowed::test_b`<br>`tests/store/test_store.py::Shadowed::test_b` |
            """)
        self.assertEqual(problems, [
            "tests/store/test_store.py::StoreTests::test_twice: StoreTests.test_twice is defined 2 times; only the last one runs",
            "tests/store/test_store.py::Shadowed::test_b: class Shadowed is defined 2 times in tests/store/test_store.py; only the last one runs",
            "duplicate test tests/store/test_store.py::Shadowed::test_b in one row",
        ])

    def test_a_method_only_on_a_shadowed_class_is_unresolved(self):
        problems, _ = self.check("""
            | Requirement | What | Tests |
            |---|---|---|
            | R1 | a | `tests/store/test_store.py::Shadowed::test_a` |
            """)
        self.assertTrue(problems[0].startswith("unresolved"), problems)

    def test_repeated_requirement_ids_only_with_the_option(self):
        text = """
            | End | What | Tests |
            |---|---|---|
            | Front | a | tests/store/test_store.py::StoreTests::test_open |
            | Front | b | tests/store/test_store.py::StoreTests::test_inherited |
            """
        self.assertEqual(self.check(text)[0], [])
        self.assertEqual(self.check(text, unique_requirements=True)[0],
                         ["duplicate requirement 'Front' (first at line 4)"])

    def test_a_map_with_no_citation_is_a_problem(self):
        problems, total = self.check("# Map\n\nNothing here.\n")
        self.assertEqual(total, 0)
        self.assertEqual(len(problems), 1)

    def test_cli_exit_codes_and_line_numbers(self):
        good = self.write("tests/maps/good.md", "| R | T |\n|---|---|\n| R1 | tests/store/test_store.py::StoreTests::test_open |\n")
        bad = self.write("tests/maps/bad.md", "| R | T |\n|---|---|\n| R1 | tests/store/test_store.py::StoreTests::test_nope |\n")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(check_map.main([str(good), "--root", str(self.root)]), 0)
            self.assertEqual(check_map.main([str(good), str(bad), "--root", str(self.root)]), 1)
            self.assertEqual(check_map.main([str(self.root / "missing.md"), "--root", str(self.root)]), 1)
        self.assertIn(f"{bad}:3: unresolved", out.getvalue())

    def test_the_template_parses_with_its_example_rows(self):
        template = Path(check_map.__file__).parent / "templates" / "test-map.md"
        legend, rows = check_map.parse_map(template.read_text(encoding="utf-8"))
        self.assertEqual(sorted(legend), ["S", "X"])
        self.assertEqual([r.requirement for r in rows][:3], ["ST1 `open_store`".strip("` "), "ST2 refusal codes", "ST3 seam"])
        self.assertEqual(sum(len(r.refs) for r in rows), 4)


if __name__ == "__main__":
    unittest.main()
