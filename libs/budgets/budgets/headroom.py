"""Report distance to a ceiling on every observation, not only on the breach.

Capability
    Turn a measured value and a declared ceiling into a banded headroom reading
    that is emitted on every observation, so the approach to a limit is visible
    before the limit is reached.

Design problem
    A ceiling exists -- a row count, a payload size, a token budget, a file-handle
    cap -- and the code consults it exactly once: at the moment something has
    already hit it.  Until then the system reports success, and the first signal
    anybody gets is the failure.  The information that would have prevented it
    (we are at 94% and climbing) existed on every prior call and was discarded.

    Reporting the raw percentage instead is not enough on its own.  A number with
    no declared bands invites each reader to pick their own threshold, so the same
    91% is "fine" to one team and "critical" to another, and no alert can be
    written against it.  The bands must be declared by the caller, once, and
    applied identically to every reading.

    The third failure is the growth case: a value at 40% that doubled since the
    last reading is more urgent than a flat 80%.  So a reading optionally carries
    the previous observation and reports projected exhaustion, which is why the
    caller passes the previous value rather than this keeping state.

Shape
    Bands(warn, critical)  -- fractions of the ceiling, warn < critical <= 1
    measure(used, ceiling, *, bands, previous_used=None) -> Reading

    A Reading carries used, ceiling, remaining, fraction, band, and -- when a
    previous value was given -- the delta and the number of observations until
    exhaustion at that rate.

Deliberately not
    Holds no state between calls: the caller owns the history, so this stays
    usable from a pure function and a test can drive any trajectory.  Does not
    sample a clock.  Does not raise on a warn band -- a warning that halts is a
    failure, and callers stop reporting warnings.  Does not infer a ceiling: an
    absent ceiling is an error, never treated as unlimited.

Evidence
    Failure class 2 (a bound that does not bind) and class 1 (silent success
    until it is not).  Observed where a ceiling was enforced correctly and
    reported nowhere, so every breach arrived as a surprise with no trend behind
    it.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

from ground_rules.errors import InputError
from ground_rules.require import require_finite, require_finite_or_none
from ground_rules.verdict import FAIL, PASS

__all__ = ["OK", "WARN", "CRITICAL", "EXCEEDED", "VERDICT_OF", "Bands", "Reading", "validate_bands",
           "measure", "describe"]

OK = "ok"
WARN = "warn"
CRITICAL = "critical"
EXCEEDED = "exceeded"

_ORDER = (OK, WARN, CRITICAL, EXCEEDED)

# The band carries the distance; the verdict says only whether the ceiling was crossed. Warn and
# critical still pass because the value is inside its ceiling: the band is what a caller alerts on.
VERDICT_OF = {OK: PASS, WARN: PASS, CRITICAL: PASS, EXCEEDED: FAIL}


class Bands(NamedTuple):
    warn: float
    critical: float


class Reading(NamedTuple):
    used: float
    ceiling: float
    remaining: float
    fraction: float
    band: str
    delta: Optional[float]
    observations_to_exhaustion: Optional[float]

    @property
    def ok(self) -> bool:
        return self.band == OK

    @property
    def verdict(self) -> str:
        return VERDICT_OF[self.band]

    def at_least(self, band: str) -> bool:
        """True when this reading is in ``band`` or worse."""
        return _ORDER.index(self.band) >= _ORDER.index(band)


def validate_bands(bands: Bands) -> None:
    """Raise on bands that cannot order a reading."""
    warn = require_finite(bands.warn, what="bands.warn")
    critical = require_finite(bands.critical, what="bands.critical")
    if not 0 < warn < critical <= 1:
        raise InputError(
            "bands must satisfy 0 < warn < critical <= 1, got warn=%r critical=%r"
            % (bands.warn, bands.critical)
        )


def measure(
    used: float,
    ceiling: float,
    *,
    bands: Bands,
    previous_used: Optional[float] = None,
) -> Reading:
    """Produce a banded headroom reading.

    ``ceiling`` must be positive: there is no reading against an unknown ceiling,
    and treating an absent one as unlimited is how a bound stops binding.
    """
    validate_bands(bands)
    used = require_finite(used, what="used")
    ceiling = require_finite(ceiling, what="ceiling")
    previous_used = require_finite_or_none(previous_used, what="previous_used")
    if ceiling <= 0:
        raise InputError(
            "ceiling must be positive; an absent ceiling is not an unlimited one"
        )
    if used < 0:
        raise InputError("used must not be negative, got %r" % (used,))

    fraction = used / ceiling
    if fraction > 1:
        band = EXCEEDED
    elif fraction >= bands.critical:
        band = CRITICAL
    elif fraction >= bands.warn:
        band = WARN
    else:
        band = OK

    delta = None
    runway: Optional[float] = None
    if previous_used is not None:
        delta = used - previous_used
        remaining = ceiling - used
        if delta > 0:
            runway = remaining / delta
        elif remaining <= 0:
            runway = 0.0
        # delta <= 0 with headroom left leaves runway None: not growing is not a
        # projection, and reporting it as infinite invites a reader to treat a
        # paused process as a safe one.

    return Reading(
        used=float(used),
        ceiling=float(ceiling),
        remaining=float(ceiling - used),
        fraction=fraction,
        band=band,
        delta=delta,
        observations_to_exhaustion=runway,
    )


def describe(reading: Reading) -> str:
    """One line fit for a log, carrying the band and the distance, never bare."""
    base = "%s: %.6g of %.6g used (%.1f%%), %.6g remaining" % (
        reading.band,
        reading.used,
        reading.ceiling,
        reading.fraction * 100,
        reading.remaining,
    )
    if reading.observations_to_exhaustion is not None:
        base += " -- %.6g observation(s) to exhaustion at the current rate" % (
            reading.observations_to_exhaustion,
        )
    elif reading.delta is not None:
        base += " -- not growing since the previous observation"
    return base
