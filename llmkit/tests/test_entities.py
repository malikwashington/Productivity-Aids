from __future__ import annotations

import json
import os
import tempfile
import unittest

from llmkit import entities as en

ENTITIES = [
    {"id": "QZX", "name": "Quizzix Holdings Inc", "names": ["quizzix holdings", "quizzix"],
     "former_names": ["quizzix widget co"], "aliases": [], "group": "Widget Makers"},
    {"id": "BRV.B", "name": "Bravura Partners", "names": ["bravura"],
     "former_names": [], "aliases": ["BRVB", "BRV.A"], "group": "Regional Lenders"},
    {"id": "HLM", "name": "Hollow & Mason Ltd", "names": ["hollow and mason"],
     "former_names": [], "aliases": [], "group": "Widget Makers"},
    {"id": "PKC", "name": "Peak Corp", "names": ["peak"], "former_names": [],
     "aliases": [], "group": None},
    {"id": "ON", "name": "Onward Systems", "names": ["onward systems", "onward"],
     "former_names": ["peak"], "aliases": [], "group": "Regional Lenders"},
    {"id": "NVL", "name": "Novella Société", "names": ["novella"], "former_names": [],
     "aliases": []},
]
ALIASES = {"qz": "QZX", "the hollow": "HLM"}
GROUPS = {"lenders": ["Regional Lenders"]}


def table():
    return en.make_table(ENTITIES, ALIASES, GROUPS, id_stop_words=["ON"],
                         common_words=["peak"])


class NormaliseTest(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(en.normalise("Hollow & Mason, Ltd."), "hollow and mason ltd")
        self.assertEqual(en.normalise("O'Brien’s"), "obriens")
        self.assertEqual(en.normalise("Novella Société"), "novella société")
        self.assertEqual(en.normalise("Straße"), "strasse")
        self.assertEqual(en.normalise(None), "")


class TableTest(unittest.TestCase):
    def test_make_table_rejects_bad_tables(self):
        cases = [
            ([{"id": "A", "name": "A"}, {"id": "a", "name": "B"}], {}, "duplicate id"),
            ([{"id": "A", "name": "A", "aliases": ["B"]}, {"id": "B", "name": "B"}], {},
             "already the id or an alias of 'A'"),
            ([{"id": "A", "name": "A"}], {"nick": "Z"}, "unknown id 'Z'"),
            ([{"id": "", "name": "A"}], {}, "id must be"),
            ([{"id": "A"}], {}, "name must be"),
            ([{"id": "A", "name": "A", "names": "a"}], {}, "names must be a list"),
        ]
        for entities, aliases, message in cases:
            with self.assertRaises(ValueError) as ctx:
                en.make_table(entities, aliases)
            self.assertIn(message, str(ctx.exception))

    def test_alias_equal_to_own_id_is_fine(self):
        en.make_table([{"id": "A", "name": "A", "aliases": ["A"]}])

    def test_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "table.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"_note": "fixture", "entities": ENTITIES, "aliases": ALIASES,
                           "groups": GROUPS, "id_stop_words": ["ON"],
                           "common_words": ["peak"]}, fh)
            loaded = en.load(path)
            self.assertEqual(loaded.sha256, table().sha256)
            self.assertEqual(len(loaded.entities), len(ENTITIES))

            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"entities": ENTITIES, "alias": {}}, fh)
            with self.assertRaisesRegex(ValueError, r"unknown keys \['alias'\]"):
                en.load(path)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"entities": ENTITIES, "aliases": {"x": "NOPE"}}, fh)
            with self.assertRaisesRegex(ValueError, "table.json: .*unknown id 'NOPE'"):
                en.load(path)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{not json")
            with self.assertRaisesRegex(ValueError, "table.json"):
                en.load(path)


class LookupTest(unittest.TestCase):
    def setUp(self):
        self.t = table()

    def found(self, text):
        result = en.lookup(self.t, text)
        self.assertEqual(result["status"], "found", text)
        return result["id"], result["how"]

    def test_cascade(self):
        self.assertEqual(self.found(" qzx "), ("QZX", "id"))
        self.assertEqual(self.found("The Hollow"), ("HLM", "alias"))
        self.assertEqual(self.found("BRVB"), ("BRV.B", "variant"))
        self.assertEqual(self.found("brv-b"), ("BRV.B", "variant"))
        self.assertEqual(self.found("BRV"), ("BRV.B", "variant"))
        self.assertEqual(self.found("Quizzix Holdings Inc."), ("QZX", "name"))
        self.assertEqual(self.found("hollow & mason"), ("HLM", "name"))
        self.assertEqual(self.found("Quizzix Widget Co"), ("QZX", "former name"))

    def test_current_name_beats_former_name(self):
        self.assertEqual(self.found("peak"), ("PKC", "name"))

    def test_variant_rule_is_a_parameter(self):
        self.assertEqual(en.lookup(self.t, "brv-b", variant=None)["status"], "unknown")

    def test_ambiguous_variant_does_not_match(self):
        t = en.make_table([{"id": "X.A", "name": "Xa"}, {"id": "X.B", "name": "Xb"}])
        self.assertEqual(en.lookup(t, "X")["status"], "unknown")

    def test_nearest(self):
        result = en.lookup(self.t, "Quizix Holdings")
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["nearest"][0]["id"], "QZX")
        self.assertLessEqual(len(result["nearest"]), 3)
        self.assertEqual(en.lookup(self.t, "zzzzzzzzzz")["nearest"], [])
        self.assertEqual(en.lookup(self.t, "")["nearest"], [])


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.t = table()

    def ids(self, text):
        return [(e["id"], e["how"], e["text"]) for e in en.resolve(self.t, text)["entities"]]

    def test_ids_names_and_offsets(self):
        text = "Compare QZX with Hollow & Mason’s margins and Bravura."
        self.assertEqual(self.ids(text), [("QZX", "id", "QZX"),
                                          ("HLM", "name", "Hollow & Mason’s"),
                                          ("BRV.B", "name", "Bravura")])

    def test_lowercase_id_is_not_an_id(self):
        self.assertEqual(self.ids("what about qzx"), [])

    def test_stop_word_id_and_common_word_name(self):
        self.assertEqual(self.ids("Turn ON the peak season report"), [])
        self.assertEqual(self.ids("How did Peak do?"), [("PKC", "name", "Peak")])

    def test_longest_span_wins(self):
        self.assertEqual(self.ids("quizzix holdings results"),
                         [("QZX", "name", "quizzix holdings")])

    def test_one_entity_named_several_ways_listed_once(self):
        found = self.ids("BRVB and BRV.A and Bravura")
        self.assertEqual(found, [("BRV.B", "variant", "BRVB")])

    def test_alias_and_unicode_name(self):
        self.assertEqual(self.ids("the hollow vs Novella Société"),
                         [("HLM", "alias", "the hollow"), ("NVL", "name", "Novella Société")])

    def test_limit(self):
        self.assertEqual(len(en.resolve(self.t, "QZX HLM PKC BRVB", limit=2)["entities"]), 2)

    def test_groups_only_without_entities(self):
        result = en.resolve(self.t, "top five widget maker by revenue")
        self.assertEqual(result["entities"], [])
        self.assertEqual(result["groups"], [{"label": "Widget Makers", "text": "widget maker",
                                             "members": ["HLM", "QZX"]}])
        self.assertEqual(result["largest"], 5)
        lenders = en.resolve(self.t, "all lenders")["groups"]
        self.assertEqual(lenders[0]["members"], ["BRV.B", "ON"])
        named = en.resolve(self.t, "top widget makers like QZX")
        self.assertEqual(named["groups"], [])
        self.assertNotIn("largest", named)
        self.assertEqual(named["table_sha256"], self.t.sha256)


class RankingCountTest(unittest.TestCase):
    def test_counts(self):
        cases = {"top five": 5, "largest 10 lenders": 10, "the 3 biggest": 3,
                 "top twenty-one": 21, "top 2024 results": True, "top 100": True,
                 "top lenders": True, "top 1,000.5": True, "nothing ranked": None,
                 "": None}
        for text, expected in cases.items():
            self.assertEqual(en.ranking_count(text), expected, text)


class ScopeTest(unittest.TestCase):
    def resolution(self, *ids):
        return {"entities": [{"id": i} for i in ids]}

    def test_scope(self):
        self.assertEqual(en.effective_scope(self.resolution(), []),
                         {"ids": [], "how": "open", "set_aside": []})
        self.assertEqual(en.effective_scope(self.resolution("A"), None)["how"], "named")
        self.assertEqual(en.effective_scope(self.resolution(), ["B"])["ids"], ["B"])
        self.assertEqual(en.effective_scope(self.resolution("A", "B"), ["B", "C"]),
                         {"ids": ["A", "B", "C"], "how": "named_and_given", "set_aside": []})
        self.assertEqual(en.effective_scope(self.resolution("A"), ["C"]),
                         {"ids": ["A"], "how": "named", "set_aside": ["C"]})
        self.assertEqual(en.effective_scope({"error": "x"}, ["C"])["how"], "given")


class SpellingNamesTest(unittest.TestCase):
    def test_shape(self):
        names = en.spelling_names(table(), ["QZX", "brvb", "NOPE"])
        self.assertEqual(names["scope"], {"BRV.B": ["bravura", "partners"],
                                          "QZX": ["holdings", "quizzix", "widget"]})
        self.assertIn("société", names["known"])
        self.assertIn("onward", names["known"])
        self.assertNotIn("mason", names["known"])     # under 6 letters
        self.assertEqual(names["known"], sorted(names["known"]))


if __name__ == "__main__":
    unittest.main()
