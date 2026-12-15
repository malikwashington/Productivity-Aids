"""extract_msg_evidence.py: nested .msg handling, with stand-in Message objects (extract-msg is
not needed)."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import extract_msg_evidence as eme  # noqa: E402


def att(name, data):
    return NS(longFilename=name, data=data)


def msg(body='', attachments=()):
    return NS(body=body, attachments=list(attachments), subject='s')


class NestedTest(unittest.TestCase):
    def test_same_name_at_different_depths_does_not_overwrite(self):
        # outer msg #0 holds a.txt and a nested msg; the nested msg holds its own a.txt
        inner = msg(attachments=[att('a.txt', b'inner')])
        outer = msg(attachments=[att('a.txt', b'outer'), att('fwd.msg', inner)])
        with tempfile.TemporaryDirectory() as tmp:
            nested = eme._extract_nested(outer, Path(tmp), 0, 1, {'written': 0}, [])
            paths = [nested['attachments'][0]['local_path'],
                     nested['attachments'][1]['nested']['attachments'][0]['local_path']]
            self.assertNotEqual(paths[0], paths[1])
            self.assertEqual([Path(p).read_bytes() for p in paths], [b'outer', b'inner'])

    def test_nested_images_reach_the_top_level_list(self):
        images = []
        with tempfile.TemporaryDirectory() as tmp:
            eme._extract_nested(msg(attachments=[att('shot.png', b'\x89PNG')]),
                                Path(tmp), 2, 1, {'written': 0}, images)
        self.assertEqual(len(images), 1)
        self.assertTrue(images[0].endswith('shot.png'))

    def test_a_cut_nested_body_says_so(self):
        long_body = 'x' * (eme.BODY_MAX_CHARS + 5)
        nested = eme._extract_nested(msg(body=long_body), None, 0, 1, {'written': 0}, [])
        self.assertEqual(len(nested['body']), eme.BODY_MAX_CHARS)
        self.assertTrue(any('truncated' in n for n in nested['notes']), nested['notes'])


if __name__ == '__main__':
    unittest.main()
