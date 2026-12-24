"""Capability: prove an endpoint is the service you think it is, before its "not found" is allowed
to mean the record does not exist.

Design problem:
    A negative answer is often a decision input, not just a miss: is this account still active, does
    this grant exist, is this key already registered, is there an approver for this object. Code then
    branches on absence -- deactivate, deny, create, escalate.

    But a 404 has two meanings that look identical on the wire. "I am the right service and I hold no
    such record" and "you are not talking to the service you think you are" arrive as the same status,
    often with the same error body, because many services answer an unknown route exactly as they
    answer an unknown record. So a stale base URL, a typo in an environment variable, a proxy or load
    balancer answering on its own, or a route the deployed version does not serve yet, all render as
    *every record is absent*. Nothing errors. The branch that handles absence simply runs, for
    everything, and the blast radius is the whole estate rather than one lookup.

    The fix is cheap and it is the only thing that works: before any absence from this endpoint is
    trusted, make one positive call whose success cannot be faked by a 404 -- a health or version
    route that must come back with a field only the real service publishes. Proof is positive
    evidence; absence is not evidence of anything until identity is established.

    The proof is cached per base URL by the caller, so it costs one call per process, not one per
    lookup. The cache is the caller's dict rather than module state, so a test can reason about it
    and two differently-configured clients in one process cannot vouch for each other.

Shape:
    NotTheService   -- the probe answered, but not as the real service answers
    ProofMissing    -- an absence was interpreted before identity was proven
    prove(probe, *, marker, expect=_ANY, proved=None, key="") -> Any   (the probe's body)
    require_proof(proved, key="") -> None

    probe() -> a mapping (the parsed body of the identity call). It may raise; this does not catch.

Deliberately not:
    - It does not perform the call. The caller's probe owns transport, timeouts and parsing, so the
      proof travels the same path, proxy and DNS resolution as the real reads -- a proof fetched by
      some other route proves nothing about this one.
    - It does not hold module-level state. The `proved` cache is the caller's own dict.
    - It does not decide what absence means once identity is proven. That is policy, and it differs
      per route; this only gates when the question may be asked.
    - It does not validate the whole body or its schema. One marker field the real service must
      publish is enough to separate it from a generic 404 page; a full schema check is a different job.
    - It does not expire the proof. An endpoint that stops being itself mid-process is a different
      failure class, and a TTL here would imply a guarantee it cannot keep.

Evidence:
    Failure class 5 (asserting more than you know) and class 1 (something that did not really run
    reporting a usable answer). Drawn from a read client for an identity cache that answers an
    unknown path with the same `not_found` error body it uses for an unknown person: without a health
    probe asserting a layout-version field, a wrong base URL made every person read as "no such
    person", and the callers of that read decide whether an account is active.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping, MutableMapping, Optional

__all__ = ["NotTheService", "ProofMissing", "prove", "require_proof"]


class _Any:
    """Sentinel: the marker field must be present, its value is not constrained."""

    def __repr__(self) -> str:  # pragma: no cover - debugging aid only
        return "<any>"


_ANY = _Any()


class NotTheService(Exception):
    """The probe answered, but not the way the real service answers.

    Deliberately not a subclass of the caller's "permanent" error class. Whether a failed identity
    proof is worth retrying depends on why it failed -- a cold start retries, a wrong URL does not --
    and this capability does not have enough information to make that call.
    """


class ProofMissing(Exception):
    """An absent result was about to be interpreted from an endpoint whose identity is unproven."""


def prove(
    probe: Callable[[], Any],
    *,
    marker: str,
    expect: Any = _ANY,
    proved: Optional[MutableMapping[str, bool]] = None,
    key: str = "",
) -> Any:
    """Call `probe` once and require the real service's `marker` field in its answer.

    `key` identifies what is being proven -- use the base URL, so two clients configured differently
    never share a proof. When `proved` is given, a key already proven short-circuits and `probe` is
    not called again; the first proof's body is not retained, so the return value is None on a
    cached hit. Pass `proved=None` to prove unconditionally on every call.

    `expect`, when given, is the exact value `marker` must carry. Without it the field need only be
    present, which is the usual case: the field's existence is what a generic 404 cannot produce.

    Returns the probe's body. Raises NotTheService when the answer is not a mapping, lacks `marker`,
    or carries the wrong value for it.
    """
    if not marker:
        raise ValueError("marker must name a field the real service publishes")
    if proved is not None and proved.get(key):
        return None

    body = probe()
    if not isinstance(body, Mapping):
        raise NotTheService(
            f"identity probe for {key or 'the endpoint'} did not answer with an object; "
            f"got {type(body).__name__}"
        )
    if marker not in body:
        raise NotTheService(
            f"identity probe for {key or 'the endpoint'} answered without the {marker!r} field; "
            "this is not the expected service, so its 'not found' means nothing"
        )
    if not isinstance(expect, _Any) and body[marker] != expect:
        raise NotTheService(
            f"identity probe for {key or 'the endpoint'} carries the wrong {marker!r}; "
            "this is not the expected service"
        )

    if proved is not None:
        proved[key] = True
    return body


def require_proof(proved: Mapping[str, bool], key: str = "") -> None:
    """Raise ProofMissing unless `key` has been proven.

    Call this in the branch that is about to read an absence as a fact, so the guard sits where the
    unsafe inference is made rather than only where the client was built. Calling prove() up front
    is the cheaper placement; this is the one that cannot be skipped by a new code path.
    """
    if not proved.get(key):
        raise ProofMissing(
            f"{key or 'the endpoint'} has not been proven to be the expected service; "
            "an absent result from it is not evidence that the record does not exist"
        )
