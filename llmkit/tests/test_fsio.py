import json
import os
import shutil
import stat
import tempfile
import threading
import time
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


    def test_root_file_temp_name_is_a_companion(self):
        path = os.path.join(self.base, "state.json")
        fsio.atomic_write_text(path, "x")
        with self.assertRaises(fsio.WriteOutsideAllowlist):
            fsio.assert_write_allowed(os.path.join(self.base, "other.json.fsio-0123456789ab.tmp"))
        fsio.assert_write_allowed(path + ".fsio-0123456789ab.tmp")


def _temps(directory):
    return [n for n in os.listdir(directory) if fsio.is_temp_name(n)]


class AtomicWriteTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = os.path.join(self.dir, "x.json")

    def test_bytes_round_trip_and_no_temp_left(self):
        fsio.atomic_write_bytes(self.path, b"\x00\xff")
        with open(self.path, "rb") as fh:
            self.assertEqual(fh.read(), b"\x00\xff")
        self.assertEqual(_temps(self.dir), [])
        with self.assertRaises(TypeError):
            fsio.atomic_write_bytes(self.path, "text")

    def test_failed_replace_removes_temp_and_keeps_old_file(self):
        fsio.atomic_write_text(self.path, "old")
        with mock.patch.object(fsio.os, "replace", side_effect=OSError("disk gone")):
            with self.assertRaises(OSError):
                fsio.atomic_write_text(self.path, "new")
        with open(self.path) as fh:
            self.assertEqual(fh.read(), "old")
        self.assertEqual(_temps(self.dir), [])

    def test_unserializable_json_creates_nothing(self):
        with self.assertRaises(TypeError):
            fsio.atomic_write_json(self.path, {"a": object()})
        self.assertEqual(os.listdir(self.dir), [])

    def test_concurrent_writers_use_distinct_temp_files(self):
        seen = []
        real_open_temp = fsio._open_temp

        def spy(path):
            fd, tmp = real_open_temp(path)
            seen.append(tmp)
            return fd, tmp

        with mock.patch.object(fsio, "_open_temp", side_effect=spy):
            threads = [threading.Thread(target=fsio.atomic_write_text,
                                        args=(self.path, str(i) * 10000)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(len(set(seen)), 8)
        with open(self.path) as fh:
            text = fh.read()
        self.assertEqual(len(text), 10000)
        self.assertEqual(len(set(text)), 1)
        self.assertEqual(_temps(self.dir), [])

    def test_mode_follows_umask_not_mkstemp(self):
        fsio.atomic_write_text(self.path, "x")
        old = os.umask(0o022)
        os.umask(old)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o666 & ~old)

    def test_backup_once_leaves_no_temp(self):
        fsio.atomic_write_text(self.path, "v1")
        self.assertEqual(fsio.backup_once(self.path), self.path + ".bak")
        with open(self.path + ".bak") as fh:
            self.assertEqual(fh.read(), "v1")
        self.assertEqual(_temps(self.dir), [])


class CleanTempTest(unittest.TestCase):
    def test_removes_only_old_fsio_temps(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        old = os.path.join(d, "a.json.fsio-0123456789ab.tmp")
        young = os.path.join(d, "a.json.fsio-ba9876543210.tmp")
        foreign = os.path.join(d, "a.json.tmp")
        for p in (old, young, foreign):
            with open(p, "w") as fh:
                fh.write("partial")
        os.utime(old, (time.time() - 7200, time.time() - 7200))
        link = os.path.join(d, "b.fsio-000000000000.tmp")
        os.symlink(foreign, link)
        os.utime(link, (0, 0), follow_symlinks=False)

        self.assertEqual(fsio.clean_temp(d), [old])
        self.assertTrue(os.path.exists(young) and os.path.exists(foreign))
        self.assertTrue(os.path.islink(link))
        self.assertEqual(fsio.clean_temp(d, min_age_seconds=0), [young])
        self.assertEqual(fsio.clean_temp(os.path.join(d, "missing")), [])


class SingleWriterTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = os.path.join(self.dir, "store.json")

    def test_second_writer_is_refused(self):
        path = self.path
        with fsio.single_writer(path):
            with self.assertRaises(fsio.SingleWriterBusy):
                with fsio.single_writer(path):
                    pass
        with fsio.single_writer(path):
            pass

    def test_busy_error_names_holder_pid_and_file_is_emptied_after(self):
        with fsio.single_writer(self.path):
            with open(self.path + ".lock") as fh:
                self.assertEqual(fh.read(), f"PID {os.getpid()}\n")
            with self.assertRaises(fsio.SingleWriterBusy) as ctx:
                with fsio.single_writer(self.path):
                    pass
            self.assertIn(f"PID {os.getpid()}", str(ctx.exception))
        self.assertTrue(os.path.exists(self.path + ".lock"))
        self.assertEqual(os.path.getsize(self.path + ".lock"), 0)

    def test_symlinked_lock_is_refused_and_target_untouched(self):
        target = os.path.join(self.dir, "precious")
        with open(target, "w") as fh:
            fh.write("keep me")
        os.symlink(target, self.path + ".lock")
        with self.assertRaises(fsio.LockFileUnsafe):
            with fsio.single_writer(self.path):
                pass
        with open(target) as fh:
            self.assertEqual(fh.read(), "keep me")

    def test_hard_linked_lock_is_refused(self):
        target = os.path.join(self.dir, "precious")
        with open(target, "w") as fh:
            fh.write("")
        os.link(target, self.path + ".lock")
        with self.assertRaises(fsio.LockFileUnsafe):
            with fsio.single_writer(self.path):
                pass

    def test_lock_with_foreign_content_is_refused_and_kept(self):
        with open(self.path + ".lock", "w") as fh:
            fh.write("not a lock\n")
        with self.assertRaises(fsio.LockFileUnsafe):
            with fsio.single_writer(self.path):
                pass
        with open(self.path + ".lock") as fh:
            self.assertEqual(fh.read(), "not a lock\n")

    def test_stale_pid_from_a_crashed_holder_is_taken_over(self):
        with open(self.path + ".lock", "w") as fh:
            fh.write("PID 1\n")
        with fsio.single_writer(self.path):
            with open(self.path + ".lock") as fh:
                self.assertEqual(fh.read(), f"PID {os.getpid()}\n")


if __name__ == "__main__":
    unittest.main()
