"""fetch_jira.py: the checks that need no JIRA. `requests` is stubbed when it is not installed,
and every network call is replaced, so nothing here leaves the machine."""
import contextlib
import io
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
try:
    import requests  # noqa: F401
except ImportError:
    _stub = types.ModuleType('requests')
    _stub.exceptions = types.SimpleNamespace(Timeout=TimeoutError, RequestException=OSError)
    _stub.get = None
    sys.modules['requests'] = _stub
import fetch_jira  # noqa: E402


def run_main(*argv):
    """(exit code, stdout) of main() with these arguments."""
    out = io.StringIO()
    with mock.patch.object(sys, 'argv', ['fetch_jira.py', *argv]), \
            contextlib.redirect_stdout(out), \
            mock.patch.object(fetch_jira, 'load_credentials',
                              side_effect=AssertionError('reached credentials')):
        try:
            fetch_jira.main()
        except SystemExit as exc:
            return exc.code, out.getvalue()
    return None, out.getvalue()


class TicketIdTest(unittest.TestCase):
    def test_path_and_url_characters_are_refused_before_any_io(self):
        for bad in ('../../etc', 'PROJ-1/../X', 'PROJ-1?x=1', 'PROJ', '-1', 'PROJ-1a', ''):  # path-lint: allow traversal string under test, not a path that is opened
            with self.subTest(bad=bad):
                code, out = run_main(bad, '--evidence-root', '/tmp/never', '--run-stamp', 's')
                self.assertEqual(code, 1)
                self.assertIn('not a JIRA key', json.loads(out.splitlines()[0])['error'])

    def test_a_real_key_gets_past_the_check(self):
        for good in ('PROJ-2899', 'proj-2899', 'AB2_X-7'):
            with self.subTest(good=good):
                with self.assertRaisesRegex(AssertionError, 'reached credentials'):
                    run_main(good)


class LinkedAttachmentsTest(unittest.TestCase):
    def test_linked_attachments_say_why_they_were_not_downloaded(self):
        linked = {'success': True, 'ticket_id': 'PROJ-2',
                  'attachments': [{'filename': 'a.png'}, {'filename': 'b.msg'}]}
        result = {'ticket_id': 'PROJ-1', 'comments': []}
        with mock.patch.object(fetch_jira, 'find_linked_ticket_ids', return_value=(['PROJ-2'], [])), \
                mock.patch.object(fetch_jira, '_ticket_pattern', return_value=None), \
                mock.patch.object(fetch_jira, 'fetch_jira_issue', return_value=linked):
            fetch_jira.fetch_linked_issues(result, {}, dest_dir=None)
        for att in result['linked_issues'][0]['attachments']:
            self.assertIs(att['downloaded'], False)
            self.assertTrue(att['skip_reason'])


class _Resp:
    def __init__(self, status, text=''):
        self.status_code = status
        self.text = text
        self.closed = False

    def close(self):
        self.closed = True

    def iter_content(self, chunk_size):
        yield b'x' * 10


class ResponsesTest(unittest.TestCase):
    CREDS = {'url': 'https://jira.invalid', 'token': 't', 'verify_ssl': True}

    def test_error_body_is_capped(self):
        body = '<html>' + 'x' * 100_000
        with mock.patch.object(fetch_jira.requests, 'get', return_value=_Resp(500, body), create=True):
            result = fetch_jira.fetch_jira_issue('PROJ-1', self.CREDS)
        self.assertLess(len(result['error']), 1000)
        self.assertIn('truncated', result['error'])

    def test_a_non_200_stream_is_closed(self):
        resp = _Resp(404)
        att = [{'mimeType': 'image/png', 'size': 10, 'content': 'https://jira.invalid/a',
                'filename': 'a.png', 'id': '1'}]
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(fetch_jira.requests, 'get', return_value=resp, create=True):
            fetch_jira.download_attachments(att, self.CREDS, tmp)
        self.assertTrue(resp.closed)
        self.assertEqual(att[0]['skip_reason'], 'HTTP 404')

    def test_a_downloaded_stream_is_closed(self):
        resp = _Resp(200)
        att = [{'mimeType': 'image/png', 'size': 10, 'content': 'https://jira.invalid/a',
                'filename': 'a.png', 'id': '1'}]
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(fetch_jira.requests, 'get', return_value=resp, create=True):
            fetch_jira.download_attachments(att, self.CREDS, tmp)
        self.assertTrue(att[0]['downloaded'])
        self.assertTrue(resp.closed)


class InlineImagesTest(unittest.TestCase):
    def test_a_shared_filename_is_reported_not_collapsed(self):
        result = {
            'issue': {'description': 'see !shot.png! and !other.png|thumbnail!'},
            'comments': [],
            'attachments': [
                {'filename': 'shot.png', 'downloaded': True, 'local_path': '/a/1_shot.png'},
                {'filename': 'shot.png', 'downloaded': True, 'local_path': '/a/2_shot.png'},
                {'filename': 'other.png', 'downloaded': True, 'local_path': '/a/3_other.png'},
            ],
        }
        refs, ambiguous = fetch_jira.inline_image_refs(result)
        self.assertEqual(refs, {'other.png': '/a/3_other.png'})
        self.assertEqual(ambiguous, {'shot.png': ['/a/1_shot.png', '/a/2_shot.png']})


class CleanTextCopiesTest(unittest.TestCase):
    """clean_text is copied into extract_msg_evidence.py; the two must behave the same."""

    def test_both_copies_agree(self):
        import extract_msg_evidence
        for value in ('a\r\nb\rc', 'x\xa0y', 'bell\x07tab\tnl\n', 'en–dash', None, 3):
            self.assertEqual(fetch_jira.clean_text(value), extract_msg_evidence.clean_text(value))


if __name__ == '__main__':
    unittest.main()
