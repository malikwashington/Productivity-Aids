"""Capability: a per-entity random stream derived from a stable key, so adding an entity does not
reshuffle every other one -- and the algorithm is recorded with the data.

Design problem:
    Generated data -- synthetic fixtures, sampled subsets, randomised experiment assignment, jittered
    schedules -- is made reproducible by seeding a generator. One global seed makes the *whole run*
    reproducible and nothing within it stable, which is the wrong grain and fails in three ways:

    - **Adding a row shifts every later draw.** The generator is consumed in order, so inserting one
      entity re-rolls everything after it. A fixture diff that should show one new row shows every row
      changed, and a reviewer stops reading fixture diffs. The same applies to adding a column if the
      draws are interleaved.
    - **No common random numbers across variants.** Comparing two configurations over the same
      population needs each entity to draw the *same* randomness in both, so the difference is the
      configuration and not the noise. A global seed gives every variant a different draw per entity,
      so the comparison measures mostly noise and needs far more samples to see anything.
    - **The algorithm is not recorded.** The seed is stored and the generator changes -- a library
      upgrade, a different language, a different platform -- and the "reproducible" data is not
      reproducible. The seed alone was never enough; the algorithm identity has to travel with it.

    Deriving each entity's stream from a hash of its stable key fixes the first two: the draw depends on
    the key and the seed, not on position or on how many other entities exist. Adding an entity adds a
    stream and disturbs nothing. The same key under the same seed in a different variant draws
    identically, which is exactly what common random numbers means.

    The key has to be *stable* -- a natural identifier, not a row number and not a generated id, both of
    which move when the data does. It must be a str: a number would draw the same stream as its text.

Shape:
    ALGORITHM                                     -- the recorded algorithm identity
    stream_for(seed, *, key, purpose="") -> random.Random
    uniform / choice / shuffled / chance          -- thin, purpose-scoped wrappers
    provenance(seed) -> dict                      -- store this beside the data

Deliberately not:
    - It is not cryptographic. `random.Random` is reproducible and predictable, which is the point here
      and disqualifying for anything secret.
    - It does not generate data. It gives each entity a stream; what is drawn from it is the caller's.
    - It does not persist the seed. Storing it, and the provenance beside it, is the caller's.
    - It does not guarantee stability across Python versions. `random.Random`'s Mersenne Twister has been
      stable for a long time, and `provenance()` records the version so a future mismatch is visible
      rather than silent -- that is as much as any library can honestly offer.

Evidence:
    Failure class 3 (an artifact that cannot be shown to be what it claims). Named in a survey as
    "per-entity streams derived from a stable key, with the algorithm string recorded", noting that the
    existing generator keyed by (table, column) -- so adding a column did not shift others -- while
    adding a *row* still shifted every later draw in that column, and there were no common random
    numbers across variants.
"""
from __future__ import annotations

import hashlib
import random
import sys
from typing import Any, Dict, List, Sequence, TypeVar

from ground_rules.canonical import encode_parts
from ground_rules.errors import EmptyInput, InputError
from ground_rules.require import require_finite, require_sequence_not_str

__all__ = [
    "ALGORITHM",
    "stream_for",
    "uniform",
    "choice",
    "shuffled",
    "chance",
    "provenance",
]

T = TypeVar("T")

# ALGORITHM is a recorded name, not a verdict state.
STATES = ()

#: The algorithm identity recorded beside generated data. A seed without this is not reproducible --
#: it is reproducible *by this implementation*, which is a different and weaker claim. The name says
#: what feeds the generator: SHA-256 over the length-prefixed parts (seed, key, purpose), into
#: MT19937. It changed from "sha256-seeded-mt19937" when the join became `encode_parts`, because the
#: change alters every stream.
ALGORITHM = "sha256-parts-mt19937"


def _text(value: Any, what: str) -> str:
    if not isinstance(value, str):
        raise InputError("%s must be a str, not a %s" % (what, type(value).__name__))
    return value


def stream_for(seed: str, *, key: str, purpose: str = "") -> random.Random:
    """An independent generator for one entity, derived from `seed`, `key` and `purpose`.

    `key` must be a stable natural identifier -- an account number, a product code, an email -- as a
    str that is not blank. Not a row index and not a generated id: both move when the data moves,
    which is precisely what this exists to stop. A key that is not a str is an InputError (b2 D9).

    `purpose` separates two uses for one entity, so drawing a birth date and drawing a credit limit for
    the same person do not consume one stream in an order-dependent way. Two purposes give two
    independent streams.

    The three parts are length-prefixed by `encode_parts` before hashing, so no two different
    (seed, key, purpose) triples can render to one byte string, whatever characters they contain.
    """
    _text(seed, "seed")
    if not _text(key, "key").strip():
        raise InputError(
            "key must be a stable natural identifier; an empty key gives every entity one stream"
        )
    _text(purpose, "purpose")
    digest = hashlib.sha256(encode_parts([seed, key, purpose])).digest()
    return random.Random(int.from_bytes(digest, "big"))


def uniform(seed: str, *, key: str, purpose: str, low: float, high: float) -> float:
    """A uniform draw in [low, high] for one entity."""
    low = require_finite(low, what="low")
    high = require_finite(high, what="high")
    if low > high:
        raise InputError(f"low ({low}) must not exceed high ({high})")
    return stream_for(seed, key=key, purpose=purpose).uniform(low, high)


def choice(seed: str, *, key: str, purpose: str, options: Sequence[T]) -> T:
    """One option for an entity. Empty options raise rather than returning None."""
    found = require_sequence_not_str(options, what="options")
    if not found:
        raise EmptyInput("options must not be empty; there is nothing to choose")
    return stream_for(seed, key=key, purpose=purpose).choice(list(found))


def shuffled(seed: str, *, key: str, purpose: str, items: Sequence[T]) -> List[T]:
    """A copy of `items` shuffled for one entity. The input is not mutated.

    Not mutated deliberately: an in-place shuffle of a shared list makes one entity's draw depend on
    which entities were processed before it, which is the order-dependence being removed. No items
    is an EmptyInput: a shuffle of nothing is a caller that lost its data.
    """
    copy = list(require_sequence_not_str(items, what="items"))
    if not copy:
        raise EmptyInput("items must not be empty; there is nothing to shuffle")
    stream_for(seed, key=key, purpose=purpose).shuffle(copy)
    return copy


def chance(seed: str, *, key: str, purpose: str, probability: float) -> bool:
    """Whether an entity falls in a `probability` share -- stable assignment for an experiment.

    Stable across variants: the same key and seed give the same answer, so two configurations compared
    over one population differ by the configuration rather than by who happened to be assigned where.
    """
    probability = require_finite(probability, what="probability")
    if not 0.0 <= probability <= 1.0:
        raise InputError(f"probability must be between 0 and 1, got {probability}")
    return stream_for(seed, key=key, purpose=purpose).random() < probability


def provenance(seed: str) -> Dict[str, Any]:
    """What to store beside generated data so it can be regenerated, or shown not to be.

    The seed alone is not enough. The algorithm identity and the interpreter version are what turn
    "reproducible" into a checkable claim -- and what make a future mismatch visible instead of a quiet
    difference nobody can account for.
    """
    return {
        "seed": _text(seed, "seed"),
        "algorithm": ALGORITHM,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
    }
