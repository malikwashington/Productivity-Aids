import unittest

from reciprocity import DANGLING, ONE_WAY, assert_reciprocal, audit


class SymmetricRelations(unittest.TestCase):
    def test_a_mutual_edge_is_clean(self):
        graph = {"a": {"relates": ["b"]}, "b": {"relates": ["a"]}}
        report = audit(graph, symmetric=("relates",))
        self.assertTrue(report.ok)
        self.assertEqual(report.checked_edges, 2)

    def test_a_target_that_exists_but_does_not_answer_is_one_way(self):
        # The defining property: existence-only checks pass here, because b is a
        # real node.  The two nodes disagree about whether they are related.
        graph = {"a": {"relates": ["b"]}, "b": {"relates": []}}
        report = audit(graph, symmetric=("relates",))
        self.assertEqual(len(report.defects), 1)
        defect = report.defects[0]
        self.assertEqual((defect.kind, defect.source, defect.target), (ONE_WAY, "a", "b"))
        self.assertIn("disagree", defect.detail)

    def test_a_missing_target_is_a_separate_class(self):
        graph = {"a": {"relates": ["ghost"]}}
        report = audit(graph, symmetric=("relates",))
        self.assertEqual(report.defects[0].kind, DANGLING)
        self.assertEqual(report.of_kind(ONE_WAY), ())

    def test_the_two_classes_are_reported_side_by_side(self):
        graph = {"a": {"relates": ["b", "ghost"]}, "b": {"relates": []}}
        report = audit(graph, symmetric=("relates",))
        self.assertEqual(len(report.of_kind(DANGLING)), 1)
        self.assertEqual(len(report.of_kind(ONE_WAY)), 1)


class DirectedRelations(unittest.TestCase):
    def test_a_forward_edge_must_be_answered_by_its_stated_inverse(self):
        graph = {
            "old": {"superseded_by": ["new"]},
            "new": {"supersedes": ["old"]},
        }
        report = audit(graph, directed=(("superseded_by", "supersedes"),))
        self.assertTrue(report.ok)

    def test_the_inverse_is_not_the_same_relation(self):
        # Requiring symmetry here would demand that "new" be superseded by the
        # thing it supersedes, which is the opposite of the intended meaning.
        graph = {
            "old": {"superseded_by": ["new"]},
            "new": {"supersedes": ["old"]},
        }
        report = audit(graph, symmetric=("superseded_by",))
        self.assertEqual(len(report.of_kind(ONE_WAY)), 1)

    def test_a_missing_inverse_is_one_way(self):
        graph = {"old": {"superseded_by": ["new"]}, "new": {}}
        report = audit(graph, directed=(("superseded_by", "supersedes"),))
        self.assertEqual(report.of_kind(ONE_WAY)[0].target, "new")


class RelationsNotDeclared(unittest.TestCase):
    def test_an_undeclared_relation_is_left_alone(self):
        # A graph has one-directional relations on purpose; demanding reciprocity
        # of all of them produces noise that gets the check switched off.
        graph = {"a": {"mentions": ["b"]}, "b": {}}
        report = audit(graph, symmetric=("relates",))
        self.assertTrue(report.ok)
        self.assertEqual(report.checked_edges, 0)

    def test_an_empty_graph_is_clean(self):
        self.assertTrue(audit({}, symmetric=("relates",)).ok)


class NothingIsWritten(unittest.TestCase):
    def test_the_input_graph_is_not_modified(self):
        graph = {"a": {"relates": ["b"]}, "b": {"relates": []}}
        audit(graph, symmetric=("relates",))
        self.assertEqual(graph["b"]["relates"], [])


class AssertReciprocal(unittest.TestCase):
    def test_raises_and_names_both_endpoints(self):
        with self.assertRaises(ValueError) as caught:
            assert_reciprocal({"a": {"relates": ["b"]}, "b": {}}, symmetric=("relates",))
        message = str(caught.exception)
        self.assertIn("a", message)
        self.assertIn("b", message)
        self.assertIn("1 of 1", message)

    def test_a_reciprocal_graph_does_not_raise(self):
        assert_reciprocal(
            {"a": {"relates": ["b"]}, "b": {"relates": ["a"]}}, symmetric=("relates",)
        )


if __name__ == "__main__":
    unittest.main()
