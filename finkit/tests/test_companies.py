from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from finkit import companies

DATA = companies.load()
BY_ID = {record["id"]: record for record in DATA["entities"]}


class BundledTable(unittest.TestCase):
    def test_the_bundled_table_loads_with_its_provenance(self):
        self.assertEqual(len(DATA["entities"]), 500)
        self.assertEqual(DATA["_captured"], "2026-12-01")
        self.assertIn("unlicensed", DATA["_gics_caveat"])

    def test_records_have_the_entity_shape_and_keep_their_extra_fields(self):
        googl = BY_ID["GOOGL"]
        self.assertEqual((googl["name"], googl["names"], googl["aliases"], googl["group"]),
                         ("Alphabet Inc.", ["alphabet"], ["GOOG"], "Communication Services"))
        self.assertEqual((googl["cik"], googl["tickers"]), (1652044, ["GOOGL", "GOOG"]))

    def test_aliases_are_identifiers_and_nicknames_are_table_level(self):
        self.assertEqual(BY_ID["BRK.B"]["aliases"], ["BRK", "BRK-A", "BRK-B", "BRK.A"])
        self.assertEqual(DATA["aliases"]["google"], "GOOGL")
        self.assertEqual(DATA["aliases"]["bofa"], "BAC")
        for record in DATA["entities"]:
            for alias in record["aliases"]:
                self.assertEqual(alias, alias.upper(), record["id"])

    def test_a_re_registered_company_is_one_record(self):
        blk = BY_ID["BLK"]
        self.assertEqual((blk["cik"], blk["predecessor_ciks"]), (2012383, [1364742]))
        self.assertIn("blackrock finance", blk["former_names"])
        self.assertEqual(BY_ID["XOM"]["predecessor_ciks"], [34088])

    def test_groups_are_the_eleven_gics_sectors(self):
        self.assertEqual(len({record["group"] for record in DATA["entities"]}), 11)

    def test_names_are_stored_normalised(self):
        for record in DATA["entities"]:
            for name in record["names"] + record["former_names"]:
                self.assertEqual(companies.normalise(name), name, record["id"])
        self.assertEqual(companies.normalise("Procter & Gamble's"), "procter and gambles")

    def test_sub_industry_phrases_name_real_sub_industries(self):
        table = companies.table_data(group="sub_industry")
        labels = {record["group"] for record in table["entities"]}
        for phrase, targets in table["groups"].items():
            self.assertLessEqual(set(targets), labels, phrase)
        self.assertEqual(BY_ID["PFE"]["group"], "Health Care")     # the bundled data is unchanged

    def test_table_data_rejects_an_unknown_grouping(self):
        with self.assertRaises(ValueError):
            companies.table_data(group="industry")


class Validation(unittest.TestCase):
    def record(self, **changes):
        return dict({"id": "ACME", "name": "Acme", "names": [], "former_names": [], "aliases": [], "group": None},
                    **changes)

    def test_shape_errors(self):
        cases = [
            ({}, "must be a list"),
            ([1], "must be an object"),
            ([{"id": "A"}], "missing name"),
            ([self.record(id="")], "id must be a non-empty string"),
            ([self.record(name=" ")], "name must be"),
            ([self.record(names="acme")], "names must be a list of strings"),
            ([self.record(group=3)], "group must be"),
            ([self.record(), self.record(name="Other")], "already the id"),
            ([self.record(), self.record(id="B", aliases=["acme"])], "already the id"),
        ]
        for records, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    companies.validate_entities(records)

    def test_a_file_with_a_dangling_nickname_or_unknown_key_is_refused(self):
        for change, message in (({"aliases": {"acme co": "NOPE"}}, "unknown id"),
                                ({"group_phrases": {}}, "unknown keys")):
            data = dict(copy.deepcopy(DATA), **change)
            with tempfile.TemporaryDirectory() as folder, self.subTest(message=message):
                path = Path(folder) / "c.json"
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, message):
                    companies.load(path)


def _put_llmkit_first_on_the_path():
    """Find llmkit by its registry name, not by where it sits.

    Looks for the nearest registry.json above this file and puts the parent
    of the registered llmkit folder first on sys.path. Anything missing or
    unreadable means nothing is added, and the import below then fails as it
    always has when finkit is copied alone.
    """
    import json
    import sys
    try:
        here = Path(__file__).resolve().parent
        for folder in [here] + list(here.parents):
            registry = folder / "registry.json"
            if registry.is_file():
                entry = json.loads(registry.read_text(encoding="utf-8"))["modules"]["llmkit"]
                parent = (folder / entry["path"]).parent
                if parent.is_dir():
                    sys.path.insert(0, str(parent))
                return
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        pass


_put_llmkit_first_on_the_path()
try:
    from llmkit import entities as llmkit_entities
except ImportError:      # finkit copied without llmkit beside it
    llmkit_entities = None


@unittest.skipIf(llmkit_entities is None, "llmkit.entities not available")
class LlmkitTable(unittest.TestCase):
    def test_llmkit_loads_the_file_as_is(self):
        table = llmkit_entities.load(companies.DEFAULT_PATH)
        self.assertEqual(len(table.entities), 500)
        found = {text: llmkit_entities.lookup(table, text)["id"]
                 for text in ("bofa", "Alphabet", "BRK-B", "GOOG", "jp morgan")}
        self.assertEqual(found, {"bofa": "BAC", "Alphabet": "GOOGL", "BRK-B": "BRK.B",
                                 "GOOG": "GOOGL", "jp morgan": "JPM"})

    def test_the_sub_industry_grouping_resolves_curated_phrases(self):
        table = llmkit_entities.make_table(**companies.table_data(group="sub_industry"))
        groups = llmkit_entities.resolve(table, "How did big pharma do last year?")["groups"]
        self.assertEqual({group["label"] for group in groups}, {"Pharmaceuticals", "Biotechnology"})
        self.assertIn("PFE", next(g for g in groups if g["label"] == "Pharmaceuticals")["members"])


if __name__ == "__main__":
    unittest.main()
