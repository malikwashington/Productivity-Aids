"""Adjudicate a command by the effect it can produce, not by a wrapper's name.

Capability
    Decide allow / ask / deny for a shell command string, keyed on the effect the
    executables it names are known to produce.

Design problem
    A guard must decide whether a command may produce an effect.  If it keys on a
    *name* -- a wrapper filename, a tool name, a vendor token somewhere in the
    text -- it is defeated by every other path to the same effect:

      * the same script reached through a different launcher;
      * the same script reached by its absolute path;
      * the payload moved into a file, a heredoc or a command substitution, so
        the text the guard matches on no longer contains the effect at all.

    Keying on the executable's own path closes the first two.  The third cannot
    be closed by text matching at all, so it must be its own deny class rather
    than a silent pass: a guard that cannot read the payload must refuse it.

Shape
    adjudicate(command, effects, *, inspectors=(), modes=None) -> (verdict, reason)

    ``effects`` maps an executable's basename to ``read`` / ``write`` /
    ``irreversible``.  ``inspectors`` are command words that may *name* an
    effectful script without invoking it.  ``modes`` pins an exact argument count
    per subcommand, because an unexpected shape is an unverified shape.  The
    worst verdict across segments wins, and an unparseable segment denies.

    Every command in the text is adjudicated (b1 D15).  The text is cut into
    segments at ``;``, ``&&``, ``||``, ``|``, a newline and a lone ``&`` (a
    background command), outside quotes; the body of ``$( )``, a backtick pair,
    ``<( )`` and ``>( )`` is adjudicated as a command of its own, however deeply it
    nests.  An inspector head is skipped only when its segment has no
    substitution, so ``echo $(deploy.sh)`` is judged by what it runs.  Text that
    does not scan -- an unclosed quote, parenthesis or backtick -- is denied.
    An empty command raises EmptyInput, as does an empty ``effects``: a guard
    that knows no effect allows everything.

Deliberately not
    Does not parse the payload's language.  Does not know which system is being
    written to.  Does not let a disarming flag in one segment apply to another --
    a guard that reads ``--dry-run`` anywhere in a chain and allows the whole
    chain is worse than no guard.  Does not execute or resolve anything.

Evidence
    Failure class 2 (a bound that does not bind).  Observed as a guard whose
    documented matcher was "your tool is named exactly this", which any rename,
    any relative path, and any wrapper walked straight past.
"""

from __future__ import annotations

import os
import re
import shlex
from typing import List, Mapping, Optional, Sequence, Tuple

from ground_rules.errors import EmptyInput, InputError
from ground_rules.require import require_sequence_not_str

from ._inputs import require_mapping

__all__ = ["ALLOW", "ASK", "DENY", "READ", "WRITE", "IRREVERSIBLE", "ACTIONS", "PERMISSIVE", "adjudicate"]

ALLOW = "allow"
ASK = "ask"
DENY = "deny"

ACTIONS = (ALLOW, ASK, DENY)
# Only allow lets the command run unasked.
PERMISSIVE = frozenset({ALLOW})

_RANK = {ALLOW: 0, ASK: 1, DENY: 2}

READ = "read"
WRITE = "write"
IRREVERSIBLE = "irreversible"

# The deepest substitution inside substitution this reads; deeper is refused rather than followed.
MAX_DEPTH = 16

# Any way of moving the real payload out of the text this guard can read.
INDIRECTION = re.compile(
    r"(?:^|\s)(?:-f|--file|-c|--command|--from-file)(?:\s|=)|<<|<\(|\$\(|`"
)
SUBSTITUTION = re.compile(r"\$\(|`|<\(|>\(")

# What stands for a substitution in a segment's words.
SUBSTITUTED = "__substituted__"

UNPARSEABLE = "unparseable segment; a gate must refuse what it cannot read"


class _Unscannable(Exception):
    pass


def _verdict_is_worse(candidate: str, current: str) -> bool:
    return _RANK[candidate] > _RANK[current]


def _enclosed(text: str, start: int) -> Tuple[str, int]:
    """The body of a parenthesised substitution that opens just before `start`, and the index after its
    closing parenthesis. Quotes, escapes and nested parentheses inside it are followed."""
    depth, i, quote = 1, start, None
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    raise _Unscannable()


def _backticked(text: str, start: int) -> Tuple[str, int]:
    i = start
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "`":
            return text[start:i].replace("\\`", "`"), i + 1
        i += 1
    raise _Unscannable()


def _scan(text: str) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Cut `text` into command segments and the bodies of its substitutions. Raises _Unscannable.

    A segment is (raw, masked): the raw text, and the text with each substitution replaced by a
    placeholder word, so the words of a segment are its own and a substitution's commands are not read
    twice. The bodies are adjudicated as commands of their own.
    """
    segments: List[Tuple[str, str]] = []
    bodies: List[str] = []
    raw: List[str] = []
    masked: List[str] = []
    i, quote, n = 0, None, len(text)

    def add(chunk: str, shown: Optional[str] = None) -> None:
        raw.append(chunk)
        masked.append(chunk if shown is None else shown)

    def flush() -> None:
        if "".join(raw).strip():
            segments.append(("".join(raw).strip(), "".join(masked).strip()))
        del raw[:]
        del masked[:]

    while i < n:
        c = text[i]
        if quote == "'":
            add(c)
            if c == "'":
                quote = None
            i += 1
            continue
        if c == "\\":
            add(text[i:i + 2])
            i += 2
            continue
        if c == "`":
            body, end = _backticked(text, i + 1)
            bodies.append(body)
            add(text[i:end], SUBSTITUTED)
            i = end
            continue
        if text.startswith("$(", i) or (not quote and (text.startswith("<(", i) or text.startswith(">(", i))):
            body, end = _enclosed(text, i + 2)
            bodies.append(body)
            add(text[i:end], SUBSTITUTED)
            i = end
            continue
        if quote == '"':
            add(c)
            if c == '"':
                quote = None
            i += 1
            continue
        if c in "'\"":
            quote = c
            add(c)
        elif c in ";\n":
            flush()
        elif c == "|":
            flush()
            i += 2 if text.startswith("||", i) else 1
            continue
        elif c == "&":
            nxt = text[i + 1:i + 2]
            previous = raw[-1][-1:] if raw else ""
            if nxt == "&":
                flush()
                i += 2
                continue
            if previous in ("<", ">") or nxt == ">":
                add(c)  # a redirection such as 2>&1 or &>file, not a background command
            else:
                flush()
        else:
            add(c)
        i += 1
    if quote:
        raise _Unscannable()
    flush()
    return segments, bodies


def adjudicate(
    command: str,
    effects: Mapping[str, str],
    *,
    inspectors: Sequence[str] = (),
    modes: Optional[Mapping[str, Mapping[str, int]]] = None,
) -> Tuple[str, str]:
    """Return ``(verdict, reason)`` for one command string.

    An effect-free command is ``allow``. Anything the guard cannot read is ``deny``. An empty command,
    or an empty ``effects``, raises EmptyInput; a command that is not a str raises InputError.
    """
    if not isinstance(command, str):
        raise InputError("command must be a str, not %s" % type(command).__name__)
    if not command.strip():
        raise EmptyInput("the command is empty; nothing was adjudicated, so nothing may be allowed")
    require_mapping(effects, what="effects")
    if not effects:
        raise EmptyInput("effects is empty; a guard that knows no effect would allow every command")
    if any(not isinstance(name, str) for name in effects):
        raise InputError("effects is keyed by executable name (a str)")
    inspector_set = frozenset(str(item) for item in require_sequence_not_str(inspectors, what="inspectors"))
    if modes is not None:
        require_mapping(modes, what="modes")
    result = _adjudicate(command, effects, inspector_set, modes or {}, 0)
    if result is None:
        raise EmptyInput("the command holds no command: nothing was adjudicated, so nothing may be allowed")
    return result


def _adjudicate(command: str, effects: Mapping[str, str], inspectors: frozenset,
                modes: Mapping[str, Mapping[str, int]], depth: int) -> Optional[Tuple[str, str]]:
    """The verdict over every command in the text, or None when it holds no command at all."""
    if depth > MAX_DEPTH:
        return DENY, "substitutions nest deeper than %d; a gate must refuse what it cannot read" % MAX_DEPTH
    try:
        segments, bodies = _scan(command)
    except _Unscannable:
        return DENY, UNPARSEABLE

    verdict, reason = ALLOW, "no effectful artifact named"
    seen = bool(segments or bodies)

    for segment, masked in segments:
        try:
            words = shlex.split(masked)
        except ValueError:
            return DENY, UNPARSEABLE
        if not words:
            continue

        head = os.path.basename(words[0])
        if head in inspectors and not SUBSTITUTION.search(segment):
            # An inspector may name an effectful path as data without running it.
            continue

        named = [os.path.basename(word) for word in words if os.path.basename(word) in effects]
        if not named:
            continue

        if INDIRECTION.search(segment):
            return DENY, (
                "the payload is indirected (file, inline code, heredoc or substitution); "
                "a text-matching gate cannot see through it"
            )

        for script in named:
            effect = effects[script]

            spec = modes.get(script)
            if spec is not None:
                mode = words[1] if len(words) > 1 else ""
                want = spec.get(mode)
                if want is None:
                    return DENY, "unrecognised mode %r for %s" % (mode, script)
                if len(words) != want:
                    return DENY, "%s %s expects exactly %d words, got %d" % (
                        script,
                        mode,
                        want,
                        len(words),
                    )

            if effect == IRREVERSIBLE:
                return DENY, "%s can produce an irreversible effect" % script
            if effect == WRITE and _verdict_is_worse(ASK, verdict):
                verdict, reason = ASK, "%s can write; approval required" % script
            elif effect not in (READ, WRITE, IRREVERSIBLE):
                return DENY, "%s carries an unknown effect %r; unknown is not safe" % (
                    script,
                    effect,
                )

    for body in bodies:
        inner = _adjudicate(body, effects, inspectors, modes, depth + 1)
        if inner is not None and _verdict_is_worse(inner[0], verdict):
            verdict, reason = inner
            if verdict == DENY:
                return verdict, reason

    return (verdict, reason) if seen else None
