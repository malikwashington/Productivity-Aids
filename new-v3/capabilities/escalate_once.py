"""Alert on what is new, and never alert on a recovery.

Capability
    Decide whether a breach warrants an alert: a new (subject, rule) pair, a new
    occurrence of an open one, or an open one still unresolved after a reminder
    window -- with recovery never alerting, and a breach able to declare itself
    non-remindable.

Design problem
    An alerting rule that fires on *state* fires continuously.  The usual fix is
    a reminder window, and a window alone produces the failure that trains people
    to ignore alerts: a breach nobody can clear keeps arriving on schedule, and
    after the fourth identical message in a day the whole channel is muted --
    including the alerts that are not identical.

    Three rules fix it, and they only work together:

      * alert on what is *new*.  A new pair, or a new occurrence of an open pair,
        is information.  The same occurrence restated is not.
      * a breach may declare itself non-remindable.  Some conditions cannot be
        cleared by the person receiving the alert -- a vendor outage, a scheduled
        migration -- and reminding them is pure noise.  The declaration belongs
        with the breach rather than with the channel, because only the breach
        knows.
      * recovery is never an alert.  A recovery notification doubles the volume
        and carries no action, and the transition back to healthy is exactly when
        attention is least needed.  It is recorded, not sent.

Shape
    State: {(subject, rule): Open(first_seen, last_alerted, occurrences)}
    observe(state, *, subject, rule, occurrence, now,
            reminder_seconds, remindable=True) -> (state, Decision)
    recover(state, *, subject, rule, now) -> (state, Decision)

    Decisions: ALERT, SUPPRESS, RECORD_ONLY.

Deliberately not
    Does not send anything.  Does not sample a clock.  Does not alert on
    recovery.  Does not remind on a breach that declared itself non-remindable.
    Does not deduplicate by message text -- the pair plus the occurrence is the
    identity, because text drifts.

Evidence
    Failure class 2 (a bound that does not bind).  Observed where one unclearable
    breach mailed four times in twenty-four hours against a daily reminder
    window, after which the channel was ignored.
"""

from __future__ import annotations

from typing import Mapping, NamedTuple, Optional, Tuple

ALERT = "alert"
SUPPRESS = "suppress"
RECORD_ONLY = "record-only"


class Open(NamedTuple):
    first_seen: float
    last_alerted: float
    occurrences: Tuple[str, ...]
    remindable: bool = True


class Decision(NamedTuple):
    action: str
    subject: str
    rule: str
    reason: str

    @property
    def send(self) -> bool:
        return self.action == ALERT


def _pair(subject: str, rule: str) -> Tuple[str, str]:
    if not subject or not rule:
        raise ValueError("both the subject and the rule must be named")
    return subject, rule


def observe(
    state: Mapping[Tuple[str, str], Open],
    *,
    subject: str,
    rule: str,
    occurrence: str,
    now: float,
    reminder_seconds: float,
    remindable: bool = True,
) -> Tuple[Mapping[Tuple[str, str], Open], Decision]:
    """Fold one breach observation into the state.

    ``occurrence`` identifies *this* instance -- a run id, a timestamped event,
    a batch. The pair plus the occurrence is the identity, rather than the
    message text, because text drifts and then every alert looks new.
    """
    key = _pair(subject, rule)
    if not occurrence:
        raise ValueError("an occurrence identity is required")
    if reminder_seconds <= 0:
        raise ValueError("the reminder window must be positive")

    updated = dict(state)
    existing = updated.get(key)

    if existing is None:
        updated[key] = Open(now, now, (occurrence,), remindable)
        return updated, Decision(
            ALERT, subject, rule, "a new (subject, rule) pair"
        )

    if occurrence not in existing.occurrences:
        updated[key] = existing._replace(
            last_alerted=now,
            occurrences=existing.occurrences + (occurrence,),
            remindable=remindable,
        )
        return updated, Decision(
            ALERT,
            subject,
            rule,
            "a new occurrence (%s) of an already-open pair" % occurrence,
        )

    if not existing.remindable:
        updated[key] = existing._replace(remindable=remindable)
        return updated, Decision(
            SUPPRESS,
            subject,
            rule,
            "the same occurrence of a breach declared non-remindable; the recipient "
            "cannot clear it, so reminding them is pure noise",
        )

    since = now - existing.last_alerted
    if since >= reminder_seconds:
        updated[key] = existing._replace(last_alerted=now, remindable=remindable)
        return updated, Decision(
            ALERT,
            subject,
            rule,
            "still open %.0fs after the last alert, past the %.0fs reminder window"
            % (since, reminder_seconds),
        )

    updated[key] = existing._replace(remindable=remindable)
    return updated, Decision(
        SUPPRESS,
        subject,
        rule,
        "the same occurrence restated %.0fs into a %.0fs reminder window"
        % (since, reminder_seconds),
    )


def recover(
    state: Mapping[Tuple[str, str], Open], *, subject: str, rule: str, now: float
) -> Tuple[Mapping[Tuple[str, str], Open], Decision]:
    """Close an open pair.  Never alerts.

    A recovery notification doubles the volume and carries no action, and the
    transition back to healthy is when attention is least needed.
    """
    key = _pair(subject, rule)
    updated = dict(state)
    existing = updated.pop(key, None)

    if existing is None:
        return updated, Decision(
            RECORD_ONLY, subject, rule, "recovered without an open breach; nothing to close"
        )

    return updated, Decision(
        RECORD_ONLY,
        subject,
        rule,
        "closed after %.0fs and %d occurrence(s); recovery is recorded, never sent"
        % (now - existing.first_seen, len(existing.occurrences)),
    )


def open_pairs(state: Mapping[Tuple[str, str], Open]) -> Tuple[Tuple[str, str], ...]:
    """Pairs currently open, for an operational surface rather than an alert."""
    return tuple(sorted(state))


def age_of(
    state: Mapping[Tuple[str, str], Open], *, subject: str, rule: str, now: float
) -> Optional[float]:
    """How long a pair has been open, or None if it is not."""
    existing = state.get(_pair(subject, rule))
    return None if existing is None else now - existing.first_seen
