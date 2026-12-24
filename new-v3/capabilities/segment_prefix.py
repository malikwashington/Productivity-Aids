"""Capability: match a hierarchical key by whole segments, so `billing` never matches `billing_admin`.

Design problem:
    Hierarchical keys separated by a delimiter are everywhere: dotted configuration keys, storage
    prefixes, log-channel names, permission scopes, topic names, module paths. Something always needs to
    ask "is this key under that prefix", and the obvious implementation is `key.startswith(prefix)`.

    That is wrong, and wrong in the direction that grants rather than denies. `startswith("billing")`
    matches `billing.invoices` -- correct -- and also `billing_admin.keys`, `billingsandbox.data` and
    `billing-archive`. Where the question is "may this caller read under this prefix", the extra matches
    are an authorization hole. Where it is "which objects belong to this dataset", they are foreign data
    silently folded into a total. Where it is "which log channels does this subscriber get", they are a
    subscriber receiving someone else's events.

    It is also wrong in the other direction when written as `key.startswith(prefix + ".")`, which is the
    usual attempted fix: that excludes the prefix itself, so a rule about `billing` does not apply to the
    key `billing`. Both halves are needed -- the key is the prefix, or the key is the prefix followed by
    the delimiter -- and writing one without the other is how the fix for one bug introduces the next.

    Three lines, and the reason it is worth having as a named thing is that it does not get written
    correctly by whoever is in a hurry, and the consequence is scoped by whatever the prefix guards.

Shape:
    under(key, prefix, *, sep=".") -> bool
    filter_under(keys, prefix, *, sep=".") -> list[str]
    longest_match(key, prefixes, *, sep=".") -> str | None
    common_prefix(keys, *, sep=".") -> str

Deliberately not:
    - It does not normalise case, strip whitespace or resolve `..`. Those are per-namespace decisions,
      and applying them here would make two callers with different conventions disagree.
    - It does not treat a trailing delimiter on the prefix as significant. `billing` and `billing.` mean
      the same thing and both work, because half the callers will write one and half the other.
    - It does not know your delimiter. A dot for config keys, a slash for storage prefixes, a colon for
      scopes -- all the same rule.
    - It does not do glob or wildcard matching. A prefix that can contain `*` is a different and much
      more dangerous primitive.

Evidence:
    Failure class 6 (trusting a check that does not carry the guarantee). Named in a survey as three
    lines that "would have prevented a real defect in both a specification loader and, by the same shape,
    any storage prefix or log channel" -- the same `startswith` mistake found independently in two
    unrelated places in one estate.
"""
from __future__ import annotations

from typing import Iterable, List, Optional, Sequence

__all__ = ["under", "filter_under", "longest_match", "common_prefix"]


def under(key: str, prefix: str, *, sep: str = ".") -> bool:
    """Whether `key` is `prefix` itself or sits beneath it.

    True when the key equals the prefix, or starts with the prefix followed by the delimiter. Both
    halves: `startswith(prefix)` alone matches a sibling whose name merely begins the same way, and
    `startswith(prefix + sep)` alone excludes the prefix itself.

    An empty prefix matches everything, which is the honest reading of "no restriction" -- but a caller
    using this for authorization should treat an empty prefix as a configuration error before it gets
    here, because "no restriction" is rarely what an empty config value was meant to say.
    """
    if not sep:
        raise ValueError("sep must not be empty; without a delimiter there are no segments")
    text = str(key)
    bound = str(prefix)
    if bound == "":
        return True
    # A trailing delimiter is not significant: half the callers write it and half do not.
    bound = bound[: -len(sep)] if bound.endswith(sep) else bound
    return text == bound or text.startswith(bound + sep)


def filter_under(keys: Iterable[str], prefix: str, *, sep: str = ".") -> List[str]:
    """Those of `keys` under `prefix`, in the order given.

    Order is preserved rather than sorted, because the caller's order is often meaningful -- a
    precedence list, a pipeline sequence -- and sorting would silently reorder it.
    """
    return [str(key) for key in keys if under(key, prefix, sep=sep)]


def longest_match(key: str, prefixes: Sequence[str], *, sep: str = ".") -> Optional[str]:
    """The most specific of `prefixes` that `key` is under, or None.

    Most specific wins, which is what a rule table means: a rule on `billing.invoices` overrides one on
    `billing`. Ties are impossible -- two prefixes of equal length that both match must be equal -- so
    the result is deterministic without the caller ordering the table.
    """
    matching = [str(prefix) for prefix in prefixes if under(key, prefix, sep=sep)]
    if not matching:
        return None
    return max(matching, key=len)


def common_prefix(keys: Sequence[str], *, sep: str = ".") -> str:
    """The longest whole-segment prefix shared by every key. Empty when there is none.

    Segment-wise, not character-wise: `billing.a` and `billingsandbox.b` share no segment, and a
    character-wise common prefix would claim they share `billing` -- the same mistake one level up.
    """
    if not keys:
        return ""
    if not sep:
        raise ValueError("sep must not be empty; without a delimiter there are no segments")

    split = [str(key).split(sep) for key in keys]
    shared: List[str] = []
    for position in range(min(len(parts) for parts in split)):
        segment = split[0][position]
        if all(parts[position] == segment for parts in split):
            shared.append(segment)
        else:
            break
    return sep.join(shared)
