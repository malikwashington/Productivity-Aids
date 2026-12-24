"""Tests for stream_reducer.

The defining behaviours: the stream is ABSORBING — every frame after the terminal one is ignored and
counted — and the draft is a separate field from the final, so an interrupted stream cannot be read as
a complete answer. A suite over a tidy stream would pass against `"".join(frames)`.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import stream_reducer as sr  # noqa: E402


def classify(frame):
    """Frames are (kind, payload) already, so the test's classifier is the identity."""
    return frame


def chunk(text):
    return (sr.CHUNK, text)


class TestAbsorbing(unittest.TestCase):
    def test_frames_after_the_terminal_one_are_ignored(self):
        """The defining behaviour: otherwise the answer has text after its own conclusion."""
        got = sr.reduce(
            [chunk("hel"), chunk("lo"), (sr.FINAL, "hello"), chunk(" extra")], classify=classify
        )
        self.assertEqual(got.final, "hello")
        self.assertEqual(got.draft, "hello")
        self.assertEqual(got.absorbed, 1)

    def test_a_second_terminal_frame_does_not_replace_the_first(self):
        """The first is what the caller may already have acted on."""
        got = sr.reduce([(sr.FINAL, "first"), (sr.FINAL, "second")], classify=classify)
        self.assertEqual(got.final, "first")
        self.assertEqual(got.absorbed, 1)

    def test_a_chunk_after_an_error_is_absorbed(self):
        got = sr.reduce([(sr.ERROR, "boom"), chunk("more")], classify=classify)
        self.assertEqual(got.state, sr.ERROR)
        self.assertEqual(got.absorbed, 1)

    def test_absorbed_frames_are_counted_in_the_total(self):
        got = sr.reduce([(sr.FINAL, "x"), chunk("a"), chunk("b")], classify=classify)
        self.assertEqual((got.frames, got.absorbed), (3, 2))


class TestDraftIsNotTheAnswer(unittest.TestCase):
    def test_an_interrupted_stream_has_no_final(self):
        """The defining behaviour: 'the stream stopped early' has to be expressible."""
        got = sr.reduce([chunk("partial")], classify=classify)
        self.assertEqual(got.state, sr.WORKING)
        self.assertIsNone(got.final)
        self.assertFalse(got.ok)

    def test_the_draft_is_still_available(self):
        got = sr.reduce([chunk("partial")], classify=classify)
        self.assertEqual(got.draft, "partial")

    def test_display_is_true_only_while_working(self):
        working = sr.reduce([chunk("partial")], classify=classify)
        done = sr.reduce([chunk("x"), (sr.FINAL, "x")], classify=classify)
        self.assertTrue(working.display)
        self.assertFalse(done.display, "showing both gives an answer followed by a partial copy")

    def test_display_is_false_with_an_empty_draft(self):
        self.assertFalse(sr.reduce([], classify=classify).display)

    def test_an_empty_stream_is_working_not_ok(self):
        got = sr.reduce([], classify=classify)
        self.assertEqual(got.state, sr.WORKING)
        self.assertFalse(got.ok)


class TestDroppedFramesAreCounted(unittest.TestCase):
    def test_a_dropped_frame_is_counted_not_silent(self):
        """A stream that dropped half its content must not report success silently."""
        got = sr.reduce(
            [chunk("a"), (sr.DROP, None), chunk("b"), (sr.FINAL, "ab")], classify=classify
        )
        self.assertEqual(got.dropped, 1)
        self.assertEqual(got.draft, "ab")

    def test_a_dropped_frame_does_not_end_the_stream(self):
        got = sr.reduce([(sr.DROP, None), (sr.FINAL, "x")], classify=classify)
        self.assertEqual(got.state, sr.FINAL)

    def test_a_clean_stream_drops_nothing(self):
        got = sr.reduce([chunk("x"), (sr.FINAL, "x")], classify=classify)
        self.assertEqual(got.dropped, 0)


class TestErrorFrames(unittest.TestCase):
    def test_an_error_is_not_appended_to_the_draft(self):
        """Otherwise the answer contains an error message as content."""
        got = sr.reduce([chunk("hello"), (sr.ERROR, "rate limited")], classify=classify)
        self.assertEqual(got.draft, "hello")
        self.assertEqual(got.error, "rate limited")
        self.assertIsNone(got.final)

    def test_an_error_is_not_ok(self):
        self.assertFalse(sr.reduce([(sr.ERROR, "x")], classify=classify).ok)


class TestClassifierDiscipline(unittest.TestCase):
    def test_an_unknown_kind_raises(self):
        """Silently discarding its frames is the behaviour being replaced."""
        with self.assertRaises(ValueError) as caught:
            sr.reduce([("mystery", "x")], classify=classify)
        self.assertIn("silently discarded", str(caught.exception))

    def test_a_none_chunk_payload_becomes_empty_text(self):
        got = sr.reduce([(sr.CHUNK, None), (sr.FINAL, "")], classify=classify)
        self.assertEqual(got.draft, "")

    def test_a_non_string_chunk_is_coerced(self):
        got = sr.reduce([(sr.CHUNK, 42), (sr.FINAL, "42")], classify=classify)
        self.assertEqual(got.draft, "42")


if __name__ == "__main__":
    unittest.main()
