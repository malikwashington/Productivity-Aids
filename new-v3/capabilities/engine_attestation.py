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

    ``event_lines`` is an iterable of JSON-per-line records.  Exit code 0 means
    proven, 1 means a finding, 2 means there was no usable metadata at all.  The
    first ``init`` record wins and the last ``result`` record wins, so a truncated
    or garbage tail cannot mask a good init record, and an undecodable line is
    skipped rather than fatal.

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
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple

PROVEN = 0
FINDING = 1
NO_METADATA = 2

INIT = "init"
RESULT = "result"


def _records(event_lines: Iterable[str]) -> Tuple[Optional[Mapping], Optional[Mapping]]:
    """Return (first init, last result).  Undecodable lines are skipped, not fatal."""
    init: Optional[Mapping] = None
    result: Optional[Mapping] = None
    for raw in event_lines:
        line = (raw or "").strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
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
    for entry in init.get("plugins") or ():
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
    init, result = _records(event_lines)
    if init is None:
        return NO_METADATA, [
            "no init record: the run never recorded starting, so nothing about it "
            "is attested -- this is not a clean run"
        ]

    problems: List[str] = []

    loaded = _loaded_plugin_names(init)
    for name in want_plugins:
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

    if want_model is not None:
        if not served:
            problems.append(
                "engine not reported -- unverified, which is a finding and not a pass"
            )
        elif want_model != served and not str(served).startswith(str(want_model)):
            problems.append(
                "engine differs: asked for %s, records say %s" % (want_model, served)
            )

    if isinstance(result, Mapping) and result.get("is_error"):
        problems.append(
            "the run self-reported an error; its output is not a clean result"
        )

    return (FINDING if problems else PROVEN), problems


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
