"""Lint the command strings that register a gate, so a dead gate is visible.

Capability
    Inspect the command string by which a gate (hook, pre-commit step, CI guard)
    is registered and report the ways that string can make the gate silently not
    run.  Nothing is executed.

Design problem
    A gate is often registered as a *string* handed to a shell.  A string can be
    wrong in ways that produce no error and no gate:

      * an interpolated path left unquoted, so a root containing a space is split
        into two words and the interpreter is handed a file that does not exist;
      * a bare interpreter name, which resolves against whatever PATH the host
        provides -- possibly to a launcher stub that exits 0;
      * a fallback chain ending in ``|| true`` or ``|| exit 0``, which converts
        every failure, including "the gate crashed", into a pass;
      * unbalanced quoting, which the shell resolves in a way nobody intended.

    Each of these registers successfully.  The run looks green because the gate
    never spoke.

Shape
    check_commands(entries) -> [Finding]
    check_registration_tree(root, *, read_text=None) -> Report
    assert_live(entries) -> None

    ``entries`` maps a source label to a command string, and may not be empty.  A
    Finding carries the label, the reason, the command and a kind.  The tree form
    walks registration files under one explicit root and pulls command strings
    out of JSON.  A file or directory it cannot read, and a file that is not JSON,
    is a finding of its own (b1 D25), never a skip.  Its Report counts the
    commands it checked and gives a verdict: FAIL for a command that may not
    deliver its gate, UNREADABLE for a file it could not read, and INCONCLUSIVE
    when it found no command at all, so a root that holds nothing is not clean.

Deliberately not
    Executes nothing.  Does not read a command given as a list.  Does not resolve an interpreter on this machine -- the
    machine that lints is not the machine that runs, so a PATH lookup here proves
    nothing there.  Does not judge what the gate does, only whether the string
    can deliver it.  Does not rewrite the command.

Evidence
    Failure class 2 (a bound that does not bind) and class 1 (silent success).
    Every pattern here was observed registering cleanly and gating nothing: the
    tolerant tail in particular turns a gate into a comment.
"""

from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path
from typing import Callable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from ground_rules.errors import EmptyInput, InputError, Unsatisfied
from ground_rules.require import require_names
from ground_rules.verdict import FAIL, PASS, UNREADABLE, from_counts

from ._inputs import require_mapping

__all__ = ["COMMAND", "UNREADABLE_FILE", "MALFORMED_FILE", "VERDICT_OF", "REGISTRATION_SUFFIXES",
           "COMMAND_KEYS", "Finding", "Report", "Malformed", "GateMayNotRun", "check_commands",
           "harvest_commands", "check_registration_tree", "assert_live"]

# A variable expansion immediately followed by a path separator, outside quotes.
# A root that contains a space is split by the shell and the gate is handed a
# path that does not exist.
UNQUOTED_VAR = re.compile(r"""(?<!["'])\$\{?[A-Za-z_][A-Za-z0-9_]*\}?[/\\]""")

# An interpreter invoked by bare name resolves against the host's PATH.
BARE_INTERPRETER = re.compile(
    r"(?:^|[;&|]\s*)(python3?|py|node|ruby|perl|pwsh|bash|sh)\s"
)

# A tail that swallows the exit status of everything before it.
TOLERANT_TAIL = re.compile(r"\|\|\s*(?:exit\s+0|true|:)\s*$")

# A gate whose whole body is a no-op.
NOOP_BODY = re.compile(r"^\s*(?:true|:|exit\s+0|#.*)\s*$")

REGISTRATION_SUFFIXES = (".json",)
COMMAND_KEYS = ("command", "cmd", "run", "script", "exec")

COMMAND = "command"
UNREADABLE_FILE = "unreadable-file"
MALFORMED_FILE = "malformed-file"
VERDICT_OF = {COMMAND: FAIL, UNREADABLE_FILE: UNREADABLE, MALFORMED_FILE: UNREADABLE}


class Finding(NamedTuple):
    label: str
    reason: str
    command: str
    kind: str = COMMAND


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    files_read: int
    commands_checked: int

    @property
    def verdict(self) -> str:
        return from_counts(
            checked=self.commands_checked,
            failed=sum(1 for f in self.findings if VERDICT_OF[f.kind] == FAIL),
            unreadable=sum(1 for f in self.findings if VERDICT_OF[f.kind] == UNREADABLE),
        )

    @property
    def ok(self) -> bool:
        return self.verdict == PASS


class Malformed(InputError):
    """A registration document is not JSON."""


class GateMayNotRun(Unsatisfied):
    """A registered command can fail to deliver its gate. `.result` is the findings."""


def _check_one(label: str, command: str) -> List[Finding]:
    found: List[Finding] = []
    text = command

    if not text.strip():
        found.append(Finding(label, "the registration carries an empty command", text))
        return found

    if NOOP_BODY.match(text):
        found.append(
            Finding(label, "the command body is a no-op: the gate registers and does nothing", text)
        )

    try:
        shlex.split(text)
    except ValueError as exc:
        found.append(
            Finding(
                label,
                "unbalanced quoting (%s): the shell will resolve this some way nobody chose" % exc,
                text,
            )
        )

    if UNQUOTED_VAR.search(text):
        found.append(
            Finding(
                label,
                "an interpolated path is unquoted: a root containing a space splits into "
                "two words and the gate is handed a file that does not exist",
                text,
            )
        )

    match = BARE_INTERPRETER.search(text)
    if match:
        found.append(
            Finding(
                label,
                "the interpreter %r is invoked by bare name and resolves against the host's "
                "PATH, which may be a stub that exits 0" % match.group(1),
                text,
            )
        )

    if TOLERANT_TAIL.search(text):
        found.append(
            Finding(
                label,
                "the command ends in a tolerant tail, which converts every failure -- "
                "including the gate crashing -- into a pass",
                text,
            )
        )

    return found


def check_commands(entries: Mapping[str, str]) -> List[Finding]:
    """Lint a mapping of label -> command string. An empty mapping is EmptyInput, not a clean result."""
    require_mapping(entries, what="entries")
    if not entries:
        raise EmptyInput("entries is empty; no command was given to lint")
    found: List[Finding] = []
    for label in sorted(entries, key=str):
        if not isinstance(label, str) or not isinstance(entries[label], str):
            raise InputError("entries maps a label (str) to a command (str); got %r: %r" % (label, entries[label]))
        found.extend(_check_one(label, entries[label]))
    return found


def _harvest(node: object, path: str, into: List) -> None:
    if isinstance(node, Mapping):
        for key, value in node.items():
            if key in COMMAND_KEYS and isinstance(value, str):
                into.append(("%s.%s" % (path, key) if path else key, value))
            elif key in COMMAND_KEYS and not isinstance(value, Mapping):
                raise Malformed("the %r at %s is a %s, not a command string; its gates cannot be checked"
                                % (key, path or "the top level", type(value).__name__))
            else:
                _harvest(value, "%s.%s" % (path, key) if path else str(key), into)
    elif isinstance(node, (list, tuple)):
        for index, value in enumerate(node):
            _harvest(value, "%s[%d]" % (path, index), into)


def harvest_commands(text: str, *, source: str) -> List:
    """Pull (label, command) pairs out of one registration document. Text that is not JSON raises
    `Malformed`: a registration nobody could read yields no commands, which must not look like none."""
    if not isinstance(text, str):
        raise InputError("text must be a str, not %s" % type(text).__name__)
    try:
        document = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise Malformed("%s is not JSON: %s" % (source, exc)) from exc
    into: List = []
    _harvest(document, "", into)
    return [("%s:%s" % (source, label), command) for label, command in into]


def check_registration_tree(
    root: Path,
    *,
    read_text: Optional[Callable[[Path], str]] = None,
    suffixes: Sequence[str] = REGISTRATION_SUFFIXES,
) -> Report:
    """Lint every registration file under one explicit root.

    ``root`` is required and never defaulted: a linter that guesses its own scope reports on a tree the
    caller did not mean. A root that is not a directory is InputError. Labels are relative to the root.
    """
    try:
        base = Path(root)
    except TypeError as exc:
        raise InputError("root must be a path, not %s" % type(root).__name__) from exc
    if not base.is_dir():
        raise InputError("root %s is not a directory" % base.name)
    wanted = tuple(require_names(suffixes, what="suffixes"))
    reader = read_text or (lambda path: path.read_text(encoding="utf-8"))
    found: List[Finding] = []
    files = 0
    commands = 0

    def label_of(path: Path) -> str:
        return path.relative_to(base).as_posix() or "."

    def unreadable_directory(error: OSError) -> None:
        found.append(Finding(label_of(Path(error.filename or base)),
                             "the directory could not be listed (%s): registrations under it were not checked"
                             % (error.strerror or error), "", UNREADABLE_FILE))

    paths = []
    for folder, names, filenames in os.walk(str(base), onerror=unreadable_directory):
        names.sort()
        paths.extend(Path(folder) / name for name in filenames)
    for path in sorted(paths):
        if path.suffix not in wanted:
            continue
        label = label_of(path)
        if not path.is_file():
            # A link whose target is gone: the registration exists and cannot be read.
            found.append(Finding(label, "the registration file is not a readable file (a dangling link?): "
                                 "its gates were not checked", "", UNREADABLE_FILE))
            continue
        try:
            text = reader(path)
        except (OSError, ValueError) as exc:
            found.append(Finding(label, "the registration file could not be read (%s): its gates were not checked"
                                 % (getattr(exc, "strerror", None) or exc), "", UNREADABLE_FILE))
            continue
        try:
            pairs = harvest_commands(text, source=label)
        except InputError as exc:
            found.append(Finding(label, "%s: its gates were not checked" % exc, "", MALFORMED_FILE))
            continue
        files += 1
        for pair_label, command in pairs:
            commands += 1
            found.extend(_check_one(pair_label, command))
    return Report(tuple(found), files, commands)


def assert_live(entries: Mapping[str, str]) -> None:
    """Raise `GateMayNotRun` if any registered command can fail to deliver its gate."""
    found = check_commands(entries)
    if found:
        lines = "\n".join("  %s: %s" % (f.label, f.reason) for f in found)
        raise GateMayNotRun("registered gates that may not run:\n%s" % lines, verdict=FAIL, result=tuple(found))
