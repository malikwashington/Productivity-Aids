"""_holderlock.py - a cross-process lock file that is broken only when its holder is provably dead.

Copied byte-for-byte into every module that needs it (llm-audit, llm-client, deploy-evidence); the
copies are checked by the golden-drift group "holder-lock" in _integration/golden-drift.json. Edit
the copy in llm-audit and re-copy it.

    with HolderLock(Path("ledger.jsonl.lock"), timeout=10.0):
        ...   # one process at a time, on this host or a shared filesystem
"""
from __future__ import annotations

import json
import os
import socket
import time
import uuid
from pathlib import Path


class HolderLock:
    """Cross-process lock file holding {"pid", "host", "token"}. Self-contained (os, json, time,
    socket, uuid only) so it can be copied verbatim into sibling modules.

    A held lock is broken only when it names this host and a pid that is no longer alive; age alone
    never breaks it. A lock file that is empty or unparseable (a writer crashed between create and
    write, or is mid-create) is left alone until its mtime is older than GRACE seconds. Release
    removes the file only if it still carries this holder's token.

    Breaking is serialised through <lock>.break, which carries its own token and is released only
    by its owner. Assumption: a breaker never stalls inside the guard for longer than GUARD_GRACE
    (it does one read and one unlink); a guard older than that is presumed abandoned.
    Liveness: os.kill(pid, 0) on POSIX; OpenProcess/GetExitCodeProcess via ctypes on Windows,
    where os.kill would terminate the process."""

    GRACE = 5.0
    GUARD_GRACE = 60.0

    def __init__(self, path: Path, timeout: float = 10.0):
        self.path, self.timeout = Path(path), timeout
        self.token = uuid.uuid4().hex

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except FileNotFoundError:
            raise
        except (OSError, ValueError):
            return None

    def _observe(self):
        """Raw text of the lock file if it is breakable now, else None."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None                       # already gone; the next create attempt will win
        except OSError:
            return None
        try:
            holder = json.loads(raw)
        except ValueError:
            holder = None
        if not isinstance(holder, dict) or not isinstance(holder.get("pid"), int):
            try:
                return raw if time.time() - self.path.stat().st_mtime > self.GRACE else None
            except OSError:
                return None
        if holder.get("host") != socket.gethostname():
            return None
        return None if self._pid_alive(holder["pid"]) else raw

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        if pid <= 0:
            return True                       # never signal a process group; never break on it
        if os.name == "nt":
            return HolderLock._pid_alive_windows(pid)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return True                       # PermissionError: alive, owned by another user
        return True

    @staticmethod
    def _pid_alive_windows(pid: int) -> bool:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() != 87  # 87 = ERROR_INVALID_PARAMETER: no such pid
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code)):
                return True
            return code.value == 259              # STILL_ACTIVE
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))

    def _break(self, observed: str) -> bool:
        """Remove the lock only if it is still exactly the stale file `observed`. Breaking is
        serialised through <lock>.break so a second breaker cannot delete a lock that a first
        breaker's successor has just created."""
        guard = self.path.with_name(self.path.name + ".break")
        gtoken = uuid.uuid4().hex
        try:
            fd = os.open(str(guard), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:                              # a live breaker holds it for microseconds
                if time.time() - guard.stat().st_mtime > self.GUARD_GRACE:
                    guard.unlink()
            except OSError:
                pass
            return False
        try:
            os.write(fd, gtoken.encode("ascii"))
        except OSError:
            pass
        finally:
            os.close(fd)
        try:
            if self._observe() != observed:
                return False                  # replaced or gone since we looked
            try:
                self.path.unlink()
            except OSError:
                return False
            return True
        finally:
            try:
                if guard.read_text(encoding="ascii") == gtoken:
                    guard.unlink()            # only our own guard
            except (OSError, ValueError):
                pass

    def _describe(self) -> str:
        try:
            raw = self.path.read_text(encoding="utf-8")
            age = time.time() - self.path.stat().st_mtime
            h = json.loads(raw)
            return f"held by pid {h.get('pid')} on {h.get('host')} for {age:.0f}s"
        except Exception:
            return "held by an unreadable lock file"

    def __enter__(self):
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                observed = self._observe()
                if observed is not None and self._break(observed):
                    continue
                if time.monotonic() > deadline:
                    raise TimeoutError(f"could not lock {self.path}: {self._describe()}")
                time.sleep(0.02)
                continue
            try:
                os.write(fd, json.dumps({"pid": os.getpid(), "host": socket.gethostname(),
                                         "token": self.token}).encode("utf-8"))
            except BaseException:
                os.close(fd)
                try:
                    self.path.unlink()
                except OSError:
                    pass
                raise
            os.close(fd)
            return self

    def __exit__(self, *exc):
        try:
            holder = self._read()
            if holder is not None and holder.get("token") == self.token:
                self.path.unlink()
        except OSError:
            pass
