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
from typing import Mapping, Optional, Sequence, Tuple

ALLOW = "allow"
ASK = "ask"
DENY = "deny"

_RANK = {ALLOW: 0, ASK: 1, DENY: 2}

READ = "read"
WRITE = "write"
IRREVERSIBLE = "irreversible"

SEGMENT = re.compile(r"\s*(?:\|\||&&|;|\||\n)\s*")

# Any way of moving the real payload out of the text this guard can read.
INDIRECTION = re.compile(
    r"(?:^|\s)(?:-f|--file|-c|--command|--from-file)(?:\s|=)|<<|<\(|\$\(|`"
)


def _verdict_is_worse(candidate: str, current: str) -> bool:
    return _RANK[candidate] > _RANK[current]


def adjudicate(
    command: str,
    effects: Mapping[str, str],
    *,
    inspectors: Sequence[str] = (),
    modes: Optional[Mapping[str, Mapping[str, int]]] = None,
) -> Tuple[str, str]:
    """Return ``(verdict, reason)`` for one command string.

    An empty or effect-free command is ``allow``.  Anything the guard cannot read
    is ``deny``.
    """
    modes = modes or {}
    inspector_set = frozenset(inspectors)
    verdict, reason = ALLOW, "no effectful artifact named"

    for raw in SEGMENT.split(command or ""):
        segment = raw.strip()
        if not segment:
            continue

        try:
            words = shlex.split(segment)
        except ValueError:
            return DENY, "unparseable segment; a gate must refuse what it cannot read"
        if not words:
            continue

        head = os.path.basename(words[0])
        if head in inspector_set:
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

    return verdict, reason
