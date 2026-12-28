"""sql_text.strip: golden outputs recorded from the six copies this lib replaced."""
import unittest

import _libpath  # noqa: F401
from sql_text import strip

CASES = ["SELECT 'a--b', \"x/*y\" -- c\nFROM t /* d */ WHERE e = 'it''s' AND f = 'q\\'s'",
         "SELECT 1 /* unclosed", "SELECT `--` FROM [a--b]"]


class TestStrip(unittest.TestCase):
    def test_strip_comments_golden(self):
        self.assertEqual([strip.strip_comments(c) for c in CASES], [
            'SELECT \'a--b\', "x/*y" \n\nFROM t   WHERE e = \'it\'\'s\' AND f = \'q\\\'s\'',
            'SELECT 1  ', 'SELECT `--` FROM [a\n'])

    def test_blank_literals_golden(self):
        self.assertEqual([strip.blank_literals(c) for c in CASES], [
            'SELECT  x ,  x  \nFROM t   WHERE e =  x  AND f =  x s x ', 'SELECT 1  ', 'SELECT  x  FROM  x '])


if __name__ == "__main__":
    unittest.main()
