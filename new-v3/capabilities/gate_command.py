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
    check_registration_tree(root, *, read_text=None) -> [Finding]

    ``entries`` maps a source label to a command string.  A Finding carries the
    label, the reason, and the command.  The tree form walks registration files
    under one explicit root and pulls command strings out of JSON.

Deliberately not
    Executes nothing.  Does not resolve an interpreter on this machine -- the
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
import re
import shlex
from pathlib import Path
from typing import Callable, Iterable, List, Mapping, NamedTuple, Optional, Sequence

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


class Finding(NamedTuple):
    label: str
    reason: str
    command: str


def _check_one(label: str, command: str) -> List[Finding]:
    found: List[Finding] = []
    text = command or ""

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
    """Lint a mapping of label -> command string."""
    found: List[Finding] = []
    for label in sorted(entries):
        found.extend(_check_one(label, entries[label]))
    return found


def _harvest(node: object, path: str, into: List) -> None:
    if isinstance(node, Mapping):
        for key, value in node.items():
            if key in COMMAND_KEYS and isinstance(value, str):
                into.append(("%s.%s" % (path, key) if path else key, value))
            else:
                _harvest(value, "%s.%s" % (path, key) if path else str(key), into)
    elif isinstance(node, (list, tuple)):
        for index, value in enumerate(node):
            _harvest(value, "%s[%d]" % (path, index), into)


def harvest_commands(text: str, *, source: str) -> List:
    """Pull (label, command) pairs out of one registration document."""
    try:
        document = json.loads(text)
    except ValueError:
        return []
    into: List = []
    _harvest(document, "", into)
    return [("%s:%s" % (source, label), command) for label, command in into]


def check_registration_tree(
    root: Path,
    *,
    read_text: Optional[Callable[[Path], str]] = None,
    suffixes: Sequence[str] = REGISTRATION_SUFFIXES,
) -> List[Finding]:
    """Lint every registration file under one explicit root.

    ``root`` is required and never defaulted: a linter that guesses its own scope
    reports on a tree the caller did not mean.
    """
    reader = read_text or (lambda path: path.read_text(encoding="utf-8"))
    found: List[Finding] = []
    for path in sorted(Path(root).rglob("*")):
        if not path.is_file() or path.suffix not in suffixes:
            continue
        try:
            text = reader(path)
        except OSError:
            continue
        for label, command in harvest_commands(text, source=str(path)):
            found.extend(_check_one(label, command))
    return found


def assert_live(entries: Mapping[str, str]) -> None:
    """Raise if any registered command can fail to deliver its gate."""
    found = check_commands(entries)
    if found:
        lines = "\n".join("  %s: %s" % (f.label, f.reason) for f in found)
        raise ValueError("registered gates that may not run:\n%s" % lines)
