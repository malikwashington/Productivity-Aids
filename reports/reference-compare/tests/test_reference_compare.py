"""reference_compare: carried-over tags, label checks, exit codes and number normalisation."""
from __future__ import annotations

import csv
import importlib.util
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import reference_compare as rc  # noqa: E402

HAVE_OPENPYXL = importlib.util.find_spec("openpyxl") is not None


def write_csv(path: Path, rows: list[list]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(rows)
    return path


def read_diffs(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def tag_all(path: Path, label: str, note: str = "checked") -> None:
    rows = read_diffs(path)
    for r in rows:
        r["classification"], r["note"] = label, note
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rc.FIELDS)
        w.writeheader()
        w.writerows(rows)


LEGACY_FIELDS = ["kind", "key", "column", "actual", "reference", "classification", "note"]


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.out = self.dir / "diffs.csv"

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *args: str) -> tuple[int, str]:
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = rc.main([*args, "--out", str(self.out)])
        return code, err.getvalue()

    def files(self, actual: list[list], reference: list[list]) -> tuple[str, str]:
        return (str(write_csv(self.dir / "actual.csv", actual)),
                str(write_csv(self.dir / "reference.csv", reference)))


class CarryOverTest(Case):
    def test_tag_carries_over_while_values_are_unchanged(self):
        act, ref = self.files([["id", "amt"], ["1", "10"]], [["id", "amt"], ["1", "12"]])
        self.assertEqual(self.run_main("--actual", act, "--reference", ref, "--keys", "id")[0], 1)
        tag_all(self.out, "data")
        code, _ = self.run_main("--actual", act, "--reference", ref, "--keys", "id", "--classified", str(self.out))
        self.assertEqual(code, 0)
        self.assertEqual({r["classification"] for r in read_diffs(self.out)}, {"data"})

    def test_tag_is_dropped_when_a_value_changes(self):
        act, ref = self.files([["id", "amt"], ["1", "10"]], [["id", "amt"], ["1", "12"]])
        self.run_main("--actual", act, "--reference", ref, "--keys", "id")
        tag_all(self.out, "data")
        act, ref = self.files([["id", "amt"], ["1", "999"]], [["id", "amt"], ["1", "12"]])
        code, err = self.run_main("--actual", act, "--reference", ref, "--keys", "id", "--classified", str(self.out))
        self.assertEqual(code, 1)
        self.assertEqual({r["classification"] for r in read_diffs(self.out)}, {""})
        self.assertIn("not carried over", err)

    def test_row_count_tag_does_not_approve_a_different_count(self):
        act, ref = self.files([["id"], ["1"], ["2"]], [["id"], ["1"]])
        self.run_main("--actual", act, "--reference", ref)
        tag_all(self.out, "timing")
        act, _ = self.files([["id"], ["1"], ["2"], ["3"], ["4"]], [["id"], ["1"]])
        code, _ = self.run_main("--actual", act, "--reference", ref, "--classified", str(self.out))
        self.assertEqual(code, 1)
        counts = [r for r in read_diffs(self.out) if r["kind"] == "row_count"]
        self.assertEqual(counts[0]["classification"], "")


class LabelTest(Case):
    def test_unknown_label_is_refused_and_the_file_is_left_alone(self):
        act, ref = self.files([["id", "amt"], ["1", "10"]], [["id", "amt"], ["1", "12"]])
        self.run_main("--actual", act, "--reference", ref, "--keys", "id")
        tag_all(self.out, "timming", "my note")
        before = self.out.read_bytes()
        code, err = self.run_main("--actual", act, "--reference", ref, "--keys", "id", "--classified", str(self.out))
        self.assertEqual(code, 2)
        self.assertIn("timming", err)
        self.assertEqual(self.out.read_bytes(), before)

    def test_label_case_and_spaces_are_ignored(self):
        act, ref = self.files([["id", "amt"], ["1", "10"]], [["id", "amt"], ["1", "12"]])
        self.run_main("--actual", act, "--reference", ref, "--keys", "id")
        tag_all(self.out, " Timing ")
        code, _ = self.run_main("--actual", act, "--reference", ref, "--keys", "id", "--classified", str(self.out))
        self.assertEqual(code, 0)
        self.assertEqual({r["classification"] for r in read_diffs(self.out)}, {"timing"})


class InputErrorTest(Case):
    def test_missing_file_exits_2(self):
        _, ref = self.files([["id"]], [["id"], ["1"]])
        code, err = self.run_main("--actual", str(self.dir / "nope.csv"), "--reference", ref)
        self.assertEqual(code, 2)
        self.assertIn("not found", err)

    def test_empty_file_exits_2(self):
        (self.dir / "empty.csv").write_text("", encoding="utf-8")
        _, ref = self.files([["id"]], [["id"], ["1"]])
        code, err = self.run_main("--actual", str(self.dir / "empty.csv"), "--reference", ref)
        self.assertEqual(code, 2)
        self.assertIn("empty", err)

    def test_missing_classified_file_exits_2(self):
        act, ref = self.files([["id"], ["1"]], [["id"], ["2"]])
        code, _ = self.run_main("--actual", act, "--reference", ref, "--classified", str(self.dir / "nope.csv"))
        self.assertEqual(code, 2)

    @unittest.skipUnless(HAVE_OPENPYXL, "needs openpyxl")
    def test_unknown_sheet_exits_2(self):
        import openpyxl
        wb = openpyxl.Workbook()
        wb.active.title = "Data"
        wb.active.append(["id"])
        wb.active.append([1])
        wb.save(self.dir / "ref.xlsx")
        act, _ = self.files([["id"], ["1"]], [["id"]])
        code, err = self.run_main("--actual", act, "--reference", str(self.dir / "ref.xlsx"),
                                  "--reference-sheet", "Dta")
        self.assertEqual(code, 2)
        self.assertIn("Data", err)


class NormaliseTest(unittest.TestCase):
    def test_leading_zero_is_kept(self):
        self.assertNotEqual(rc.norm("007"), rc.norm("7"))
        self.assertIsNone(rc.as_num(rc.norm("007")))

    def test_comma_decimal_is_not_a_thousands_separator(self):
        self.assertNotEqual(rc.norm("1,5"), rc.norm("15"))

    def test_thousands_separator_and_plain_numbers_still_match(self):
        self.assertEqual(rc.norm("1,234.50"), rc.norm("1234.5"))
        self.assertEqual(rc.norm("0.50"), "0.5")
        self.assertEqual(rc.norm("0"), "0")
        self.assertEqual(rc.norm("-0.25"), "-0.25")


class LeadingZeroKeyTest(Case):
    def test_lost_leading_zero_is_reported(self):
        act, ref = self.files([["id", "code"], ["1", "7"]], [["id", "code"], ["1", "007"]])
        code, _ = self.run_main("--actual", act, "--reference", ref, "--keys", "id")
        self.assertEqual(code, 1)
        self.assertEqual([r["kind"] for r in read_diffs(self.out)], ["value"])


class MaxDiffsVerdictTest(Case):
    """--max-diffs limits what is written, never the verdict."""

    def setUp(self):
        super().setUp()
        self.act, self.ref = self.files([["id", "name"], ["1", "Alpha"], ["2", "Beta"]],
                                        [["id", "name"], ["1", "Gamma"], ["2", "Delta"]])

    def classified(self, *ids_and_refs: tuple[str, str, str]) -> str:
        rows = [{"kind": "value", "key": k, "column": "name", "actual": a, "reference": r,
                 "classification": "timing", "note": "checked"} for k, a, r in ids_and_refs]
        path = self.dir / "classified.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rc.FIELDS)
            w.writeheader()
            w.writerows(rows)
        return str(path)

    def run_full(self, *extra: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rc.main(["--actual", self.act, "--reference", self.ref, "--keys", "id",
                            "--out", str(self.out), *extra])
        return code, out.getvalue(), err.getvalue()

    def test_limit_does_not_change_verdict(self):
        classified = self.classified(("1", "Alpha", "Gamma"))
        for limit in ("1", "2", "100000"):
            with self.subTest(limit=limit):
                code, out, _ = self.run_full("--max-diffs", limit, "--classified", classified)
                self.assertEqual(code, 1)
                self.assertIn("RESULT: 1 unclassified differences", out)

    def test_zero_limit_keeps_verdict(self):
        code, out, _ = self.run_full("--max-diffs", "0")
        self.assertEqual(code, 1)
        self.assertEqual([r for r in read_diffs(self.out) if r["kind"] == "value"], [])
        self.assertNotIn("RESULT: match", out)

    def test_all_classified_beyond_limit_passes(self):
        classified = self.classified(("1", "Alpha", "Gamma"), ("2", "Beta", "Delta"))
        code, _, err = self.run_full("--max-diffs", "1", "--classified", classified)
        self.assertEqual(code, 0)
        self.assertIn("wrote the first 1 (--max-diffs); the verdict counts all 2", err)
        self.assertNotIn("not carried over", err)


class CompositeKeyTest(Case):
    def test_separator_inside_a_key_part_cannot_share_a_tag(self):
        text = [["dept", "sku", "name"], ["a", "b|c", "Alpha"], ["a|b", "c", "Alpha"]]
        act, _ = self.files(text, text)
        ref = str(write_csv(self.dir / "reference.csv", [text[0]] + [r[:2] + ["Gamma"] for r in text[1:]]))
        args = ("--actual", act, "--reference", ref, "--keys", "dept,sku", "--max-diffs", "1")
        self.assertEqual(self.run_main(*args)[0], 1)
        self.assertEqual(len(read_diffs(self.out)), 1)
        tag_all(self.out, "timing")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rc.main([*args, "--out", str(self.out), "--classified", str(self.out)])
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 1 unclassified differences", out.getvalue())

    def test_classified_file_with_plain_keys_still_carries_over(self):
        act, ref = self.files([["id", "name"], ["1", "Alpha"]], [["id", "name"], ["1", "Gamma"]])
        old = self.dir / "old.csv"
        write_csv(old, [LEGACY_FIELDS, ["value", "1", "name", "Alpha", "Gamma", "data", "checked"]])
        code, _ = self.run_main("--actual", act, "--reference", ref, "--keys", "id", "--classified", str(old))
        self.assertEqual(code, 0)


class RepeatedIdentityInTheClassifiedFile(Case):
    """An earlier file that holds one difference identity in more than one row (as from concatenating two
    diffs files): once tagged and once untagged, or tagged differently."""

    CASES = {"tagged and untagged": ("timing", ""), "untagged and tagged": ("", "timing")}

    def classified(self, first: str, second: str) -> str:
        rows = [{"kind": "value", "key": "1", "column": "name", "actual": "Alpha", "reference": "Gamma",
                 "key_format": rc.KEY_FORMAT, "classification": c, "note": "checked" if c else ""}
                for c in (first, second)]
        path = self.dir / "classified.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rc.FIELDS)
            w.writeheader()
            w.writerows(rows)
        return str(path)

    def run_with(self, classified: str) -> tuple[int, str]:
        act, ref = self.files([["id", "name"], ["1", "Alpha"]], [["id", "name"], ["1", "Gamma"]])
        return self.run_main("--actual", act, "--reference", ref, "--keys", "id", "--classified", classified)

    def test_a_tagged_row_beside_an_untagged_one_carries_its_tag(self):
        """Regression (audit d844713 row 6, fix round 1): one current difference, held in the earlier file once
        tagged and once untagged (as in an appended ledger). 15a6e0f carried the tag and exited 0; it does again.
        A tag is refused only when more current differences share the identity than the file has tagged rows."""
        for label, (first, second) in self.CASES.items():
            with self.subTest(case=label):
                code, _ = self.run_with(self.classified(first, second))
                self.assertEqual(code, 0)
                self.assertEqual([r["classification"] for r in read_diffs(self.out)], ["timing"])

    def test_rows_tagged_differently_carry_the_last_tag(self):
        """Regression (audit d844713, inventory row 6): every earlier row of the identity is classified, only
        differently. 15a6e0f carried the last row's tag and exited 0; it does again."""
        code, _ = self.run_with(self.classified("timing", "data"))
        self.assertEqual(code, 0)
        rows = read_diffs(self.out)
        self.assertEqual([r["classification"] for r in rows], ["data"])


class KeyFormatTest(Case):
    def run_out(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rc.main([*args, "--out", str(self.out)])
        return code, out.getvalue(), err.getvalue()

    def legacy(self, *rows):
        path = self.dir / "legacy.csv"
        write_csv(path, [LEGACY_FIELDS, *rows])
        return str(path)

    def test_format_2_round_trip_with_pipe_and_backslash(self):
        act, ref = self.files([["id", "name"], ["a|b\\c", "x"], ["d\\", "y"]], [["id", "name"], ["a|b\\c", "z"], ["d\\", "w"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id")
        self.assertEqual(self.run_out(*args)[0], 1)
        rows = read_diffs(self.out)
        self.assertEqual({r["key_format"] for r in rows}, {"2"})
        tag_all(self.out, "data")
        code, out, _ = self.run_out(*args, "--classified", str(self.out))
        self.assertEqual(code, 0)
        self.assertIn("all differences classified", out)

    def test_legacy_tag_for_a_literal_escaped_looking_key_does_not_approve_another_key(self):
        act, ref = self.files([["id", "name"], ["A|B", "Alpha"]], [["id", "name"], ["A|B", "Gamma"]])
        old = self.legacy(["value", "A\\|B", "name", "Alpha", "Gamma", "timing", "checked"])
        code, out, _ = self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--classified", old)
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 1 unclassified differences", out)

    def test_legacy_tag_shared_by_two_differences_is_not_carried_over(self):
        text = [["dept", "sku", "name"], ["a", "b|c", "Alpha"], ["a|b", "c", "Alpha"]]
        act, _ = self.files(text, text)
        ref = str(write_csv(self.dir / "reference.csv", [text[0]] + [r[:2] + ["Gamma"] for r in text[1:]]))
        old = self.legacy(["value", "a|b|c", "name", "Alpha", "Gamma", "timing", "checked"])
        code, out, err = self.run_out("--actual", act, "--reference", ref, "--keys", "dept,sku", "--classified", old)
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 2 unclassified differences", out)
        self.assertIn("not carried over", err)

    def test_escaping_does_not_push_a_row_past_the_cut(self):
        prefix = "|" + "x" * 498
        act = str(write_csv(self.dir / "a.csv", [["name"], [prefix + "A"], [prefix + "B"]]))
        ref = str(write_csv(self.dir / "r.csv", [["name"]]))
        args = ("--actual", act, "--reference", ref, "--max-diffs", "0")
        self.assertEqual(self.run_out(*args)[0], 1)
        rows = [r for r in read_diffs(self.out) if r["kind"] == "row_only_in_actual"]
        self.assertEqual(len({r["key"] for r in rows}), 2)
        self.assertTrue(all(len(r["key"]) <= 500 + 80 for r in rows))
        tags = [r for r in read_diffs(self.out) if r["kind"] != "row_only_in_actual" or r["key"] == rows[0]["key"]]
        for r in tags:
            r["classification"], r["note"] = "timing", "checked"
        with self.out.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rc.FIELDS)
            w.writeheader()
            w.writerows(tags)
        code, out, _ = self.run_out(*args, "--classified", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 1 unclassified differences", out)

    def test_huge_key_is_written_whole_and_the_output_reads_back(self):
        """A keyed difference keeps its whole key, as at 15a6e0f (audit d844713 row 9); the file still reads back."""
        key = "|" * 65537
        act, ref = self.files([["id", "name"], [key, "Alpha"]], [["id", "name"], [key, "Gamma"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id")
        self.assertEqual(self.run_out(*args)[0], 1)
        self.assertEqual(read_diffs(self.out)[0]["key"], "\\|" * 65537)
        tag_all(self.out, "timing")
        self.assertEqual(self.run_out(*args, "--classified", str(self.out))[0], 0)

    def test_literal_key_equal_to_a_hashed_key_stays_distinct(self):
        """Whole-row keys (no --keys) are the ones shortened, so the collision is tried there."""
        long_key = "x" * 600
        shortened = rc.join_key([long_key], bounded=True)
        self.assertNotEqual(rc.join_key([shortened], bounded=True), shortened)
        act, ref = self.files([["name"], [long_key], [shortened]], [["name"]])
        args = ("--actual", act, "--reference", ref)
        self.assertEqual(self.run_out(*args)[0], 1)
        rows = [r for r in read_diffs(self.out) if r["kind"] == "row_only_in_actual"]
        self.assertEqual(len({r["key"] for r in rows}), 2)
        keep = [r for r in read_diffs(self.out) if r["kind"] == "row_count" or r["key"] == shortened]
        for r in keep:
            r["classification"], r["note"] = "timing", "checked"
        with self.out.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rc.FIELDS)
            w.writeheader()
            w.writerows(keep)
        code, out, _ = self.run_out(*args, "--classified", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 1 unclassified differences", out)

    def test_cut_never_lands_inside_an_escape(self):
        a = rc.join_key(["|" * 300], bounded=True)
        b = rc.join_key(["|" * 299 + "\\" + "~sha256:" + "0" * 64], bounded=True)
        self.assertNotEqual(a, b)
        self.assertEqual(rc.join_key(["~" * 3]), "\\~\\~\\~")

    def test_long_keyed_value_is_written_whole(self):
        """Regression (audit d844713 row 9): 15a6e0f wrote a keyed difference's key whole however long; the
        branch shortened keys over 500 characters. Whole again, and an old file's tag on it still carries."""
        key = "k" * 600
        act, ref = self.files([["id", "name"], [key, "Alpha"]], [["id", "name"], [key, "Gamma"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id")
        self.assertEqual(self.run_out(*args)[0], 1)
        self.assertEqual(read_diffs(self.out)[0]["key"], key)
        old = self.legacy(["value", key, "name", "Alpha", "Gamma", "timing", "checked"])
        self.assertEqual(self.run_out(*args, "--classified", old)[0], 0)

    def test_tilde_key_round_trip(self):
        act, ref = self.files([["id", "name"], ["a~b", "x"]], [["id", "name"], ["a~b", "y"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id")
        self.assertEqual(self.run_out(*args)[0], 1)
        tag_all(self.out, "data")
        self.assertEqual(self.run_out(*args, "--classified", str(self.out))[0], 0)

    def test_module_imports_without_warnings(self):
        import subprocess
        r = subprocess.run([sys.executable, "-W", "error", "-B", "-c", "import reference_compare"],
                           cwd=str(Path(rc.__file__).parent), capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (0, ""))


class SharedIdentityTest(Case):
    """One classification approves one difference, never two (596144b F1)."""

    def test_an_identity_on_several_rows_takes_the_last_tag(self):
        """An earlier file whose rows share an identity gives it the last tagged row's classification; untagged
        rows give nothing (as at 15a6e0f; audit d844713 row 6). Both key formats."""
        cases = {("timing", "timing"): "timing", ("timing", "logic"): "logic", ("timing", ""): "timing",
                 ("", "data"): "data"}
        for fmt in ("2", ""):
            for labels, want in cases.items():
                with self.subTest(fmt=fmt, labels=labels):
                    path = self.dir / "earlier.csv"
                    with path.open("w", encoding="utf-8-sig", newline="") as fh:
                        w = csv.DictWriter(fh, fieldnames=rc.FIELDS)
                        w.writeheader()
                        for n, label in enumerate(labels):
                            w.writerow({"kind": "value", "key": "1", "column": "name", "actual": "A",
                                        "reference": "B", "classification": label, "note": f"n{n}",
                                        "key_format": fmt})
                    tags, legacy = rc.read_classified_split(path)
                    got = (tags if fmt else legacy).get(("value", "1", "name", "A", "B"))
                    self.assertEqual(got[0] if got else None, want)

    def run_out(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rc.main([*args, "--out", str(self.out)])
        return code, out.getvalue(), err.getvalue()

    def test_two_reference_columns_on_one_actual_column_are_two_differences(self):
        act, ref = self.files([["id", "name"], ["1", "Alpha"]], [["id", "name", "alias"], ["1", "Gamma", "Gamma"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id", "--map", "alias=name", "--max-diffs", "1")
        self.assertEqual(self.run_out(*args)[0], 1)
        self.assertEqual(len(read_diffs(self.out)), 1)
        tag_all(self.out, "timing")
        code, out, err = self.run_out(*args, "--classified", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 2 unclassified differences", out)
        self.assertIn("each matches more than one current difference", err)
        self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--map", "alias=name")
        self.assertEqual([r["column"] for r in read_diffs(self.out)], ["name", "name"])

    def test_repeated_reference_header_keeps_the_actual_column_name(self):
        """As at 15a6e0f (audit d844713 row 2): `column` is the actual column's name."""
        act, ref = self.files([["id", "name"], ["1", "Alpha"]], [["id", "name", "name"], ["1", "Gamma", "Gamma"]])
        self.run_out("--actual", act, "--reference", ref, "--keys", "id")
        self.assertEqual([r["column"] for r in read_diffs(self.out)], ["name", "name"])

    def test_a_mapped_difference_is_named_by_its_actual_column(self):
        """As at 15a6e0f (audit d844713 row 2): no generated label, so no label can equal a real column name."""
        act, ref = self.files([["id", "name", "name (reference alias)"], ["1", "Alpha", "Alpha"]],
                              [["id", "name", "alias", "name (reference alias)"], ["1", "Gamma", "Gamma", "Gamma"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id", "--map", "alias=name")
        self.assertEqual(self.run_out(*args)[0], 1)
        cols = sorted(r["column"] for r in read_diffs(self.out) if r["kind"] == "value")
        self.assertEqual(cols, ["name", "name", "name (reference alias)"])

    def test_a_tag_for_a_real_column_does_not_approve_the_mapped_difference_that_moved_in(self):
        """Regression (recheck F1, fail-open): "At 15a6e0f, a classification for the actual column `Status
        (reference CRM)` did not approve a difference in the actual column `Status`."
        """
        act, ref = self.files([["id", "Status", "Status (reference CRM)"], ["1", "Open", "Open"]],
                              [["id", "Status", "CRM", "Status (reference CRM)"], ["1", "Open", "Open", "Closed"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id", "--map", "CRM=Status")
        self.assertEqual(self.run_out(*args)[0], 1)
        tag_all(self.out, "timing")
        ref = str(write_csv(self.dir / "reference.csv", [["id", "Status", "CRM", "Status (reference CRM)"],
                                                         ["1", "Open", "Closed", "Open"]]))
        args = ("--actual", act, "--reference", ref, "--keys", "id", "--map", "CRM=Status")
        code, out, _ = self.run_out(*args, "--classified", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 1 unclassified differences", out)

    def test_legacy_tag_carries_to_the_one_mapped_difference(self):
        """Regression (recheck F2): "At 15a6e0f, an earlier classification for a mapped value difference carried
        over when the input files, mapping and values remained unchanged." Only alias differs, so the plain
        column name "name" in the old file names exactly one current difference."""
        act, ref = self.files([["id", "name"], ["1", "Alpha"]], [["id", "name", "alias"], ["1", "Alpha", "Gamma"]])
        old = str(write_csv(self.dir / "legacy.csv", [LEGACY_FIELDS, ["value", "1", "name", "Alpha", "Gamma", "timing", "checked"]]))
        code, _, _ = self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--map", "alias=name",
                                  "--classified", old)
        self.assertEqual(code, 0)

    def test_legacy_tag_is_not_carried_to_two_mapped_differences(self):
        """The base carried one old tag to both columns; that approved a difference nobody tagged, so it stays
        stopped when both name and alias differ."""
        act, ref = self.files([["id", "name"], ["1", "Alpha"]], [["id", "name", "alias"], ["1", "Gamma", "Gamma"]])
        old = str(write_csv(self.dir / "legacy.csv", [LEGACY_FIELDS, ["value", "1", "name", "Alpha", "Gamma", "timing", "checked"]]))
        code, _, _ = self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--map", "alias=name",
                                  "--classified", old)
        self.assertEqual(code, 1)

    def test_repeated_unmatched_headers_classified_alike_exit_0(self):
        """Regression (recheck F3): "At 15a6e0f, classifying both repeated column-only differences identically
        and feeding the resulting CSV back into the unchanged comparison produced exit 0."
        """
        act, ref = self.files([["id", "name"], ["1", "Alpha"]],
                              [["id", "name", "Note", "Note"], ["1", "Alpha", "customer", "internal"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id")
        self.assertEqual(self.run_out(*args)[0], 1)
        self.assertEqual(len(read_diffs(self.out)), 2)
        tag_all(self.out, "data")
        self.assertEqual(self.run_out(*args, "--classified", str(self.out))[0], 0)

    def test_repeated_unmatched_headers_with_one_tagged_stay_stopped(self):
        act, ref = self.files([["id", "name"], ["1", "Alpha"]],
                              [["id", "name", "Note", "Note"], ["1", "Alpha", "customer", "internal"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id")
        self.run_out(*args)
        rows = read_diffs(self.out)
        rows[0]["classification"] = "data"
        with self.out.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rc.FIELDS)
            w.writeheader()
            w.writerows(rows)
        self.assertEqual(self.run_out(*args, "--classified", str(self.out))[0], 1)

    def test_layout_keeps_the_seven_shared_columns_first(self):
        self.assertEqual(rc.FIELDS[:7], LEGACY_FIELDS)
        self.assertEqual(rc.FIELDS[7:], ["key_format"])


class BaseColumnNameTest(Case):
    """Audit d844713 row 2: value and column_sum differences are named by the actual column, as at 15a6e0f."""

    def run_out(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rc.main([*args, "--out", str(self.out)])
        return code, out.getvalue(), err.getvalue()

    def test_a_removed_columns_tag_does_not_approve_a_mapped_difference(self):
        """Regression (db1d321 F1, fail-open): "At 15a6e0f, a classification for the actual column `Status
        (reference CRM)` did not approve a difference in the actual column `Status` after the former column
        was removed." """
        act, ref = self.files([["id", "Status", "Status (reference CRM)"], ["1", "Open", "Open"]],
                              [["id", "Status", "CRM", "Status (reference CRM)"], ["1", "Open", "Open", "Closed"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id", "--map", "CRM=Status")
        self.assertEqual(self.run_out(*args)[0], 1)
        self.assertEqual([r["column"] for r in read_diffs(self.out)], ["Status (reference CRM)"])
        tag_all(self.out, "timing")
        act, ref = self.files([["id", "Status"], ["1", "Open"]], [["id", "Status", "CRM"], ["1", "Open", "Closed"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id", "--map", "CRM=Status")
        code, out, _ = self.run_out(*args, "--classified", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 1 unclassified differences", out)

    def test_legacy_tag_under_a_blank_header_carries_over(self):
        """Regression (db1d321 F3): "At 15a6e0f, an existing classification for the sole differing value under
        an unnamed actual column carried over when the input files remained unchanged." """
        act, ref = self.files([["id", ""], ["1", "Open"]], [["id", "", ""], ["1", "Open", "Closed"]])
        old = str(write_csv(self.dir / "legacy.csv",
                            [LEGACY_FIELDS, ["value", "1", "", "Open", "Closed", "timing", "checked"]]))
        code, out, _ = self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--classified", old)
        self.assertEqual(code, 0)
        self.assertIn("all differences classified", out)


class BlankKeyTest(Case):
    """Audit d844713 row 3: an empty key value is written as an empty field, as at 15a6e0f."""

    def test_blank_key_tag_appended_to_a_seven_column_ledger_does_not_approve_the_tilde_key(self):
        """Regression (db1d321 F2, fail-open): "At 15a6e0f, appending a classified difference for a blank key to
        an existing seven-column diffs ledger did not approve a difference for the literal key `~`." """
        act, ref = self.files([["path", "owner"], ["", "root"], ["~", "root"]],
                              [["path", "owner"], ["", "deploy"], ["~", "root"]])
        args = ("--actual", act, "--reference", ref, "--keys", "path")
        self.assertEqual(self.run_main(*args)[0], 1)
        with self.out.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[1][1], "")
        rows[1][5] = "timing"
        ledger = write_csv(self.dir / "ledger.csv", [LEGACY_FIELDS, rows[1]])
        ref = str(write_csv(self.dir / "reference.csv", [["path", "owner"], ["", "root"], ["~", "deploy"]]))
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = rc.main(["--actual", act, "--reference", ref, "--keys", "path", "--out", str(self.out),
                            "--classified", str(ledger)])
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 1 unclassified differences", out.getvalue())


class CoverageTest(Case):
    """Gaps found while verifying the --max-diffs and key-format work, each pinned or marked open."""

    def run_out(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rc.main([*args, "--out", str(self.out)])
        return code, out.getvalue(), err.getvalue()

    def two_value_diffs(self):
        return self.files([["id", "name"], ["1", "Alpha"], ["2", "Beta"]],
                          [["id", "name"], ["1", "Gamma"], ["2", "Delta"]])

    def test_cut_drops_a_lone_backslash_at_the_boundary(self):
        """The 400th character is the backslash of an escape: the head keeps 399 characters, so the marker
        never reads as an escaped tilde."""
        key = rc.join_key(["x" * 399 + "|" + "y" * 200], bounded=True)
        self.assertTrue(key.startswith("x" * 399 + "~sha256:"), key[:420])
        self.assertNotEqual(key, rc.join_key(["x" * 399 + "|" + "z" * 200], bounded=True))

    def test_hashed_key_shape(self):
        """Pins the ruling: a key over 500 characters is its first 400 plus "~sha256:" and the full key's sha256."""
        import hashlib
        full = "x" * 501
        self.assertEqual(rc.join_key([full], bounded=True),
                         "x" * 400 + "~sha256:" + hashlib.sha256(full.encode()).hexdigest())
        self.assertEqual(rc.join_key(["x" * 500], bounded=True), "x" * 500)
        self.assertEqual(rc.join_key([full]), full)   # unbounded by default, as keys were written at 15a6e0f

    def test_null_empty_and_tilde_parts_stay_distinct(self):
        """A None part (recon's NULL) is a bare "~"; a literal "~" is escaped; an empty part is an empty field.
        reference-compare writes an empty key value as an empty field, as at 15a6e0f (audit d844713 row 3)."""
        self.assertEqual([rc.join_key([None]), rc.join_key([""]), rc.join_key(["~"])], ["~", "", "\\~"])
        act, ref = self.files([["id", "name"], ["", "A"], ["~", "A"]], [["id", "name"], ["", "B"], ["~", "B"]])
        self.assertEqual(self.run_out("--actual", act, "--reference", ref, "--keys", "id")[0], 1)
        self.assertEqual(sorted(r["key"] for r in read_diffs(self.out)), ["", "\\~"])

    def test_unknown_key_format_is_read_as_written(self):
        """Regression (audit d844713 row 4): 15a6e0f ignored a key_format column and matched the row on its
        identity (exit 0); the branch refused an unknown value with exit 2. The row is matched as written again."""
        act, ref = self.files([["id", "name"], ["1", "Alpha"]], [["id", "name"], ["1", "Gamma"]])
        c = self.dir / "c.csv"
        write_csv(c, [rc.FIELDS, ["value", "1", "name", "Alpha", "Gamma", "timing", "", "3"]])
        code, _, err = self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--classified", str(c))
        self.assertEqual((code, err), (0, ""))

    def test_legacy_backslash_and_empty_key_parts_still_carry_over(self):
        """Pins the ruling: an old reference-compare file is matched on the plain "|" join, so keys with a
        backslash or an empty part keep their tags (round 1 had dropped backslash keys)."""
        act, ref = self.files([["a", "b", "name"], ["d\\", "", "Alpha"]], [["a", "b", "name"], ["d\\", "", "Gamma"]])
        old = self.dir / "old.csv"
        write_csv(old, [LEGACY_FIELDS, ["value", "d\\|", "name", "Alpha", "Gamma", "data", "checked"]])
        code, _, err = self.run_out("--actual", act, "--reference", ref, "--keys", "a,b", "--classified", str(old))
        self.assertEqual((code, err), (0, ""))

    @unittest.expectedFailure
    def test_seven_column_ledger_row_made_from_a_new_file_does_not_approve_another_key(self):
        """Third pass at a01e308, Task 2 F1, REGRESSION against 15a6e0f. Wanted: a difference row copied from a
        new diffs file into a seven-column ledger (key_format dropped) approves only the key it was made for,
        so "red|blue" fixed and "red\\|blue" now differing exits 1. Now: the row's escaped key "red\\|blue" is read as
        the old plain-join key of the literal id, the other rule is approved, and the run exits 0."""
        act, ref = self.files([["id", "state"], ["red|blue", "on"], ["red\\|blue", "on"]],
                              [["id", "state"], ["red|blue", "off"], ["red\\|blue", "on"]])
        args = ("--actual", act, "--reference", ref, "--keys", "id")
        self.assertEqual(self.run_out(*args)[0], 1)
        row = next(iter(read_diffs(self.out)))
        ledger = self.dir / "ledger.csv"
        write_csv(ledger, [LEGACY_FIELDS, [row[f] for f in LEGACY_FIELDS[:5]] + ["timing", "checked"]])
        ref2 = write_csv(self.dir / "reference.csv", [["id", "state"], ["red|blue", "on"], ["red\\|blue", "off"]])
        code, out, _ = self.run_out("--actual", act, "--reference", str(ref2), "--keys", "id",
                                    "--classified", str(ledger))
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 1 unclassified differences", out)

    @unittest.expectedFailure
    def test_key_format_1_row_is_matched_on_the_plain_join_not_the_escaped_key(self):
        """Third pass at a01e308, Task 2 F2, REGRESSION against 15a6e0f. Wanted: a ledger row marked
        key_format 1 for the key "red\\|blue" does not approve the difference of the id "red|blue", so the run
        exits 1. Now: the row is read as the escaped form of "red|blue", the difference is carried as classified
        and the run exits 0."""
        act, ref = self.files([["id", "state"], ["red|blue", "on"], ["red\\|blue", "on"]],
                              [["id", "state"], ["red|blue", "off"], ["red\\|blue", "on"]])
        c = self.dir / "c.csv"
        write_csv(c, [rc.FIELDS, ["value", "red\\|blue", "state", "on", "off", "timing", "checked", "1"]])
        code, out, _ = self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--classified", str(c))
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 1 unclassified differences", out)

    @unittest.expectedFailure
    def test_mixed_version_rows_for_repeated_columns_are_both_carried(self):
        """Third pass at a01e308, Task 2 F3, REGRESSION against 15a6e0f. Wanted: a reference repeating the
        column "name" gives two identical differences; an earlier file that tags that identity twice, once
        without key_format and once with key_format 2, carries both tags and exits 0. Now: the two rows are
        counted under different formats, both are dropped as ambiguous or gone, and the run exits 1."""
        act, ref = self.files([["id", "name"], ["1", "Alpha"]],
                              [["id", "name", "name"], ["1", "Gamma", "Gamma"]])
        c = self.dir / "c.csv"
        c.write_text("kind,key,column,actual,reference,classification,note,key_format\r\n"
                     "value,1,name,Alpha,Gamma,timing,checked,\r\n"
                     "value,1,name,Alpha,Gamma,timing,checked,2\r\n", encoding="utf-8")
        code, out, _ = self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--classified", str(c))
        self.assertEqual(code, 0)
        self.assertIn("RESULT: all differences classified", out)

    def test_negative_limit_does_not_change_the_verdict(self):
        """The safe half of the negative-limit gap: whatever a negative --max-diffs writes, the verdict counts
        every difference and nothing is approved (exit 1)."""
        act, ref = self.two_value_diffs()
        code, out, _ = self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--max-diffs", "-5")
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 2 unclassified differences", out)

    @unittest.expectedFailure
    def test_negative_limit_is_bad_input(self):
        """Open (deferred minor, parked at the round cap): a negative --max-diffs is accepted and the tool prints
        "wrote the first -5"; a user wants exit 2 with an [ERROR] naming --max-diffs."""
        act, ref = self.two_value_diffs()
        code, _, err = self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--max-diffs", "-5")
        self.assertEqual(code, 2)
        self.assertIn("[ERROR]", err)
        self.assertIn("--max-diffs", err)

    def test_limited_file_fed_back_leaves_unwritten_differences_unclassified(self):
        """Pins current behaviour (deferred minor, fails safe): tags come only from rows that were written, so
        a difference beyond --max-diffs stays unclassified until a run writes it."""
        act, ref = self.two_value_diffs()
        args = ("--actual", act, "--reference", ref, "--keys", "id", "--max-diffs", "1")
        self.run_out(*args)
        tag_all(self.out, "timing")
        code, out, _ = self.run_out(*args, "--classified", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("RESULT: 1 unclassified differences", out)

    @unittest.expectedFailure
    def test_limited_file_fed_back_says_why_differences_are_unclassified(self):
        """Open (deferred minor, parked at the round cap): when a difference is unclassified because --max-diffs
        kept it out of the earlier file, the tool does not say so; a user wants that named."""
        act, ref = self.two_value_diffs()
        args = ("--actual", act, "--reference", ref, "--keys", "id", "--max-diffs", "1")
        self.run_out(*args)
        tag_all(self.out, "timing")
        _, _, err = self.run_out(*args, "--classified", str(self.out))
        self.assertRegex(err, r"1 unclassified difference\S* (was|were) not in the earlier file .*--max-diffs")

    @unittest.expectedFailure
    def test_old_recon_file_never_tags_a_different_difference(self):
        """Open (pre-existing at 15a6e0f): reference-compare reads a file without key_format as its own old
        format, so an old recon row made for a NULL key ("~") lands on the literal key "~", and recon's "a\\|b"
        (made for "a|b") on the literal key "a\\|b". Such files should be re-classified, not fed across tools;
        routed to the final review's fix wave."""
        act, ref = self.files([["id", "name"], ["~", "Alpha"], ["a\\|b", "Alpha"]],
                              [["id", "name"], ["~", "Gamma"], ["a\\|b", "Gamma"]])
        old = self.dir / "old_recon.csv"
        # recon before key_format: the rows lib's text, here of a NULL key and of "a|b"
        old.write_text("kind,key,column,actual,reference,classification,note\r\n"
                       "value,~,name,Alpha,Gamma,timing,made for NULL\r\n"
                       "value,a\\|b,name,Alpha,Gamma,timing,made for a|b\r\n", encoding="utf-8")
        self.run_out("--actual", act, "--reference", ref, "--keys", "id", "--classified", str(old))
        self.assertEqual([(r["key"], r["note"]) for r in read_diffs(self.out) if r["classification"]], [])

    @unittest.expectedFailure
    def test_memory_is_bounded_by_the_limit_for_a_wide_report(self):
        """Open: every value difference is kept in memory so the verdict can count it (the brief's Step 3), so
        peak memory grows with the number of differences, not with --max-diffs (1,000 changed columns)."""
        import tracemalloc

        def peak(rows):
            head = ["id"] + [f"c{i}" for i in range(1000)]
            for name, v in (("actual.csv", "A"), ("reference.csv", "B")):
                write_csv(self.dir / name, [head] + [[f"k{r}"] + [v] * 1000 for r in range(rows)])
            tracemalloc.start()
            try:
                self.run_out("--actual", str(self.dir / "actual.csv"), "--reference", str(self.dir / "reference.csv"),
                             "--keys", "id", "--max-diffs", "1")
                return tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        small, wide = peak(1), peak(20)
        self.assertLess(wide - small, 2_000_000, f"peak grew by {(wide - small) / 1e6:.1f} MB for 19,000 more diffs")


if __name__ == "__main__":
    unittest.main()
