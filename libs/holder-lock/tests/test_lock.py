"""holder_lock.lock: the tests that lived in llm-audit, plus the check that no module keeps a copy."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _libpath  # noqa: F401
from holder_lock.lock import HolderLock

KIT = next(p for p in Path(__file__).resolve().parents if (p / "registry.json").is_file())
MODULES = json.loads((KIT / "registry.json").read_text(encoding="utf-8"))["modules"]


class LockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "x.lock"

    def tearDown(self):
        self.tmp.cleanup()

    def plant(self, pid, host=None, token="other-token", age=0):
        self.path.write_text(json.dumps({"pid": pid, "host": host or socket.gethostname(), "token": token}))
        if age:
            t = self.path.stat().st_mtime - age
            os.utime(self.path, (t, t))

    def test_old_lock_of_live_process_is_not_stolen(self):
        self.plant(os.getpid(), age=61)
        with self.assertRaises(TimeoutError):
            with HolderLock(self.path, timeout=0.2):
                pass
        self.assertTrue(self.path.exists())

    def test_lock_of_other_host_is_not_broken(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        self.plant(proc.pid, host="some-other-host", age=61)
        with self.assertRaises(TimeoutError):
            with HolderLock(self.path, timeout=0.2):
                pass

    def test_lock_of_dead_process_is_broken(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        self.plant(proc.pid)
        with HolderLock(self.path, timeout=1.0):
            self.assertEqual(json.loads(self.path.read_text())["pid"], os.getpid())
        self.assertFalse(self.path.exists())

    def test_release_does_not_remove_another_holders_lock(self):
        with HolderLock(self.path):
            self.plant(os.getpid(), token="someone-else")
        self.assertTrue(self.path.exists())
        self.assertEqual(json.loads(self.path.read_text())["token"], "someone-else")

    def test_single_writer_reacquires_after_release(self):
        for _ in range(3):
            with HolderLock(self.path, timeout=0.5):
                self.assertTrue(self.path.exists())
            self.assertFalse(self.path.exists())

    def test_empty_lock_is_held_until_grace_then_broken(self):
        self.path.write_text("")
        with self.assertRaises(TimeoutError):          # fresh and unreadable: a writer may be mid-create
            with HolderLock(self.path, timeout=0.2):
                pass
        t = self.path.stat().st_mtime - 60
        os.utime(self.path, (t, t))
        with HolderLock(self.path, timeout=1.0):
            pass

    def test_unparseable_lock_is_broken_after_grace(self):
        self.path.write_text("{not json")
        t = self.path.stat().st_mtime - 60
        os.utime(self.path, (t, t))
        with HolderLock(self.path, timeout=1.0):
            pass

    def test_break_aborts_if_lock_was_replaced_since_observed(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        self.plant(proc.pid)
        b = HolderLock(self.path, timeout=0.2)
        observed = b._observe()
        self.assertIsNotNone(observed)
        a = HolderLock(self.path, timeout=0.2)
        a.__enter__()                          # A breaks the dead holder and takes the lock
        self.assertFalse(b._break(observed))   # B must not delete A's live lock
        self.assertEqual(json.loads(self.path.read_text())["token"], a.token)
        with self.assertRaises(TimeoutError):
            with b:
                pass
        a.__exit__(None, None, None)

    def test_young_guard_is_not_broken(self):
        guard = self.path.with_name(self.path.name + ".break")
        guard.write_text("other-breaker")
        t = guard.stat().st_mtime - 30            # older than GRACE, younger than GUARD_GRACE
        os.utime(guard, (t, t))
        self.plant(self._dead_pid())
        b = HolderLock(self.path, timeout=0.1)
        self.assertFalse(b._break(b._observe()))
        self.assertTrue(guard.exists())
        self.assertEqual(guard.read_text(), "other-breaker")

    def test_abandoned_guard_is_broken_after_guard_grace(self):
        guard = self.path.with_name(self.path.name + ".break")
        guard.write_text("dead-breaker")
        t = guard.stat().st_mtime - 120
        os.utime(guard, (t, t))
        self.plant(self._dead_pid())
        with HolderLock(self.path, timeout=1.0):
            pass

    def test_breaker_does_not_remove_another_breakers_guard(self):
        guard = self.path.with_name(self.path.name + ".break")
        self.plant(self._dead_pid())
        b = HolderLock(self.path, timeout=0.1)
        observed = b._observe()
        real = b._observe

        def stalled():
            guard.write_text("successor-token")   # guard was reclaimed while B stalled
            return real()
        b._observe = stalled
        b._break(observed)
        self.assertTrue(guard.exists())
        self.assertEqual(guard.read_text(), "successor-token")

    def _dead_pid(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        return proc.pid

    def test_windows_dispatch_uses_helper_not_os_kill(self):
        # Cannot run Windows here: only the dispatch is checked, with os.name and the helper stubbed.
        import unittest.mock as mock
        calls = []
        with mock.patch.object(os, "name", "nt"), \
                mock.patch.object(HolderLock, "_pid_alive_windows", staticmethod(lambda p: calls.append(p) or False)), \
                mock.patch.object(os, "kill", side_effect=AssertionError("os.kill used on nt")):
            self.assertFalse(HolderLock._pid_alive(4242))
        self.assertEqual(calls, [4242])

    def test_posix_pid_alive(self):
        self.assertTrue(HolderLock._pid_alive(os.getpid()))
        self.assertFalse(HolderLock._pid_alive(self._dead_pid()))
        self.assertTrue(HolderLock._pid_alive(0))

    def test_timeout_message_names_holder(self):
        self.plant(os.getpid())
        with self.assertRaises(TimeoutError) as cm:
            with HolderLock(self.path, timeout=0.1):
                pass
        self.assertIn(f"pid {os.getpid()}", str(cm.exception))

    def test_failed_write_removes_lock_file(self):
        real = os.write
        os.write = lambda fd, data: (_ for _ in ()).throw(OSError("disk full"))
        try:
            with self.assertRaises(OSError):
                HolderLock(self.path).__enter__()
        finally:
            os.write = real
        self.assertFalse(self.path.exists())


class OneOwner(unittest.TestCase):
    def test_one_copy_only(self):
        copies = [p for m in MODULES.values() for p in (KIT / m["path"]).rglob("_holderlock.py")]
        self.assertEqual(copies, [])


if __name__ == "__main__":
    unittest.main()
