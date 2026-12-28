"""The extract_json cases that lived in llmkit/tests/test_runners.py, against structured-output."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import structured_output as so  # noqa: E402


class ExtractEnvelopeTest(unittest.TestCase):
    def test_finds_the_enveloped_object_after_prose(self):
        reply = 'Schema was {"type": "x"}. Answer:\n{"responses": {"a": "}{\\" brace"}} done'
        self.assertEqual(so.extract_json(reply, envelope_key="responses"),
                         {"responses": {"a": '}{" brace'}})

    def test_truncated_envelope_is_not_returned(self):
        # The cut-off object never comes back as a whole; the caller sees no "responses" key.
        got = so.extract_json('{"responses": {"a": 1}', envelope_key="responses")
        self.assertNotIn("responses", got)

    def test_no_json_raises(self):
        with self.assertRaises(so.ExtractError):
            so.extract_json("nothing", envelope_key="responses")


if __name__ == "__main__":
    unittest.main()
