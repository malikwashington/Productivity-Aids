import json
import os
import tempfile
import unittest
from unittest import mock

from llmkit import fsio


class AllowlistTest(unittest.TestCase):
    def setUp(self):
        # The fixture lives in a temp dir, which is always writable; point the scratch
        # roots elsewhere so the negative cases can be exercised inside it.
        self.base = os.path.realpath(tempfile.mkdtemp())
        self._scratch = mock.patch.object(fsio, "_scratch_roots", return_value=("/nonexistent",))
        self._scratch.start()
        fsio.set_write_roots(["out"], files=["state.json"], base=self.base)

    def tearDown(self):
        self._scratch.stop()
        fsio.set_write_roots()

    def test_inside_a_root_is_written_atomically(self):
        path = os.path.join(self.base, "out", "deep", "x.json")
        fsio.atomic_write_json(path, {"a": 1})
        with open(path) as fh:
            self.assertEqual(json.load(fh), {"a": 1})
        self.assertFalse(os.path.exists(path + ".tmp"))

    def test_root_file_and_its_companions(self):
        path = os.path.join(self.base, "state.json")
        fsio.atomic_write_json(path, [])
        self.assertTrue(fsio.backup_once(path))

    def test_outside_is_refused_before_anything_is_created(self):
        for bad in ("profile.yaml", "out/../escape.json", "outside/x.json"):
            target = os.path.join(self.base, bad)
            with self.assertRaises(fsio.WriteOutsideAllowlist, msg=bad):
                fsio.atomic_write_json(target, {})
        self.assertFalse(os.path.exists(os.path.join(self.base, "outside")))

    def test_sibling_prefix_is_not_inside(self):
        with self.assertRaises(fsio.WriteOutsideAllowlist):
            fsio.atomic_write_text(os.path.join(self.base, "out-evil", "x"), "")

    def test_env_adds_a_root(self):
        extra = os.path.join(self.base, "adhoc")
        with mock.patch.dict(os.environ, {fsio.ROOTS_ENV: extra}):
            fsio.atomic_write_text(os.path.join(extra, "x.txt"), "ok")

    def test_unconfigured_error_says_how_to_fix(self):
        fsio.set_write_roots()
        with self.assertRaises(fsio.WriteOutsideAllowlist) as ctx:
            fsio.atomic_write_text(os.path.join(self.base, "x"), "")
        self.assertIn("set_write_roots", str(ctx.exception))


class SingleWriterTest(unittest.TestCase):
    def test_second_writer_is_refused(self):
        path = os.path.join(tempfile.mkdtemp(), "store.json")
        with fsio.single_writer(path):
            with self.assertRaises(fsio.SingleWriterBusy):
                with fsio.single_writer(path):
                    pass
        with fsio.single_writer(path):
            pass


if __name__ == "__main__":
    unittest.main()
