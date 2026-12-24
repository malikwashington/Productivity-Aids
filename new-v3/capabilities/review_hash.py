"""Capability: bind an approval to what a document MEANS, so reformatting does not revoke it and a
substantive edit does.

Design problem:
    Some documents need a human approval that survives into the future: a data contract, a schema a
    downstream team depends on, a policy, a classification. The approval has to be pinned to a
    version, or it is worthless -- "approved" with no idea what was approved. So the pin becomes a
    hash, and whether that hash is over the bytes or over the meaning decides whether the whole
    mechanism survives contact with a team.

    Hash the bytes and every approval is revoked by a formatter. Someone runs the repository's YAML
    normaliser, or reorders two keys, or fixes a typo in a comment, or the file gains a trailing
    newline -- and forty contracts need re-approval, none of which changed. The predictable response
    is to stop approving carefully: approvals get rubber-stamped in bulk, which is worse than having
    no gate, because now there is a gate everyone has learned to wave through.

    Hash too loosely and the opposite: an approval survives a change that mattered. Drop "anything
    that looks cosmetic" without declaring it and eventually a field someone depended on is in the
    dropped set.

    So the projection has to be explicit and small. Hash a canonical form that keeps exactly the
    fields under review, with mapping keys sorted, strings whitespace-normalised, and declared
    cosmetic keys removed recursively -- and keep list order, because the order of columns, steps or
    rules is almost always part of the meaning even when the order of keys is not.

    One more binding matters and is routinely missed: the scope. The same content approved for one
    environment, tenant or audience is not approved for another, and a digest over content alone lets
    an approval be transplanted -- a dev contract's sign-off satisfying the production gate, with a
    matching hash to prove it. The scope goes inside the hashed payload, so the digest answers "this
    content, for this purpose" rather than just "this content".

    This is the deliberate opposite of binding evidence to exact bytes. An artifact attestation must
    be byte-exact, because it describes what actually shipped. An approval must be meaning-exact,
    because it describes what a human agreed to. Using either rule for the other job breaks it.

Shape:
    canonical(value, *, drop=()) -> a normalised projection
    review_digest(content, *, scope, drop=()) -> str
    unchanged(digest, content, *, scope, drop=()) -> bool

Deliberately not:
    - It does not read files, parse YAML or know a document format. Hand it parsed data; what counts
      as a document here is anything a parser already turned into dicts, lists and scalars.
    - It does not decide which fields are cosmetic. `drop` is the caller's declared list, because that
      list IS the policy -- it says what a reviewer is not being asked to look at, and inferring it
      would silently narrow what the approval covers.
    - It does not store approvals, check who gave them, or enforce the gate. It produces the pin; the
      ledger and the gate are the caller's.
    - It does not canonicalise numbers across types. `1` and `1.0` hash differently, as they should
      for a contract where the declared type is part of the meaning; normalise upstream if yours is a
      case where they are the same.

Evidence:
    Failure class 3 (evidence that does not describe what was agreed to). Drawn from a semantic-layer
    contract validator that computes a review-content hash from a canonical payload of the reviewed
    fields plus the scope, serialised with sorted keys and no whitespace -- so re-review is required
    when the contract's meaning changes and not when its formatting does.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable, Mapping, Sequence

__all__ = ["canonical", "review_digest", "unchanged"]


def canonical(value: Any, *, drop: Iterable[str] = ()) -> Any:
    """A normalised projection of `value`: cosmetic keys removed, strings tidied, mappings sorted.

    - A mapping has every key in `drop` removed, at every depth, and its remaining keys sorted.
    - A string has leading and trailing whitespace stripped and internal runs of whitespace collapsed
      to one space, so a reflowed description does not read as a changed one.
    - A list keeps its order. The order of columns, steps, rules and precedence lists is part of what
      a reviewer approved, and sorting it would hide a reordering that changes behaviour.
    - A mapping key that survives but whose value becomes empty is kept, not pruned: the difference
      between "declared and blank" and "not declared" is often exactly what is under review.

    `drop` names keys by name alone, not by path. That is deliberate -- a cosmetic key is usually
    cosmetic everywhere it appears -- and it is the reason to keep the list short and reviewed.
    """
    dropped = frozenset(drop)
    return _canonical(value, dropped)


def _canonical(value: Any, dropped: frozenset) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _canonical(item, dropped)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if str(key) not in dropped
        }
    if isinstance(value, (str, bytes)):
        text = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value
        return " ".join(text.split())
    if isinstance(value, Sequence):
        return [_canonical(item, dropped) for item in value]
    return value


def review_digest(content: Any, *, scope: Any, drop: Iterable[str] = ()) -> str:
    """The pin for an approval of `content` within `scope`.

    `scope` is whatever makes this approval specific -- an environment, a tenant, an audience, a
    consuming team, or a tuple of them. It is hashed alongside the content, so an approval cannot be
    transplanted to a different purpose by a digest that happens to match.

    Raises ValueError when `scope` is empty, because an unscoped approval is the transplantable kind:
    pass an explicit scope such as `"global"` if a document really is approved for every purpose, so
    that the choice is visible in the call rather than implied by an omission.
    """
    if scope is None or (isinstance(scope, (str, bytes, list, tuple, dict, set)) and not scope):
        raise ValueError(
            "an approval must name its scope; pass an explicit value such as 'global' if the "
            "document is genuinely approved for every purpose"
        )
    payload = {
        "scope": _canonical(scope, frozenset()),
        "content": canonical(content, drop=drop),
    }
    compact = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(compact.encode("utf-8")).hexdigest()


def unchanged(digest: str, content: Any, *, scope: Any, drop: Iterable[str] = ()) -> bool:
    """Whether `content` under `scope` still matches the approved `digest`.

    False for an empty or missing digest rather than raising: "never approved" and "approved, then
    changed" both mean the gate has not been satisfied, and the caller's handling of them is the same.
    Distinguishing the two is a job for whatever holds the approvals, which knows whether a record
    exists at all.
    """
    if not str(digest or "").strip():
        return False
    return review_digest(content, scope=scope, drop=drop) == str(digest).strip()
