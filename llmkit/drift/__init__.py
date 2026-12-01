"""Grader drift detection: does the LLM grader still grade the way it used to?

Two signals, separated by cost.

Free, every run: `spread` rolls the per-pass scores of each record up to how much the
grader disagreed with itself. It catches a noisier grader, not a systematic shift.

Paid, when something changed: `sample` draws a stratified, seeded sample of graded
records, a `regrade` callable you supply grades them again, and `compare` checks the
new grades against the stored ones. Fingerprints (rubric, model, input hash, number of
passes) decide what a moved grade means, and INCONCLUSIVE is returned rather than a
comparison whenever they cannot.

The check must not be able to write the score store: see `shadow`.
"""
from .compare import (EXPECTED_CHANGE_KEYS, MAX_BAND_FLIP_RATE, MAX_MEAN_DELTA,
                      MAX_MISSING_RATE, REQUIRED_KEYS, VERDICTS, check, compare_grades,
                      compare_fingerprints, regrade_sample)
from .records import band_labels, band_of, load_records, pass_count
from .sample import DEFAULT_BAND_CUTS, DEFAULT_SIZE, eligible, quotas_for, select
from .shadow import ShadowViolation, digest, guard
from .spread import aggregate, delta, max_spread, pass_spread

__all__ = ["EXPECTED_CHANGE_KEYS", "MAX_BAND_FLIP_RATE", "MAX_MEAN_DELTA",
           "MAX_MISSING_RATE", "REQUIRED_KEYS", "VERDICTS", "check", "compare_grades",
           "compare_fingerprints", "regrade_sample", "band_labels", "band_of",
           "load_records", "pass_count", "DEFAULT_BAND_CUTS", "DEFAULT_SIZE", "eligible",
           "quotas_for", "select", "ShadowViolation", "digest", "guard", "aggregate",
           "delta", "max_spread", "pass_spread"]
