"""rotate_common.py - shared plumbing for the vendor rotation scripts in aws/, azure/, gcp/.

Answers "how do the rotation scripts call a cloud CLI without leaking the new secret?":
  - argv is always a list (shell=False); nothing is string-concatenated into a shell command.
  - A secret value never goes into argv (visible in the process list) and is never printed. It
    travels CLI -> captured stdout -> a 0600 temp file -> the secret store's --file style flag,
    and the temp file is overwritten and deleted in a finally block.
  - The runner is injectable, so tests replace it and no cloud is ever touched.
  - Preview is the default: read-only "list" calls run, every state-changing call is only
    printed. --apply is required to act.
Not an entry point; imported by the vendor scripts.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager


class CliError(Exception):
    """A CLI call failed or returned something unusable (exit 1)."""


class UsageError(Exception):
    """Bad arguments or a missing CLI (exit 2)."""


class Result:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = ""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


class SubprocessRunner:
    """Runs argv lists with shell=False. Resolves aws/az/gcloud shims (.cmd on Windows) via PATH."""

    def __call__(self, argv, secret_output: bool = False) -> Result:
        exe = shutil.which(argv[0])
        if not exe:
            raise UsageError(f"'{argv[0]}' is not on PATH")
        proc = subprocess.run([exe] + list(argv[1:]), capture_output=True, text=True, shell=False)
        return Result(proc.returncode, proc.stdout, proc.stderr)


def show(argv) -> str:
    """Printable form of an argv list. Safe because argv never carries a secret value."""
    return " ".join(a if a and " " not in a else f'"{a}"' for a in argv)


class Session:
    """One rotation run: decides whether a call executes, prints what happens, never prints secrets."""

    def __init__(self, runner=None, apply: bool = False, out=print):
        self.runner = runner or SubprocessRunner()
        self.apply = apply
        self.out = out
        self.planned = []

    def read(self, argv) -> str:
        """A read-only call: runs in preview and apply mode."""
        res = self.runner(argv)
        if res.returncode != 0:
            raise CliError(f"{argv[0]} failed ({res.returncode}): {show(argv)}\n{_tail(res.stderr)}")
        return res.stdout

    def change(self, argv, secret_output: bool = False):
        """A state-changing call: printed in preview, executed only with --apply.

        With secret_output=True the stdout is returned to the caller but never printed or logged,
        and stderr is not echoed either (some CLIs repeat the value in error text)."""
        self.planned.append(list(argv))
        if not self.apply:
            self.out(f"  PREVIEW  {show(argv)}")
            return None
        self.out(f"  APPLY    {show(argv)}")
        res = self.runner(argv, secret_output=secret_output)
        if res.returncode != 0:
            detail = "(stderr suppressed: call returns secret material)" if secret_output else _tail(res.stderr)
            raise CliError(f"{argv[0]} failed ({res.returncode}): {show(argv)}\n{detail}")
        return res.stdout


def _tail(text: str, n: int = 5) -> str:
    return "\n".join((text or "").strip().splitlines()[-n:])


@contextmanager
def secret_tempdir():
    """A private temp directory whose files are overwritten and removed on exit, success or not."""
    path = tempfile.mkdtemp(prefix="rot-")
    try:
        os.chmod(path, 0o700)
        yield path
    finally:
        for name in os.listdir(path):
            full = os.path.join(path, name)
            try:
                size = os.path.getsize(full)
                with open(full, "r+b") as fh:
                    fh.write(b"\0" * size)
                    fh.flush()
                    os.fsync(fh.fileno())
            except OSError:
                pass
            try:
                os.remove(full)
            except OSError:
                pass
        shutil.rmtree(path, ignore_errors=True)


def write_secret_file(directory: str, name: str, value: str) -> str:
    """Write value to a 0600 file and return its path. The value is never logged."""
    full = os.path.join(directory, name)
    fd = os.open(full, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
        fh.write(value)
    return full


def banner(out, kind: str, federation: str, apply: bool):
    out(f"== {kind} rotation ({'APPLY' if apply else 'PREVIEW - nothing will change; add --apply to act'})")
    out(f"   Prefer federation over long-lived keys: {federation}")
