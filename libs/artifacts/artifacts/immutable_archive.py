"""Capability: refuse to republish a version under a name that already exists with different bytes.

Design problem:
    A build writes `thing-1.4.2.tar.gz` and a consumer caches it by that filename. Then the build runs
    again -- a re-tag, a hotfix on the same version, a retry after a partial failure -- and writes the
    same filename with different contents. The write succeeds. Nothing reports it.

    What happens next is distributed and slow. Consumers that already fetched hold the old bytes and will
    not refetch, because the cache key did not change. Consumers that fetch now get the new bytes. The
    same version string denotes two different artifacts, and which one a machine has depends on when it
    last looked. Reproducing a report, a deploy or a bug then depends on a fact nobody recorded.

    Three specific ways the republish happens, none of which look like a mistake at the time:

    - **A retry after a partial write.** The first attempt died halfway. The second overwrites. The
      second is correct, and the digest still changed for anyone who read in between.
    - **A hotfix released without bumping.** Deliberate, justified, and invisible to every cache.
    - **A build that is not reproducible.** The sources are identical and the bytes are not -- a
      timestamp, an entry order, a compression level -- so an innocent rebuild silently republishes.

    So the write path has to ask first, and the question has two answers worth distinguishing: a name that
    exists with *the same* bytes is a no-op and should be allowed silently, because an idempotent retry
    is the normal case and failing it would make every pipeline fragile. A name that exists with
    *different* bytes is refused. That distinction is the whole capability; without it, teams disable the
    check to make retries work.

    Replacing an artifact genuinely is sometimes necessary -- a leaked credential baked into a release.
    That is an incident action, so it takes an explicit, per-name override and the override is recorded,
    rather than being a flag someone sets once in the pipeline config.

Shape:
    AlreadyPublished                              -- carries .name, .existing and .incoming
    Decision(action, name, digest, reason)        -- WRITE / SKIP
    check(name, data, *, existing_digest, allow_replace=()) -> Decision

    `existing_digest(name) -> str | None` is injected: None means the name is free. Digests are
    `ground_rules.bytes_digest` values, `sha256:<hex>`, so the algorithm travels with them.

    Both actions are permissive (PERMISSIVE): the data may be written, or is already there. Everything
    else raises: AlreadyPublished when the name holds other bytes, InputError when the input is bad.
    An empty artifact is bad input, never a write: a build that produced nothing has failed.

Deliberately not:
    - It does not write, read or list. The store is the caller's; this is the decision in front of it.
    - It does not make the build reproducible. If identical sources produce different bytes, this
      reports the symptom every time; `deterministic_archive` is the cure.
    - It does not version, bump or rename. Choosing the next version is a release decision.
    - It does not keep history. Retaining superseded bytes is a retention policy with its own storage
      cost and its own owner.

Evidence:
    Failure class 3 (an artifact that does not describe what shipped). Named in a survey as "the
    refuse-to-rewrite half that the attestation module lacks entirely -- the write path has no existence
    check at all, so it will republish a version under its existing filename with different bytes and
    report success, while that filename is the consumer's cache key".
"""
from __future__ import annotations

from typing import Callable, Iterable, NamedTuple, Optional

from ground_rules.canonical import bytes_digest
from ground_rules.errors import EmptyInput, InputError, Unsatisfied
from ground_rules.require import require_sequence_not_str

__all__ = ["AlreadyPublished", "Decision", "WRITE", "SKIP", "PERMISSIVE", "check"]

#: The name is free, or is being deliberately replaced. Write it.
WRITE = "write"
#: The name already holds exactly these bytes. Do nothing; this is an idempotent retry.
SKIP = "skip"
#: Both actions leave the store holding the data. A refusal is an exception, not an action.
PERMISSIVE = frozenset({WRITE, SKIP})


class AlreadyPublished(Unsatisfied):
    """The name exists with different bytes.

    `.existing` and `.incoming` are digests, never the bytes: an error message is not a place to put an
    artifact, and the digests are what a human needs to confirm the two really differ.
    """

    def __init__(self, name: str, existing: str, incoming: str) -> None:
        super().__init__(
            f"{name} already exists with different content ({existing} on the store, {incoming} "
            "incoming); publish a new version rather than replacing one a consumer may have cached"
        )
        self.name = name
        self.existing = existing
        self.incoming = incoming


class Decision(NamedTuple):
    """What to do, and why -- so a log line can say 'skipped, identical' rather than nothing."""

    action: str
    name: str
    digest: str
    reason: str


def check(
    name: str,
    data: bytes,
    *,
    existing_digest: Callable[[str], Optional[str]],
    allow_replace: Iterable[str] = (),
) -> Decision:
    """Decide whether `data` may be written as `name`.

    `existing_digest(name)` returns the digest already stored under that name, or None if it is free.
    Taking a digest rather than the bytes means the check costs one metadata read instead of a download.

    Returns WRITE for a free name, SKIP when the stored digest already matches -- an idempotent retry,
    allowed silently, because failing it is what makes teams disable the check -- and raises
    AlreadyPublished when the name holds different bytes.

    `allow_replace` lists names that may be overwritten anyway, for the incident case: a credential baked
    into a release has to be replaced, and the replacement is deliberate. It is per-name on purpose. A
    boolean flag gets set once in a pipeline config and never unset, which removes the check entirely;
    naming the artifact means someone decided about *that* artifact. It is a list of names: a lone
    string raises, because `"thing" in "something"` would allow the wrong artifacts.

    Raises InputError for a blank name, `data` that is not bytes (hashing decoded text makes the digest
    depend on an encoding nobody recorded) and an `existing_digest` that cannot be called; EmptyInput
    for empty `data`.
    """
    if not isinstance(name, str) or not name.strip():
        raise InputError("name must be a non-empty string")
    if not isinstance(data, (bytes, bytearray)):
        raise InputError(
            f"expected bytes, got {type(data).__name__}; hashing decoded text makes the digest "
            "depend on an encoding nobody recorded"
        )
    if not data:
        raise EmptyInput("data is empty; a build that produced no bytes has failed, and is not published")
    if not callable(existing_digest):
        raise InputError("existing_digest must be a function of the name")
    allowed = require_sequence_not_str(allow_replace, what="allow_replace")
    if not all(isinstance(item, str) for item in allowed):
        raise InputError("allow_replace must hold names (strings)")
    replaceable = set(allowed)

    incoming = bytes_digest(bytes(data))
    existing = existing_digest(name)

    if existing is None:
        return Decision(WRITE, name, incoming, "the name is free")

    if existing == incoming:
        return Decision(SKIP, name, incoming, "already published with identical content")

    if name in replaceable:
        return Decision(
            WRITE,
            name,
            incoming,
            f"replacing {existing} by explicit allowance; consumers holding the old bytes will not "
            "refetch, so invalidate their caches",
        )

    raise AlreadyPublished(name, existing, incoming)
