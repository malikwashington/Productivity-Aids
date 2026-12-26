"""Retrieval helpers: cut text into passages, fuse ranked lists, fold repeats, score.

`cut_passages` cuts long text into pieces no longer than `max_chars`, preferring to end
each piece at a sentence end, and returns offsets so a result can point back into the
source.

`rrf_fuse` merges ranked lists (keyword and vector, say) by reciprocal rank fusion. It
needs only ranks, so lists whose scores are on different scales can still be merged.
`rrf_scores` is the same fusion with each item's score kept.

`collapse` folds results that repeat each other. Corpora that re-publish the same text
(a quarterly report that copies last quarter's paragraph, a page mirrored on several
sites) otherwise fill a top-k with one passage several times. Exact copies fold first
(same text after whitespace and case are normalized), then near copies: 5-word shingle
overlap coefficient |a & b| / min(|a|, |b|) at or above `near_share`. The overlap
coefficient, unlike Jaccard, also folds a passage that is mostly contained in a longer
one. Folding happens only within a group (`group_fn`), so the same sentence from two
different sources is kept twice.

`hit_at_k`, `chance_at_k` and `summarise` score a retriever against known-relevant
items and report, next to each hit rate, what picking k items at random would score.
That column matters on small corpora and narrow scopes: if a fifth of a document's
passages are relevant, ten random picks contain one 89% of the time, so a 90% hit@10
there says almost nothing about the retriever. Compare the rate with the chance, not
with 100%.

Stdlib only, no I/O.
"""
from __future__ import annotations

import hashlib
from fractions import Fraction
from typing import Any, Callable, List, NamedTuple, Optional, Tuple

from .dedupe import SHINGLE_WORDS, shingles

__all__ = ["cut_passages", "rrf_fuse", "rrf_scores", "text_key", "overlap", "Collapsed", "collapse",
           "hit_at_k", "chance_at_k", "summarise", "DEFAULT_NEAR_SHARE"]

#: Overlap coefficient at which two passages count as the same text re-published.
DEFAULT_NEAR_SHARE = 0.6


def cut_passages(text: str, max_chars: int = 1500) -> list:
    """[(start, end), ...] covering `text` end to end, each at most `max_chars` long.

    A cut moves back to just after a sentence end (". ", "? ", "! ") when one lies in
    the last fifth of the window; otherwise it falls at `max_chars` exactly, even
    mid-word. Offsets index the original string; `text[start:end]` is the passage."""
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars < 1:
        raise ValueError(f"max_chars must be a positive int, not {max_chars!r}")
    passages = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            for candidate in range(end, end - max_chars // 5 - 1, -1):
                if text[candidate - 1] in ".?!" and text[candidate].isspace():
                    end = candidate
                    break
        passages.append((start, end))
        start = end
    return passages


def rrf_scores(*ranked_lists, k: int = 60,
               key: Optional[Callable] = None) -> List[Tuple[Any, Fraction]]:
    """[(item, score), ...] from all lists, best fused rank first.

    Each item scores sum(1 / (k + rank)) over the lists it appears in (rank from 1).
    `key(item)` identifies an item across lists (default: the item itself) and must
    be hashable; the object returned is the one from the earliest list holding it.
    A repeat within one list counts once, at its best rank. Ties are broken by rank
    in the first list, then the second, and so on (absent counts as one past the
    end), so the order never depends on hashing. Scores are summed as exact
    fractions, so two items with equal rank sets always tie exactly."""
    if not isinstance(k, int) or isinstance(k, bool) or k < 0:
        raise ValueError(f"k must be a non-negative int, not {k!r}")
    key = key or (lambda item: item)
    ranks, items = [], {}
    for ranked in ranked_lists:
        positions = {}
        for rank, item in enumerate(ranked, 1):
            ident = key(item)
            positions.setdefault(ident, rank)
            items.setdefault(ident, item)
        ranks.append((positions, len(positions) + 1))

    def score(ident):
        return sum(Fraction(1, k + positions[ident]) for positions, _ in ranks
                   if ident in positions)

    def order(ident):
        listed = [positions.get(ident) for positions, _ in ranks]
        return (-score(ident), *(r if r is not None else absent
                                 for r, (_, absent) in zip(listed, ranks)))

    return [(items[ident], score(ident)) for ident in sorted(items, key=order)]


def rrf_fuse(*ranked_lists, k: int = 60, key: Optional[Callable] = None) -> list:
    """Items from all lists, best fused rank first; `rrf_scores` without the scores."""
    return [item for item, _ in rrf_scores(*ranked_lists, k=k, key=key)]


def text_key(text: str) -> str:
    """Hash of the text with whitespace collapsed and case folded: equal keys mean the
    same words in the same order. Punctuation and digits still count."""
    normalized = " ".join((text or "").split()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


def overlap(a: set, b: set) -> float:
    """|a & b| / min(|a|, |b|); 0.0 when either set is empty."""
    smaller = min(len(a), len(b))
    return len(a & b) / smaller if smaller else 0.0


class Collapsed(NamedTuple):
    item: object      # the best-ranked result of its kind
    exact: list       # later results with the same text_key (same group)
    near: list        # later results folded as near copies, with their exact copies


def collapse(results, text_fn: Callable, group_fn: Callable | None = None, *,
             exact: bool = True, near_share: float | None = DEFAULT_NEAR_SHARE) -> list:
    """Fold repeated results, keeping the first (best-ranked) of each.

    `results` is a ranked list; `text_fn(result)` gives its text and `group_fn(result)`
    the scope within which copies fold (None: everything is one group). A result whose
    text is empty or None is never folded. Pass `exact=False` or `near_share=None` to
    skip that step. Returns [Collapsed(item, exact, near)] in rank order; cut it to
    your k after collapsing, not before."""
    if near_share is not None and (isinstance(near_share, bool)
                                   or not isinstance(near_share, (int, float))
                                   or not 0 < near_share <= 1):
        raise ValueError(f"near_share must be in (0, 1], not {near_share!r}")
    group_fn = group_fn or (lambda result: None)

    folded, by_key = [], {}
    for result in results:
        text = text_fn(result)
        if not text:
            folded.append(Collapsed(result, [], []))
            continue
        ident = (group_fn(result), text_key(text))
        if exact and ident in by_key:
            by_key[ident].exact.append(result)
            continue
        entry = Collapsed(result, [], [])
        by_key.setdefault(ident, entry)
        folded.append(entry)
    if near_share is None:
        return folded

    kept, by_group = [], {}
    for entry in folded:
        text = text_fn(entry.item)
        if not text:
            kept.append(entry)
            continue
        mine = shingles(text, SHINGLE_WORDS)
        earlier = by_group.setdefault(group_fn(entry.item), [])
        for other, other_shingles in earlier:
            if overlap(mine, other_shingles) >= near_share:
                other.near.append(entry.item)
                other.near.extend(entry.exact)
                break
        else:
            earlier.append((entry, mine))
            kept.append(entry)
    return kept


def hit_at_k(results, relevant, ks=(5, 10), key: Callable | None = None) -> dict:
    """{k: True if any of the first k results is relevant}. `key(result)` maps a result
    to what `relevant` contains (default: the result itself)."""
    key = key or (lambda result: result)
    relevant = set(relevant)
    first = next((rank for rank, result in enumerate(results, 1)
                  if key(result) in relevant), None)
    return {k: first is not None and first <= k for k in ks}


def chance_at_k(share: float, k: int) -> float:
    """Probability that k random picks include at least one relevant item, when a
    fraction `share` of the candidates is relevant: 1 - (1 - share) ** k.

    It treats picks as independent, which slightly understates the chance of drawing
    without replacement from a small pool. When a question needs several targets each
    found, multiply their chances."""
    if not 0 <= share <= 1:
        raise ValueError(f"share must be in [0, 1], not {share!r}")
    return 1 - (1 - share) ** k


def _at(mapping, k):
    # Rows that went through JSON have string keys.
    return mapping[k] if k in mapping else mapping[str(k)]


def summarise(rows, ks=(5, 10), hit_field: str = "hit",
              chance_field: str = "chance") -> dict:
    """{k: {"hits", "of", "rate", "chance"}} over `rows`.

    Each row holds `row[hit_field][k]` (bool) and optionally `row[chance_field][k]`
    (that row's chance_at_k). `rate` is hits / of; `chance` is the mean chance over the
    rows that have one, and None when none do or there are no rows. Put the two side
    by side: a rate near its chance means the retriever is doing no better than
    random picks."""
    rows = list(rows)
    out = {}
    for k in ks:
        hits = sum(bool(_at(row[hit_field], k)) for row in rows)
        chances = [_at(row[chance_field], k) for row in rows
                   if row.get(chance_field) is not None]
        out[k] = {"hits": hits, "of": len(rows),
                  "rate": hits / len(rows) if rows else None,
                  "chance": sum(chances) / len(chances) if chances else None}
    return out
