"""Capability: assemble a shell command from request data without ever letting a request value be
read as shell syntax.

Design problem:
    A service that drives another machine -- submit a job, cancel it, tail a log -- builds a command
    from values an outsider influenced: a name, a path, an image reference, an identifier. Every
    mitigation short of the full set below has a documented bypass.

    - **Escaping.** Quoting a value correctly stops it breaking out of its quotes, and that is all.
      It does nothing about a value that is syntactically fine and semantically hostile: `--option`,
      `../../etc/passwd`, a path outside the working tree. Quoting answers "can this break the
      command"; it never answers "is this an acceptable value". Both are needed, in that order:
      allow-list first on shape, then quote.
    - **A blocklist of bad characters.** An endless game whose scoreboard is only visible to the
      attacker. A positive pattern per *kind* of value -- host, user, absolute path, identifier,
      image reference, size -- is finite, reviewable, and says what is allowed rather than guessing
      what is not. Each pattern also rejects `..` explicitly, because a dot is legal in almost every
      identifier shape and traversal is legal in almost none.
    - **Interpolating a script or a blob into the command.** A payload -- a script body, a manifest, a
      credential file -- cannot be quoted the way a scalar can. It goes in a *quoted* heredoc, where
      nothing is expanded; and the builder must refuse outright if the payload contains the heredoc
      delimiter, because that is the one string that ends the quoting early. Choosing a long,
      application-specific delimiter makes an accidental collision vanishingly unlikely and a
      deliberate one detectable.
    - **Checking a precondition locally before a destructive action.** "Look up the job, confirm it is
      ours, then cancel it" done as two round trips is a race: it can stop being ours in between. The
      precondition belongs *inside* the remote script, as one `case` on a value the remote itself just
      read, so the check and the action are one operation on one machine.

    None of this makes the command safe to build by string concatenation elsewhere. The point of
    putting it in one module is that there is then exactly one place where a value can reach a shell,
    and it is the place with the allow-list in it.

Shape:
    Rejected                                            -- carries .kind
    Patterns(mapping)                                   -- kind -> anchored regex
      .check(kind, value) -> str                        (allow-list, then returns the value)
      .quote(kind, value) -> str                        (allow-list, then shell-quotes)
    heredoc(delimiter, payload) -> str                  (quoted; refuses a payload containing it)
    guarded(prefix_test, action, otherwise_exit=3) -> str

Deliberately not:
    - It does not execute anything, open a connection, or know a transport. Handing the script to ssh,
      a session, or a subprocess is the caller's; this builds text.
    - It does not supply the patterns. What a valid host or path looks like is the caller's policy and
      differs per estate; a built-in set would be either too loose to help or too tight to use.
    - It does not sanitise. A value that does not match is refused, never trimmed, stripped or
      corrected into something that does -- a repaired value is a value nobody reviewed.
    - It does not decide the shell. The output targets POSIX `sh`/`bash`; `shlex.quote` is wrong for
      `cmd.exe` and PowerShell, and pretending otherwise would be worse than not covering them.

Evidence:
    Failure class 6 (trusting a channel that does not carry the guarantee). Drawn from a console that
    drives a batch scheduler over SSH, where "every value that reaches the remote shell is allow-listed
    first and then shlex-quoted", script bodies and credential blobs travel in quoted heredocs, the
    builder refuses a payload containing the delimiter, and cancel re-reads the job's name on the far
    side and refuses unless it carries the application's prefix -- so a race cannot cancel someone
    else's job.
"""
from __future__ import annotations

import re
import shlex
from typing import Any, Mapping

__all__ = ["Rejected", "Patterns", "heredoc", "guarded"]


class Rejected(ValueError):
    """A value did not match the allow-list for its kind.

    `.kind` is carried so a caller can report which input was wrong without echoing the value, which
    may be hostile and is certainly untrusted.
    """

    def __init__(self, kind: str, detail: str = "") -> None:
        self.kind = kind
        suffix = f": {detail}" if detail else ""
        super().__init__(f"invalid {kind}{suffix}")


class Patterns:
    """An allow-list of value shapes, one anchored pattern per kind.

    Patterns are matched with `fullmatch`, so an unanchored pattern cannot accidentally match a
    prefix. Every value is additionally refused if it contains `..`, regardless of the pattern: a dot
    is legal in nearly every identifier shape and path traversal is legal in nearly none, so the check
    is cheaper to apply everywhere than to reason about per kind.
    """

    def __init__(self, patterns: Mapping[str, str], *, reject_traversal: bool = True) -> None:
        if not patterns:
            raise ValueError("declare at least one kind; an empty allow-list permits nothing usefully")
        self._patterns = {kind: re.compile(pattern) for kind, pattern in patterns.items()}
        self._reject_traversal = reject_traversal

    def kinds(self) -> list:
        return sorted(self._patterns)

    def check(self, kind: str, value: Any) -> str:
        """Return `value` as a string if it matches the allow-list for `kind`, else raise Rejected.

        Raises KeyError for an undeclared kind rather than passing the value through -- an unknown
        kind means the caller is sending something nobody wrote a rule for, which is exactly when a
        permissive default is most expensive.
        """
        if kind not in self._patterns:
            raise KeyError(
                f"no allow-list declared for {kind!r}; declared kinds: {', '.join(self.kinds())}"
            )
        text = str(value)
        if self._reject_traversal and ".." in text:
            raise Rejected(kind, "contains a path traversal")
        if not self._patterns[kind].fullmatch(text):
            raise Rejected(kind, "does not match the allowed shape")
        return text

    def quote(self, kind: str, value: Any) -> str:
        """Allow-list `value`, then shell-quote it. The only way a scalar should reach a command.

        Both steps, in this order. Quoting without the allow-list permits `--flag`, an absolute path
        to somewhere else, or an empty string; allow-listing without quoting leaves the result
        depending on a pattern being airtight, which is a worse thing to depend on than `shlex`.
        """
        return shlex.quote(self.check(kind, value))


def heredoc(delimiter: str, payload: str) -> str:
    """A quoted heredoc carrying `payload`, with a trailing newline.

    The delimiter is single-quoted in the output, so nothing inside the payload is expanded -- no
    `$VAR`, no backticks, no `$(...)`. That is what makes it safe to carry a script body or a
    credential blob that could never be quoted as a scalar.

    Raises Rejected when the payload contains the delimiter anywhere, since that string would end the
    heredoc early and spill the remainder into the command. Use a long, application-specific
    delimiter (`MYAPP_SCRIPT_EOF`, not `EOF`): a collision then cannot happen by accident, and one
    that happens on purpose is caught here.
    """
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", delimiter):
        raise Rejected(
            "heredoc delimiter",
            "must be an identifier; a delimiter with punctuation may not terminate the heredoc",
        )
    if delimiter in payload:
        raise Rejected(
            "heredoc payload",
            "contains the heredoc delimiter, which would end the quoting early",
        )
    body = payload.rstrip("\n")
    return f"<<'{delimiter}'\n{body}\n{delimiter}\n"


def guarded(prefix_test: str, action: str, *, otherwise_exit: int = 3, message: str = "refused") -> str:
    """A remote fragment that performs `action` only if a value the remote just read matches.

    `prefix_test` is the shell `case` pattern the remote-read value must match -- typically an
    application prefix such as `myapp-*`. `action` is the command to run when it does.

    The point is that both halves run on the far side, in one script, against a value read there. The
    same logic split into "query, decide locally, then act" is a time-of-check-to-time-of-use race:
    the object can stop being yours between the two round trips, and the second one then acts on
    something that is not.

    The fragment expects the value in the shell variable `name`; assign it from the remote lookup
    immediately before. `otherwise_exit` is the status for a refusal -- distinct from 0 and from 1, so
    a caller can tell "refused because it is not ours" from "the command failed".
    """
    if otherwise_exit in (0, 1):
        raise ValueError(
            f"otherwise_exit must not be {otherwise_exit}: a refusal has to be distinguishable from "
            "success and from an ordinary failure"
        )
    return (
        f'case "$name" in {prefix_test}) {action} ;; '
        f'*) echo {shlex.quote(message)} >&2; exit {otherwise_exit} ;; esac\n'
    )
