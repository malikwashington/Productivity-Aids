import unittest

from llmkit import htmltext
from llmkit.htmltext import UnclosedElement, decode, html_to_text, place_cells


class BlocksAndTablesTest(unittest.TestCase):
    def test_one_line_per_block(self):
        markup = "<h1>Title</h1><p>First  para\n graph.</p><div>Second<br>third</div>"
        self.assertEqual(html_to_text(markup), "Title\nFirst para graph.\nSecond\nthird\n")

    def test_inline_elements_do_not_break_words(self):
        self.assertEqual(html_to_text("<p>re<b>ven</b>ue</p>"), "revenue\n")

    def test_entities_and_non_breaking_spaces(self):
        self.assertEqual(html_to_text("<p>a&nbsp;&nbsp;b &amp; c&#x41;</p>"), "a b & cA\n")

    def test_row_per_line_spacer_cells_dropped(self):
        markup = ("<table><tr><td>Revenue</td><td>&nbsp;</td><td>$</td><td></td><td>1,200</td></tr>"
                  "<tr><th>Cost</th><td><p>300</p></td></tr></table><p>after</p>")
        self.assertEqual(html_to_text(markup), "Revenue | $ | 1,200\nCost | 300\nafter\n")

    def test_block_inside_cell_does_not_split_the_row(self):
        markup = "<table><tr><td><div>Net</div><div>income</div></td><td>5</td></tr></table>"
        self.assertEqual(html_to_text(markup), "Net income | 5\n")

    def test_nested_table_in_document_order(self):
        markup = ("<table><tr><td>A</td><td><table><tr><td>i1</td><td>x</td></tr>"
                  "<tr><td>i2</td></tr></table></td><td>B</td></tr>"
                  "<tr><td>C</td></tr></table>")
        self.assertEqual(html_to_text(markup), "A\ni1 | x\ni2\nB\nC\n")

    def test_cell_without_row_starts_a_row(self):
        self.assertEqual(html_to_text("<table><td>a</td><td>b</td></table>"), "a | b\n")

    def test_cells_outside_a_table_stay_apart(self):
        self.assertEqual(html_to_text("<td>12</td><td>34</td>"), "12\n34\n")

    def test_unclosed_table_is_flushed(self):
        self.assertEqual(html_to_text("<table><tr><td>a<td>b"), "a | b\n")

    def test_empty_document(self):
        self.assertEqual(html_to_text(""), "")
        self.assertEqual(html_to_text("<p> </p>"), "")


class HiddenContentTest(unittest.TestCase):
    def test_hidden_elements_dropped(self):
        markup = ("<html><head><title>T</title><style>p{}</style></head><body>"
                  "<script>var x = '<p>no</p>';</script><template><p>no</p></template>"
                  "<p>yes</p></body></html>")
        self.assertEqual(html_to_text(markup), "yes\n")

    def test_hidden_attribute_and_styles(self):
        markup = ('<div hidden>a</div><div style="DISPLAY : None">b</div>'
                  '<div style="color:red; visibility: hidden">c</div>'
                  '<div style="display:block">shown</div>')
        self.assertEqual(html_to_text(markup), "shown\n")

    def test_hidden_inline_text_joins_like_a_browser(self):
        self.assertEqual(html_to_text('<p>ab<span style="display:none">XX</span>cd</p>'), "abcd\n")

    def test_nested_same_tag_inside_hidden(self):
        markup = "<div hidden><div>a</div>b</div><p>c</p>"
        self.assertEqual(html_to_text(markup), "c\n")

    def test_stray_end_tag_inside_hidden_does_not_end_it(self):
        self.assertEqual(html_to_text("<div hidden>a</span>b</div>c"), "c\n")

    def test_hidden_cell_keeps_neighbours_apart(self):
        markup = "<table><tr><td>a<td hidden>b<td>c</tr><tr hidden><td>x</tr><tr><td>d</table>"
        self.assertEqual(html_to_text(markup), "a | c\nd\n")

    def test_hidden_optional_end_elements_end_where_a_browser_ends_them(self):
        self.assertEqual(html_to_text("<ul><li hidden>no<li>yes</ul>"), "yes\n")
        self.assertEqual(html_to_text("<p hidden><b>no<p>yes"), "yes\n")
        self.assertEqual(html_to_text("<ul><li hidden>no</ul><p>yes</p>"), "yes\n")
        # A list opened inside the hidden <li> holds the inner <li> start.
        self.assertEqual(html_to_text("<ul><li hidden><ul><li>no</ul></li><li>yes</ul>"), "yes\n")

    def test_hidden_optional_end_element_at_end_of_input_is_not_refused(self):
        self.assertEqual(html_to_text("<p>a</p><p hidden>b"), "a\n")

    def test_hidden_void_element_ignored(self):
        self.assertEqual(html_to_text("<p>a<br hidden>b<img hidden>c</p>"), "abc\n")

    def test_unclosed_head_recovered_at_body(self):
        markup = "<html><head><meta charset=utf-8><title>T</title><body><p>Hi</p>"
        self.assertEqual(html_to_text(markup), "Hi\n")

    def test_extra_dropped_elements(self):
        markup = "<meta:block><p>ids</p></meta:block><nav>menu</nav><p>body</p>"
        self.assertEqual(html_to_text(markup), "ids\nmenu\nbody\n")
        self.assertEqual(html_to_text(markup, drop=["META:Block", "nav"]), "body\n")

    def test_unclosed_dropped_element_refused(self):
        with self.assertRaisesRegex(UnclosedElement, "<script>"):
            html_to_text("<p>a</p><script>x")
        with self.assertRaisesRegex(UnclosedElement, "<div>"):
            html_to_text('<p>a</p><div style="display:none"><p>b')


class CommentsTest(unittest.TestCase):
    # Python 3.9's html.parser printed the comment in the first three cases as text,
    # body included; the converter parses comments itself so every interpreter agrees.
    def test_comment_closers_from_the_html_spec(self):
        self.assertEqual(html_to_text("<p>a<!-- secret --!>b</p>"), "ab\n")
        self.assertEqual(html_to_text("<p>a<!-->b</p>"), "ab\n")
        self.assertEqual(html_to_text("<p>a<!--->b</p>"), "ab\n")
        self.assertEqual(html_to_text("<p>a<!-- x -->b</p>"), "ab\n")
        self.assertEqual(html_to_text("<p>a<!---->b</p>"), "ab\n")

    def test_dash_dash_space_does_not_close(self):
        # As in a browser, the comment runs on to the next real closer.
        self.assertEqual(html_to_text("<p>x<!-- y -- >z</p><!-- w --><p>v</p>"), "x\nv\n")

    def test_unclosed_comment_refused(self):
        with self.assertRaisesRegex(UnclosedElement, "<!--"):
            html_to_text("<p>a</p><!-- the rest <p>b</p>")
        with self.assertRaises(UnclosedElement):
            html_to_text("<p>a</p><!-- x -- >")

    def test_comment_opener_inside_script_is_not_a_comment(self):
        self.assertEqual(html_to_text("<script>if (a<!--b) {}</script><p>c</p>"), "c\n")

    def test_comment_opener_inside_attribute_is_not_a_comment(self):
        self.assertEqual(html_to_text('<p title="<!--">c</p>'), "c\n")

    def test_cdata_and_marked_sections(self):
        self.assertEqual(html_to_text("<p>a<![CDATA[x > y]]>b</p>"), "ab\n")
        self.assertEqual(html_to_text("<p><![if !supportLists]>1.<![endif]> Item</p>"), "1. Item\n")
        self.assertEqual(html_to_text("<p>a<![foo[x]>b</p>"), "ab\n")
        with self.assertRaisesRegex(UnclosedElement, "CDATA"):
            html_to_text("<p>a</p><![CDATA[ the rest")


class DecodeTest(unittest.TestCase):
    def test_utf8_with_and_without_bom(self):
        self.assertEqual(decode("café".encode("utf-8")), ("café", 0))
        self.assertEqual(decode(b"\xef\xbb\xbf<p>x</p>"), ("<p>x</p>", 0))

    def test_cp1252_fallback_counts_replacements(self):
        text, replaced = decode(b"\x93quoted\x94 \x96 caf\xe9")
        self.assertEqual((text, replaced), ("“quoted” – café", 0))
        text, replaced = decode(b"a\x81b\x8dc")
        self.assertEqual((text, replaced), ("a�b�c", 2))


class PlaceCellsTest(unittest.TestCase):
    def test_plain_and_colspan(self):
        self.assertEqual(place_cells([[(1, 1), (2, 1), (1, 1)], [(1, 1)]]), [[0, 1, 3], [0]])

    def test_rowspan_pushes_later_rows_right(self):
        rows = [[(1, 3), (1, 1), (1, 1)],
                [(1, 1), (1, 1)],
                [(1, 1)],
                [(1, 1), (1, 1)]]
        self.assertEqual(place_cells(rows), [[0, 1, 2], [1, 2], [1], [0, 1]])

    def test_block_spanning_rows_and_columns(self):
        rows = [[(1, 1), (2, 2), (1, 1)],
                [(1, 1), (1, 1)],
                [(1, 1), (1, 1), (1, 1)]]
        self.assertEqual(place_cells(rows), [[0, 1, 3], [0, 3], [0, 1, 2]])

    def test_spans_below_one_count_as_one(self):
        self.assertEqual(place_cells([[(0, 0), (-2, 1)], [(1, 1)]]), [[0, 1], [0]])

    def test_empty(self):
        self.assertEqual(place_cells([]), [])
        self.assertEqual(place_cells([[]]), [[]])


class VersionTest(unittest.TestCase):
    def test_version_is_a_string(self):
        self.assertIsInstance(htmltext.TEXT_VERSION, str)
        self.assertTrue(htmltext.TEXT_VERSION)


if __name__ == "__main__":
    unittest.main()
