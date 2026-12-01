import unittest

from llmkit import cite


class CiteTest(unittest.TestCase):
    def setUp(self):
        self.tree = {"experience": [{"org": "Acme", "bullets": ["Built the ETL.", "Cut cost 40%."]}],
                     "years": 7}
        self.doc = "We need Spark. Airflow is a plus!\n\nRemote OK."
        self.indexes = {"profile": cite.index_map(cite.tree_index(self.tree)),
                        "doc": cite.index_map(cite.sentence_index(self.doc))}

    def test_tree_ids_are_paths(self):
        idx = self.indexes["profile"]
        self.assertEqual(idx["experience[0].bullets[1]"], "Cut cost 40%.")
        self.assertEqual(idx["years"], "7")

    def test_sentences_are_numbered_in_order(self):
        self.assertEqual(cite.sentence_index(self.doc),
                         [("doc[0]", "We need Spark."), ("doc[1]", "Airflow is a plus!"),
                          ("doc[2]", "Remote OK.")])

    def test_valid_citations(self):
        sources = [{"kind": "profile", "id": "experience[0].bullets[0]", "supports": "skill"},
                   {"kind": "doc", "id": "doc[0]"}]
        self.assertEqual(cite.source_problems(sources, self.indexes, required_kinds=("doc",),
                                              supports_required=("skill",)), [])
        self.assertEqual(cite.resolved(sources, self.indexes)[0]["text"], "Built the ETL.")

    def test_fabricated_and_missing_citations(self):
        problems = cite.source_problems([{"kind": "profile", "id": "experience[3]"},
                                         {"kind": "web", "id": "x"}], self.indexes,
                                        required_kinds=("doc",))
        self.assertEqual(len(problems), 3)


if __name__ == "__main__":
    unittest.main()
