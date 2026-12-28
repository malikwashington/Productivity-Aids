"""Prove a run was served by the engine that was asked for, from the runner's own records.

Capability
    Read the machine-emitted event stream a runner produces and decide whether the
    run was served by the requested engine, plugins and configuration.  Returns an
    exit code where absent metadata is its own code, never a pass.

Design problem
    You need to know that the transcript you are reading came from the engine,
    version, plugins and configuration you asked for.  The tempting check -- ask the
    engine to describe itself and grade the reply -- fails two ways that are both
    invisible in the result:

      * the engine may refuse the probe as suspicious, and a refusal grades the
        same as a wrong answer, so the check cannot tell "wrong engine" from
        "engine declined to say";
      * a reply that *denies* carrying the sentinel contains the sentinel, so a
        substring test on the reply passes on the one answer that disproves it.

    So the reply is not evidence.  The only evidence is what the runner itself
    recorded about the run while serving it.

Shape
    audit_engine(event_lines, *, want_plugins=(), want_command=None,
                 want_model=None) -> (exit_code, problems)
    verdict(exit_code, problems) -> PASS | INCONCLUSIVE | FAIL

    ``event_lines`` is an iterable of JSON-per-line records, read once and never
    held.  Exit code 0 means proven, 1 means a finding, 2 means there was no usable
    metadata at all.  The first ``init`` record wins and the last ``result`` record
    wins, so a truncated or garbage tail cannot mask a good init record, and an
    undecodable line is skipped rather than fatal.

    A stream with an ``init`` record and no ``result`` record gives the finding
    NO_RESULT: a run that never recorded finishing is unverified, not proven
    (b1 D16).  ``verdict`` reads it as INCONCLUSIVE when it is the only finding;
    any other finding is FAIL, and no metadata at all is INCONCLUSIVE.

Deliberately not
    Does not read the model's reply.  Does not call anything, resolve a version,
    or contact the runner.  Does not infer the served engine from the requested
    one -- backfilling the response's engine from the request is the exact defect
    this exists to catch, because then a replayed or mocked run can never
    disagree with the engine that was asked for.  Does not return 0 when the
    metadata is missing.

Evidence
    Failure class 3 (evidence that does not describe what shipped) and class 5
    (asserting more than you know).  Observed where a client populated the
    response's engine field from the request object, so every run attested to the
    engine it had requested regardless of what served it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from _kitpath import resolve  # noqa: E402

_GROUND_RULES = str(resolve("ground-rules", start=HERE))
if _GROUND_RULES not in sys.path:
    # Appended, not first: ground-rules has a `tests` package, and a consumer with its own must keep it.
    sys.path.append(_GROUND_RULES)

from ground_rules.errors import InputError, LoneString
from ground_rules.require import require_names, require_sequence_not_str
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

__all__ = ["PROVEN", "FINDING", "NO_METADATA", "INIT", "RESULT", "NO_RESULT", "STATES", "VERDICT_OF",
           "audit_engine", "served_engine", "verdict"]

PROVEN = 0
FINDING = 1
NO_METADATA = 2

INIT = "init"
RESULT = "result"

# Every problem that is the missing result record starts with this code.
NO_RESULT = "no-result"

# The exit codes are the states; INIT and RESULT name record types.
STATES = (PROVEN, FINDING, NO_METADATA)
VERDICT_OF = {PROVEN: PASS, FINDING: FAIL, NO_METADATA: INCONCLUSIVE}


def _records(event_lines: Iterable[str]) -> Tuple[Optional[Mapping], Optional[Mapping]]:
    """Return (first init, last result).  Undecodable lines are skipped, not fatal."""
    if isinstance(event_lines, (str, bytes, bytearray)):
        raise LoneString("event_lines must be an iterable of lines, not a lone %s" % type(event_lines).__name__)
    if isinstance(event_lines, Mapping) or not hasattr(event_lines, "__iter__"):
        raise InputError("event_lines must be an iterable of lines, not %s" % type(event_lines).__name__)
    init: Optional[Mapping] = None
    result: Optional[Mapping] = None
    for raw in event_lines:
        if raw is not None and not isinstance(raw, str):
            raise InputError("an event line must be a str, not %s" % type(raw).__name__)
        line = (raw or "").strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            # A truncated tail is normal when a run is killed.  It must not erase
            # a good init record that was written before the kill.
            continue
        if not isinstance(event, Mapping):
            continue
        kind = event.get("type")
        if kind == INIT and init is None:
            init = event
        elif kind == RESULT:
            result = event
    return init, result


def _loaded_plugin_names(init: Mapping) -> frozenset:
    names = set()
    listed = init.get("plugins")
    # A malformed value is reported by audit_engine; here it yields no names, so it never crashes.
    for entry in listed if isinstance(listed, (list, tuple)) else ():
        if isinstance(entry, Mapping):
            name = entry.get("name")
        else:
            name = entry
        if isinstance(name, str):
            names.add(name)
    return frozenset(names)


def audit_engine(
    event_lines: Iterable[str],
    *,
    want_plugins: Sequence[str] = (),
    want_command: Optional[str] = None,
    want_model: Optional[str] = None,
) -> Tuple[int, List[str]]:
    """Audit a run's own records against what was asked for.

    Returns ``(exit_code, problems)``.  ``NO_METADATA`` is returned when there is
    no init record: a run that never recorded starting is unverified, and
    unverified is not clean.
    """
    plugins = require_names(want_plugins, what="want_plugins", allow_empty=True)
    for label, wanted in (("want_command", want_command), ("want_model", want_model)):
        if wanted is not None and (not isinstance(wanted, str) or not wanted.strip()):
            raise InputError("%s must be a non-blank str or None, not %.60r" % (label, wanted))
    init, result = _records(event_lines)
    if init is None:
        return NO_METADATA, [
            "no init record: the run never recorded starting, so nothing about it "
            "is attested -- this is not a clean run"
        ]

    problems: List[str] = []

    if init.get("plugins") is not None and not isinstance(init.get("plugins"), (list, tuple)):
        problems.append(
            "malformed init record: plugins is %s, not a list; what loaded cannot be read"
            % type(init.get("plugins")).__name__
        )

    loaded = _loaded_plugin_names(init)
    for name in plugins:
        if name not in loaded:
            problems.append(
                "plugin not loaded: %s -- a run without its guidance is not the run asked for"
                % name
            )

    if want_command is not None:
        commands = init.get("commands")
        available = tuple(commands) if isinstance(commands, (list, tuple)) else ()
        if want_command not in available:
            problems.append(
                "command did not resolve: %s -- an unguided run is not the run asked for"
                % want_command
            )

    served = None
    if isinstance(result, Mapping):
        served = result.get("billed_model")
    if not served:
        served = init.get("model")

    if result is None:
        problems.append(
            "%s: no result record; the run never recorded finishing, so it is unverified -- "
            "a finding, not a pass" % NO_RESULT
        )

    if want_model is not None:
        if not served:
            problems.append(
                "engine not reported -- unverified, which is a finding and not a pass"
            )
        elif not _same_engine(want_model, str(served)):
            problems.append(
                "engine differs: asked for %s, records say %s" % (want_model, served)
            )

    if isinstance(result, Mapping) and result.get("is_error"):
        problems.append(
            "the run self-reported an error; its output is not a clean result"
        )

    return (FINDING if problems else PROVEN), problems


def _same_engine(wanted: str, served: str) -> bool:
    """The served name is the wanted one, or the wanted one followed by one of ``- @ : . _ [``.

    That admits a dated or tagged form (``name-20260501``, ``name@20250929``, ``name:0613``,
    ``name.1:8b``, ``name_2025``, ``name[1m]``). A bare prefix would match a different engine
    (``engine-a`` against ``engine-ab``), so any other next character is a different engine.
    """
    return served == wanted or (served.startswith(wanted) and served[len(wanted)] in "-@:._[")


def verdict(exit_code: int, problems: Sequence[str]) -> str:
    """PASS when proven; INCONCLUSIVE when there was no metadata or the only finding is NO_RESULT;
    FAIL for any other finding. An exit code that is not one of the three is InputError."""
    if isinstance(exit_code, bool) or not isinstance(exit_code, int) or exit_code not in VERDICT_OF:
        raise InputError("exit_code must be one of %s, not %.40r" % (", ".join(map(str, STATES)), exit_code))
    found = require_sequence_not_str(problems, what="problems")
    if exit_code == FINDING and found and all(str(p).startswith(NO_RESULT + ":") for p in found):
        return INCONCLUSIVE
    return VERDICT_OF[exit_code]


def served_engine(event_lines: Iterable[str]) -> Optional[str]:
    """Report what the records say served the run, or None if they do not say.

    None is the honest answer for "the records do not carry it" and must not be
    replaced with the requested engine by any caller.
    """
    init, result = _records(event_lines)
    if isinstance(result, Mapping) and result.get("billed_model"):
        return str(result["billed_model"])
    if isinstance(init, Mapping) and init.get("model"):
        return str(init["model"])
    return None
