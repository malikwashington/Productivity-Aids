"""Regression checks and false-negative hunting for a rule-based filter.

A cheap filter in front of an expensive step (an LLM judge, a human review) fails in
two directions. A leak costs tokens and gets caught downstream. A wrong drop is silent:
the record never reaches anything that could notice. This module covers the silent
direction.

  capture(records, decide, ...)    every record's keep/drop decision, plus input and
                                   filter-source hashes, as a JSON-ready snapshot
  diff(before, after)              newly dropped / newly kept / reason changed, each row
                                   tagged with whether the record's inputs changed
  token_weights(good, bad)         per-token log-odds from texts a downstream judge
                                   graded well vs poorly
  rank_dropped(dropped, weights)   dropped texts ordered by resemblance to well-graded
                                   ones: candidate false negatives for a person to read

Take a snapshot before editing the filter and another after; `diff` then separates a
change caused by the code (same inputs, different decision) from one caused by the data.

Pure: no I/O. Snapshots hold ids, decisions and hashes only, never record content, so
they can be kept next to a corpus you may not redistribute.
"""
from __future__ import annotations

import collections
import hashlib
import inspect
import json
import math
import re

__all__ = ["SCHEMA_VERSION", "source_hash", "input_hash", "capture", "diff",
           "tokenize", "token_weights", "score", "dismissed_by", "rank_dropped"]

SCHEMA_VERSION = 1


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def source_hash(source) -> str:
    """sha256 identifying the deciding code.

    `source` is a string (hashed as is), or a function, class or module, or a list of
    those, read with `inspect.getsource`. List every module whose code can change a
    decision; a hash of only the entry point misses an edit to a helper it calls.
    Raises TypeError/OSError when the source cannot be read (a builtin, a REPL lambda).
    """
    if isinstance(source, str):
        return _sha256(source)
    parts = source if isinstance(source, (list, tuple)) else [source]
    return _sha256("\n\x00".join(p if isinstance(p, str) else inspect.getsource(p)
                                 for p in parts))


def input_hash(record, input_keys) -> str:
    """16-hex-digit hash of the fields the filter reads. Missing keys hash as null."""
    values = [record.get(k) for k in input_keys]
    return _sha256(json.dumps(values, sort_keys=True, default=str))[:16]


def _decision(decide, record, rid):
    out = decide(record)
    if (not isinstance(out, (tuple, list)) or len(out) != 2
            or not isinstance(out[0], bool)):
        raise TypeError(f"decide() must return (keep: bool, reason: str); "
                        f"got {out!r} for {rid!r}")
    return {"keep": out[0], "reason": str(out[1] or "")}


def capture(records, decide, *, id_key, input_keys=None, source=None) -> dict:
    """Run `decide(record) -> (keep, reason)` over every record and record the result.

    Deterministic and order-independent: rows are keyed and sorted by id, and there is
    no timestamp (add one to the returned dict if you want it; `diff` ignores extra keys).

    `input_keys` names the fields `decide` reads. With it, each row gets an input hash
    and `diff` can tell a data change from a code change; without it `diff` reports
    that as unknown. `source` is passed to `source_hash`; without it `diff` cannot say
    whether the code changed.

    Raises ValueError for a record with no id, or for two records sharing an id but
    differing in their inputs (which one "wins" would depend on input order). An exact
    repeat is counted in `duplicate_ids` and skipped.
    """
    decisions, inputs, seen_hash, dupes = {}, {}, {}, 0
    keys = list(input_keys) if input_keys is not None else None
    for record in records:
        rid = record.get(id_key)
        if rid is None or rid == "":
            raise ValueError(f"record without {id_key!r}: a decision must be attributable")
        rid = str(rid)
        h = input_hash(record, keys) if keys is not None else None
        if rid in decisions:
            if keys is not None and h != seen_hash[rid]:
                raise ValueError(f"id {rid!r} appears twice with different inputs")
            dupes += 1
            continue
        seen_hash[rid] = h
        decisions[rid] = _decision(decide, record, rid)
        if keys is not None:
            inputs[rid] = h

    reasons = collections.Counter(d["reason"] for d in decisions.values() if not d["keep"])
    kept = sum(1 for d in decisions.values() if d["keep"])
    snap = {
        "kind": "filter_snapshot",
        "schema_version": SCHEMA_VERSION,
        "source_sha256": source_hash(source) if source is not None else None,
        "input_keys": keys,
        "counts": {"total": len(decisions), "kept": kept, "dropped": len(decisions) - kept,
                   "duplicate_ids": dupes, "by_reason": dict(sorted(reasons.items()))},
        "decisions": dict(sorted(decisions.items())),
    }
    if keys is not None:
        snap["inputs"] = dict(sorted(inputs.items()))
    return snap


def _check(snap, label):
    if not isinstance(snap, dict) or snap.get("kind") != "filter_snapshot" \
            or not isinstance(snap.get("decisions"), dict):
        raise ValueError(f"{label} is not a filter_snapshot")
    return snap["decisions"]


def _changed(a, b):
    """True/False when both sides are known, None when either is missing."""
    if a is None or b is None:
        return None
    return a != b


def diff(before: dict, after: dict) -> dict:
    """Classify every decision that differs between two snapshots.

    `newly_dropped` is the class to read first: records the old filter let through and
    the new one does not. Each row carries `input_changed`: False means the record is
    the same and the code moved (a real regression), True means the record itself
    changed, None means a snapshot was taken without `input_keys`.
    `reason_changed` is a record kept-and-kept or dropped-and-dropped for a different
    reason: no loss, but evidence a rewrite is not the like-for-like it may claim to be.
    """
    b, a = _check(before, "before"), _check(after, "after")
    bi, ai = before.get("inputs") or {}, after.get("inputs") or {}

    def row(rid):
        return {"id": rid, "before": b[rid], "after": a[rid],
                "input_changed": _changed(bi.get(rid), ai.get(rid))}

    classes = {"newly_dropped": [], "newly_kept": [], "reason_changed": []}
    unchanged = 0
    for rid in sorted(set(b) & set(a)):
        was, now = b[rid], a[rid]
        if was == now:
            unchanged += 1
        elif was["keep"] and not now["keep"]:
            classes["newly_dropped"].append(row(rid))
        elif now["keep"] and not was["keep"]:
            classes["newly_kept"].append(row(rid))
        else:
            classes["reason_changed"].append(row(rid))

    counts = {name: len(rows) for name, rows in classes.items()}
    counts["newly_dropped_same_input"] = sum(
        1 for r in classes["newly_dropped"] if r["input_changed"] is False)
    counts["unchanged"] = unchanged
    only_before, only_after = sorted(set(b) - set(a)), sorted(set(a) - set(b))
    counts["only_in_before"], counts["only_in_after"] = len(only_before), len(only_after)
    return {
        "kind": "filter_diff",
        "schema_version": SCHEMA_VERSION,
        "code_changed": _changed(before.get("source_sha256"), after.get("source_sha256")),
        "counts": counts,
        **classes,
        "only_in_before": only_before,
        "only_in_after": only_after,
    }


_TOKEN = re.compile(r"[a-z0-9+#]+")


def tokenize(text, stopwords=frozenset()) -> list:
    """Lowercased word tokens, keeping `+` and `#` so "c++" and "c#" survive.
    Single characters and `stopwords` are removed."""
    return [t for t in _TOKEN.findall((text or "").lower())
            if len(t) > 1 and t not in stopwords]


def token_weights(good_texts, bad_texts, *, min_support=3, tokenize=tokenize) -> dict:
    """{token: log-odds of appearing in a good text rather than a bad one}.

    Each text counts a token once. Laplace smoothing keeps a one-sided token finite, and
    rates are taken per side so the bigger side does not dominate. Positive means the
    downstream judge tended to grade texts containing the token well.

    A token found in fewer than `min_support` texts across both sides gets no weight at
    all. Without that floor one well-graded text is enough to make a word look like a
    strong signal and pull unrelated drops to the top of the ranking.

    Bag-of-words cannot tell a qualifier from the word that names the thing: a token
    that is positive because it qualifies good texts ("data" in "data engineer") lifts
    every text that contains it. Put such qualifiers in the tokenizer's stopwords, or
    dismiss the resulting rows (see `rank_dropped`).
    """
    good_texts, bad_texts = list(good_texts), list(bad_texts)
    gc = collections.Counter(t for x in good_texts for t in set(tokenize(x)))
    bc = collections.Counter(t for x in bad_texts for t in set(tokenize(x)))
    ng, nb = max(len(good_texts), 1), max(len(bad_texts), 1)
    weights = {}
    for tok in set(gc) | set(bc):
        if gc[tok] + bc[tok] < min_support:
            continue
        weights[tok] = math.log(((gc[tok] + 1) / (ng + 2)) / ((bc[tok] + 1) / (nb + 2)))
    return weights


def score(text, weights, *, min_known=2, tokenize=tokenize):
    """(score, evidence) for one text: the mean weight over all its tokens, and up to
    three (token, weight) pairs that drove it, strongest first.

    Unknown tokens count as 0 rather than being skipped, so a text of mostly unseen
    words cannot ride one strong token. A text with fewer than `min_known` weighted
    tokens is too thin to judge and scores None.
    """
    toks = tokenize(text)
    known = [t for t in toks if t in weights]
    if not toks or len(known) < min_known:
        return None, []
    value = sum(weights.get(t, 0.0) for t in toks) / len(toks)
    evidence = sorted(set(known), key=lambda t: (-abs(weights[t]), t))[:3]
    return value, [(t, weights[t]) for t in evidence]


def _compile_dismissals(dismissed):
    rules = []
    for entry in sorted(dismissed):
        if entry.lower().startswith("re:"):
            rx = re.compile(entry[3:].strip(), re.I)
            rules.append((entry, lambda t, _rx=rx: bool(_rx.search(t))))
        else:
            low = entry.lower()
            rules.append((entry, lambda t, _s=low: _s in t.lower()))
    return rules


def dismissed_by(text, dismissed):
    """The first entry (in sorted order) that dismisses `text`, else None.

    An entry is a case-insensitive substring, or a regular expression when prefixed
    `re:`. Raises re.error for a bad pattern.
    """
    for entry, matches in _compile_dismissals(dismissed):
        if matches(text):
            return entry
    return None


def rank_dropped(dropped, weights, *, min_known=2, min_count=1, dismissed=(),
                 show_dismissed=False, tokenize=tokenize) -> dict:
    """Rank dropped texts by resemblance to texts the downstream judge graded well.

    `dropped` is an iterable of texts, repeats included (a repeat raises `count`).
    `dismissed` is a set of entries a person has already reviewed and rejected (see
    `dismissed_by`); persist it yourself so the same wrong candidate is not shown
    twice. A dismissal only hides a row from this ranking; it changes no filter.

    Returns {"rows": [...], "too_thin": n, "dismissed": n}. Rows are dicts with
    text, count, score, evidence and dismissed_by, highest score first.

    This is a lower bound on the filter's false negatives, never proof the filter is
    clean. The weights come from records that passed the filter, since only those were
    graded, so it can only find drops that look like something already known to be
    good. A good record unlike anything that ever got through is invisible to it.
    """
    rules = _compile_dismissals(dismissed)
    rows, thin, hidden = [], 0, 0
    for text, count in collections.Counter(dropped).items():
        if count < min_count:
            continue
        value, evidence = score(text, weights, min_known=min_known, tokenize=tokenize)
        if value is None:
            thin += 1
            continue
        rule = next((entry for entry, matches in rules if matches(text)), None)
        if rule and not show_dismissed:
            hidden += 1
            continue
        rows.append({"text": text, "count": count, "score": value,
                     "evidence": evidence, "dismissed_by": rule})
    rows.sort(key=lambda r: (-r["score"], -r["count"], r["text"]))
    return {"rows": rows, "too_thin": thin, "dismissed": hidden}
