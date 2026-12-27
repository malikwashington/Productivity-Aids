"""Capability: one rule for every temporary thing -- feature flags, waivers, suppressions, known-bad
pins -- so "temporary" can be overdue instead of permanent.

Design problem:
    Everything temporary is temporary in the same way and goes permanent in the same way. A flag added
    for one release, a waiver for one finding, a suppression for one lint rule, a pin to a known-bad
    version pending an upstream fix. Each gets added with good intentions and no mechanism, and three
    things then happen, none of which anything observes:

    - **There is no expiry, so there is no such thing as overdue.** Nothing can report the flag that has
      been "temporary" for two years, because nothing recorded when it stopped being reasonable. An
      expiry is the only field that makes the state expressible.
    - **There is no owner, so nobody is asked.** A list of overdue items with no names attached gets
      triaged into the backlog as a batch and stays there.
    - **The tracking ticket and the thing it tracks close independently.** This is the coupling nobody
      builds. The ticket is resolved -- the upstream fix shipped, the finding was addressed -- and the
      flag, waiver or pin remains, now justified by a closed row. In the other direction, the thing is
      removed and the ticket stays open forever. The first is worse: it reads as governed.

    And one rule that is less obvious and matters at boot rather than in CI. When a temporary thing is
    *retired* -- merged into something else, or made unconditional -- a configuration still setting it is
    a fault, and the severity is asymmetric by satisfiability. Still set *on* is usually already true, so
    it is a warning. Still set *off* cannot be honoured at all, because the behaviour it disables no
    longer has a switch: the operator believes something is disabled that is running. That one is fatal.

Shape:
    Temporary(owner, expires, ticket)
    Finding(kind, key, fatal, detail)
    audit(defined, *, today, configured=None, retired=None, tickets_closed=None, warn_days=14)
        -> list[Finding]
    fatal_only(findings) -> list[Finding]
    verdict(findings, *, checked) -> str     -- FAIL on a fatal finding, INCONCLUSIVE when nothing was checked

    kinds: no-owner, no-expiry, bad-expiry, expired, expiring, ticket-closed-still-present,
           retired-still-set, undefined

Deliberately not:
    - It does not read files or configuration. It takes the declared set and the live set; discovering
      either is per-format and the rule is not.
    - It does not remove, disable or renew anything. A capability that cleaned up would be run by
      whoever wanted the finding gone.
    - It does not decide severity policy beyond the satisfiability asymmetry, which is a fact about
      whether a setting can be honoured rather than a judgement about how much it matters.
    - It does not read a clock. `today` is injected, so a CI run and a test agree about what overdue
      means.

Evidence:
    Failure class 2 (a bound that stops binding). Drawn from a survey finding owner/expiry/expired/
    expiring already implemented in one place and re-implemented independently in another, with neither
    reading the ticket field that the schema allowed, no retirement rule anywhere, and a runtime that
    never consulted `expires` at all -- so flags were served past their own stated expiry.
"""
from __future__ import annotations

import datetime as _dt
import re as _re
from collections.abc import Mapping as _Mapping
from typing import Iterable, List, Mapping, NamedTuple, Optional, Sequence

from ground_rules.errors import InputError
from ground_rules.require import require_count
from ground_rules.verdict import FAIL, PASS, from_counts

# fromisoformat reads far more on 3.11+ (20270101, week dates, ...) than on 3.9, the kit's
# minimum; only these shapes are parsed, so a value means the same on every interpreter.
_ISO_DATE = _re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

__all__ = ["NO_OWNER", "NO_EXPIRY", "BAD_EXPIRY", "EXPIRED", "EXPIRING", "TICKET_CLOSED",
           "RETIRED_STILL_SET", "UNDEFINED", "KINDS", "VERDICT_OF", "Temporary", "Finding", "audit",
           "fatal_only", "verdict"]

NO_OWNER = "no-owner"
NO_EXPIRY = "no-expiry"
BAD_EXPIRY = "bad-expiry"
EXPIRED = "expired"
EXPIRING = "expiring"
TICKET_CLOSED = "ticket-closed-still-present"
RETIRED_STILL_SET = "retired-still-set"
UNDEFINED = "undefined"

KINDS = (
    NO_OWNER,
    NO_EXPIRY,
    BAD_EXPIRY,
    EXPIRED,
    EXPIRING,
    TICKET_CLOSED,
    RETIRED_STILL_SET,
    UNDEFINED,
)

# What each kind comes to at worst. EXPIRING is a warning and passes. RETIRED_STILL_SET is fatal only
# when the setting is off, so `Finding.verdict` (which follows `fatal`) is the exact answer per finding.
VERDICT_OF = {NO_OWNER: FAIL, NO_EXPIRY: FAIL, BAD_EXPIRY: FAIL, EXPIRED: FAIL, EXPIRING: PASS,
              TICKET_CLOSED: FAIL, RETIRED_STILL_SET: FAIL, UNDEFINED: FAIL}


class Temporary(NamedTuple):
    """One declared temporary thing.

    `expires` is an ISO date string rather than a date, because this is usually read from a file and a
    malformed value is itself a finding -- parsing it in the caller would turn that into a crash.
    """

    owner: str = ""
    expires: Optional[str] = None
    ticket: Optional[str] = None


class Finding(NamedTuple):
    """One problem. `fatal` separates "fix it now" from "it is coming up"."""

    kind: str
    key: str
    fatal: bool
    detail: str = ""

    @property
    def verdict(self) -> str:
        return FAIL if self.fatal else PASS

    def describe(self) -> str:
        suffix = f" ({self.detail})" if self.detail else ""
        return f"{'FATAL' if self.fatal else 'warn'} {self.kind}: {self.key}{suffix}"


def audit(
    defined: Mapping[str, Temporary],
    *,
    today: _dt.date,
    configured: Optional[Mapping[str, bool]] = None,
    retired: Optional[Mapping[str, str]] = None,
    tickets_closed: Optional[Mapping[str, bool]] = None,
    warn_days: int = 14,
) -> List[Finding]:
    """Every problem with the declared and configured temporary things, sorted by key.

    `defined` is the declared set. `configured` is what is actually set right now, and `retired` maps a
    retired key to whatever superseded it. `tickets_closed` says whether each cited ticket is closed --
    the reverse coupling that nothing usually checks.

    Findings are returned, never raised, so a caller can print the warnings and fail only on the fatal
    ones. `fatal_only` is there for that.
    """
    if not isinstance(defined, _Mapping):
        raise InputError(f"defined must map key to Temporary, not {type(defined).__name__}")
    if not isinstance(today, _dt.date) or isinstance(today, _dt.datetime):
        raise InputError(f"today must be a date, not {type(today).__name__}")
    for key, spec in defined.items():
        if not isinstance(spec, Temporary):
            raise InputError(f"defined[{key!r}] must be a Temporary, not {type(spec).__name__}")
    warn_days = require_count(warn_days, what="warn_days")
    configured = configured or {}
    retired = retired or {}
    tickets_closed = tickets_closed or {}

    found: List[Finding] = []

    for key in sorted(defined):
        spec = defined[key]

        if not str(spec.owner or "").strip():
            found.append(Finding(NO_OWNER, key, True, "nobody to ask when it comes due"))

        when: Optional[_dt.date] = None
        if spec.expires is None or not str(spec.expires).strip():
            found.append(
                Finding(NO_EXPIRY, key, True, "without one, 'overdue' cannot be expressed at all")
            )
        else:
            try:
                text = str(spec.expires).strip()
                if not _ISO_DATE.fullmatch(text):
                    raise ValueError(text)
                when = _dt.date.fromisoformat(text)
            except ValueError:
                found.append(Finding(BAD_EXPIRY, key, True, f"{spec.expires!r} is not an ISO date"))

        if when is not None:
            if when < today:
                found.append(
                    Finding(EXPIRED, key, True, f"overdue by {(today - when).days} day(s)")
                )
            elif (when - today).days <= warn_days:
                found.append(
                    Finding(EXPIRING, key, False, f"due in {(when - today).days} day(s)")
                )

        if spec.ticket and tickets_closed.get(spec.ticket):
            found.append(
                Finding(
                    TICKET_CLOSED,
                    key,
                    True,
                    f"ticket {spec.ticket} is closed but this remains; it now reads as governed",
                )
            )

    for key in sorted(configured):
        value = configured[key]
        if key in retired:
            # Asymmetric by satisfiability: still-on is usually already true, so it is a warning.
            # Still-off cannot be honoured -- the behaviour it disables has no switch any more -- so the
            # operator believes something is disabled that is running.
            found.append(
                Finding(
                    RETIRED_STILL_SET,
                    key,
                    not value,
                    (
                        f"retired into {retired[key]}; set to {'on' if value else 'off'}, which "
                        + ("is already the behaviour" if value else "cannot be honoured")
                    ),
                )
            )
        elif key not in defined:
            found.append(Finding(UNDEFINED, key, True, "set but never declared"))

    return found


def fatal_only(findings: Iterable[Finding]) -> List[Finding]:
    """Just the fatal findings, for a caller that warns on the rest and exits on these."""
    return [finding for finding in findings if finding.fatal]


def verdict(findings: Sequence[Finding], *, checked: int) -> str:
    """FAIL when any finding is fatal, INCONCLUSIVE when `checked` is zero, else PASS.

    `checked` is how many declared and configured keys `audit` looked at. No findings over nothing
    checked is not a clean audit, so an empty `defined` never passes; warnings alone do pass.
    """
    return from_counts(checked=checked, failed=len(fatal_only(findings)))
