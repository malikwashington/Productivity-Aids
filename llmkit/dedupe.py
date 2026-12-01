"""Fold near-duplicate records: the same item re-published under a new id.

A record folds onto an earlier one only when all three hold:
  - the caller's normalized key matches (`key_fn`, e.g. normalized owner + title)
  - the bodies are near-identical (word-shingle Jaccard >= `threshold`)
  - `conflict_fn` finds no field that says they are different (another city, say)

The key alone over-folds: two records with the same key but different bodies are
usually two genuinely different items. In the corpus this was built on, about 90% of
same-key, non-conflicting pairs had clearly different bodies and were kept apart.

Guards:
  - a protected record (`protected_fn`, e.g. one a person has edited) never becomes a
    duplicate, but stays a primary that later records may fold onto;
  - a record that is not a target (`target_fn`, e.g. closed or withdrawn) never has
    anything folded onto it, so a live record cannot inherit a dead one's state;
  - a record with an empty body is never a target and never folds: no body, no evidence.

Pass `existing` to fold new records onto primaries kept from earlier runs as well as
onto each other. Without it, a record re-published after its twin left the batch is
never caught.

Stdlib only, no I/O. Bodies are read lazily, and only for records whose key collides.
"""
from __future__ import annotations

from typing import Callable, NamedTuple

__all__ = ["DEFAULT_THRESHOLD", "SHINGLE_WORDS", "normalize", "shingles", "jaccard",
           "FoldResult", "fold"]

# Picked in the source pipeline and checked on ~7,100 records: 0.9 tolerates boilerplate
# drift between re-posts (a changed date or reference number) while keeping apart
# bodies that share a template but describe different items.
DEFAULT_THRESHOLD = 0.9
SHINGLE_WORDS = 5


def normalize(text) -> str:
    """Lowercase, punctuation to spaces, whitespace collapsed. A building block for
    `key_fn`: "Forward-Deployed  Engineer" and "forward deployed engineer" match."""
    return " ".join("".join(c if c.isalnum() else " " for c in (text or "").lower()).split())


def shingles(text, k: int = SHINGLE_WORDS) -> set:
    """Set of k-word windows over the normalized text. A text shorter than k words is
    one shingle, so two short texts match only if identical."""
    toks = normalize(text).split()
    if len(toks) < k:
        return {tuple(toks)} if toks else set()
    return {tuple(toks[i:i + k]) for i in range(len(toks) - k + 1)}


def jaccard(a: set, b: set) -> float:
    """|a & b| / |a | b|; 0.0 when either set is empty."""
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / (len(a) + len(b) - inter)


class FoldResult(NamedTuple):
    primaries: list   # the input records (not `existing`) that did not fold, in order
    groups: list      # [{"primary": rec, "duplicates": [{"record", "similarity"}]}]
    held: list        # [{"record", "would_fold_onto", "similarity", "held_by"}]


class _Entry:
    __slots__ = ("rec", "rid", "key", "is_target", "_body_fn", "_shingles")

    def __init__(self, rec, rid, key, is_target, body_fn):
        self.rec, self.rid, self.key = rec, rid, key
        self.is_target = is_target
        self._body_fn = body_fn
        self._shingles = None

    def shingles(self):
        if self._shingles is None:
            self._shingles = shingles(self._body_fn(self.rec))
        return self._shingles


def fold(records, *, key_fn: Callable, body_fn: Callable, conflict_fn: Callable = None,
         protected_fn: Callable = None, target_fn: Callable = None,
         threshold: float = DEFAULT_THRESHOLD, existing=(), id_fn: Callable = None
         ) -> FoldResult:
    """Fold `records` onto `existing` primaries and onto each other.

    The first record with a given key is the primary; within a key, `existing` comes
    before `records`, so an established record is never displaced by a newcomer.
    A duplicate never becomes a target itself, so every group is one level deep.

      key_fn(rec)          hashable key; a falsy key means "never fold this record"
      body_fn(rec)         text compared for near-identity; called at most once per
                           record, and only after a key collision
      conflict_fn(a, b)    True when a field proves a and b differ; checked before
                           any body is read
      protected_fn(rec)    True: may not become a duplicate
      target_fn(rec)       False: nothing may fold onto it
      id_fn(rec)           when given, an `existing` record with the same id as an
                           input record is skipped (the same object always is), so
                           re-folding a corpus against itself cannot fold a record
                           onto its own copy

    `held` lists folds a guard declined, with `held_by` "protected" or "not a target",
    so the cost of each guard can be measured rather than assumed.
    Deterministic for a given input order. Inputs are not mutated.
    """
    records = list(records)
    skip_ids = {id_fn(r) for r in records} if id_fn else set()
    skip_objs = {id(r) for r in records}

    buckets: dict = {}
    for rec in existing:
        if id(rec) in skip_objs or (id_fn and id_fn(rec) in skip_ids):
            continue
        _enter(buckets, rec, key_fn, body_fn, target_fn, id_fn)

    primaries, held = [], []
    dups_of: dict = {}           # id(primary entry) -> (primary rec, [duplicate rows])
    for rec in records:
        key = key_fn(rec)
        cand = _Entry(rec, id_fn(rec) if id_fn else None, key,
                      target_fn(rec) if target_fn else True, body_fn)
        match = _match(buckets.get(key, ()), cand, conflict_fn, threshold) if key else None
        if match is not None:
            entry, sim, live = match
            reason = None if live else "not a target"
            if reason is None and protected_fn and protected_fn(rec):
                reason = "protected"
            if reason is None:
                dups_of.setdefault(id(entry), (entry.rec, []))[1].append(
                    {"record": rec, "similarity": sim})
                continue
            held.append({"record": rec, "would_fold_onto": entry.rec,
                         "similarity": sim, "held_by": reason})
        primaries.append(rec)
        if key:
            buckets.setdefault(key, []).append(cand)

    groups = [{"primary": prim, "duplicates": dups} for prim, dups in dups_of.values()]
    return FoldResult(primaries, groups, held)


def _enter(buckets, rec, key_fn, body_fn, target_fn, id_fn):
    key = key_fn(rec)
    if key:
        buckets.setdefault(key, []).append(
            _Entry(rec, id_fn(rec) if id_fn else None, key,
                   target_fn(rec) if target_fn else True, body_fn))


def _match(bucket, cand, conflict_fn, threshold):
    """(entry, similarity, is_live_target) for the first entry `cand` re-publishes.

    Live targets are tried first; a non-target is returned only when no live one
    matches, so the caller can report what the target guard held back."""
    pool = [e for e in bucket
            if not (cand.rid is not None and e.rid == cand.rid)
            and not (conflict_fn and conflict_fn(e.rec, cand.rec))]
    if not pool or not cand.shingles():
        return None
    fallback = None
    for e in pool:
        sim = jaccard(e.shingles(), cand.shingles())
        if sim < threshold:
            continue
        if e.is_target:
            return e, sim, True
        if fallback is None:
            fallback = (e, sim, False)
    return fallback
