"""Capability: get idempotence for a remote that offers none -- and refuse to retry a write whose
outcome you do not know.

Design problem:
    An automated job has to register things with a remote system: a catalog entry per artifact, a
    listing per service, a record per deployment. Two properties of that remote, each ordinary on its
    own, combine into a trap:

    - **The create endpoint is not idempotent.** Posting twice creates two records. There is no
      natural key, no upsert, no `If-None-Match`.
    - **The read endpoints are not available to the job.** They sit behind a stronger auth than the
      write path -- interactive SSO, a different scope, a human-held token -- so the job physically
      cannot ask "does this already exist?" before creating it. This is more common than it sounds,
      because read access is usually scoped to people and write access to service accounts.

    With both true, the job has no way to be idempotent against the remote, so it must become
    idempotent against itself: a local ledger, committed alongside the work, keyed by the *natural
    identity* of the thing rather than by any id the remote minted. That ledger is the only dedupe
    mechanism in the system, which makes how it handles failure the entire design.

    And the failure that matters is the window. The job posts, the remote creates the record, and
    then the job dies before writing the ledger -- a timeout on the response, a cancelled run, a
    crashed step. Now the ledger says "not submitted" and the remote says otherwise. On the next run,
    the obvious behaviour -- retry anything not recorded as done -- creates the duplicate. The whole
    ledger achieves nothing precisely when it is needed.

    So an attempt has to be recorded *before* the request goes out, giving three states instead of
    two. Not attempted, attempted-outcome-unknown, and confirmed-with-the-remote's-id. An unknown
    entry is then never retried automatically: it is surfaced for a human or for a read through the
    gated API, because against a non-idempotent endpoint the safe response to uncertainty is to stop.

    This is the mirror of a leased claim, and the asymmetry inverts. There, an unknown claim resolves
    to "busy, retry", because retrying costs a redelivery and skipping loses an event. Here an unknown
    submission resolves to "stop and ask", because retrying creates a duplicate record that someone
    has to find and delete by hand. The cheap error is the opposite one, so the default is too.

Shape:
    ABSENT / UNKNOWN / CONFIRMED
    Entry(key, state, remote_id, attempts)
    Ledger(entries=None)
      .state(key)                   -> one of the three
      .begin(key)                   -> Entry; call BEFORE the request
      .confirm(key, remote_id)      -> Entry; call after a successful response
      .pending()                    -> entries needing human reconciliation
      .to_submit(keys)              -> the keys that may safely be sent
      .as_dict() / from_dict()      -> plain data for committing to the repo

Deliberately not:
    - It does not perform the request, and it does not persist itself. Serialising to a file and
      committing it is the caller's, because "committed alongside the work" is what makes the ledger
      trustworthy and no library can arrange that.
    - It does not retry, ever, for any state. `to_submit` tells you what may be sent; sending is the
      caller's.
    - It does not resolve an unknown entry. Resolving requires the read access the job does not have;
      pretending otherwise is the bug.
    - It does not generate keys. The natural identity of the thing -- the tuple that means "the same
      record" to a human -- is domain knowledge, and a key derived from a generated id would make the
      ledger useless on the second run.

Evidence:
    Failure class 1 (a silent wrong result -- a duplicate record nobody notices) and class 5. Drawn
    from a CI job syncing a repository's artifacts into an enterprise registry, where "the submit
    endpoint is NOT idempotent and its read/list endpoints are OIDC-gated (a keyed CI job cannot ask
    'does this already exist?'), so persisting the returned uuid here is the ONLY way CI can dedupe",
    keyed by `(service_type, environment, id)`.
"""
from __future__ import annotations

from typing import Any, Dict, Hashable, Iterable, List, Mapping, NamedTuple, Optional, Tuple

__all__ = ["ABSENT", "UNKNOWN", "CONFIRMED", "Entry", "Ledger", "UnknownSubmission"]

#: Never sent. Safe to send.
ABSENT = "absent"
#: Sent, outcome unrecorded. NOT safe to send again -- the remote may hold a record already.
UNKNOWN = "unknown"
#: Sent and acknowledged; the remote's id is held.
CONFIRMED = "confirmed"


class UnknownSubmission(RuntimeError):
    """An operation was attempted on a key whose previous submission has an unknown outcome.

    The only honest resolutions are a human check or a read through the gated API. Raised rather than
    returned because every caller path that hits this must stop; a return value invites a caller that
    carries on.
    """


class Entry(NamedTuple):
    """One key's record. `attempts` counts requests sent, which is the duplicate-risk indicator."""

    key: Hashable
    state: str
    remote_id: Optional[str] = None
    attempts: int = 0


class Ledger:
    """What this job has sent, and what came back.

    Construct empty for a first run, or from `from_dict` for a committed ledger. Instances are
    mutated in place by `begin` and `confirm`, which mirrors how the caller uses them: mutate, then
    serialise and commit.
    """

    def __init__(self, entries: Optional[Mapping[Hashable, Entry]] = None) -> None:
        self._entries: Dict[Hashable, Entry] = dict(entries or {})

    # ------------------------------------------------------------------ reading

    def state(self, key: Hashable) -> str:
        """ABSENT, UNKNOWN or CONFIRMED for `key`."""
        entry = self._entries.get(key)
        return ABSENT if entry is None else entry.state

    def entry(self, key: Hashable) -> Optional[Entry]:
        return self._entries.get(key)

    def remote_id(self, key: Hashable) -> Optional[str]:
        """The remote's id for a confirmed key, else None.

        None for an UNKNOWN key too: the remote may well have minted an id, but this job never
        learned it, and returning None says exactly that.
        """
        entry = self._entries.get(key)
        return entry.remote_id if entry and entry.state == CONFIRMED else None

    def to_submit(self, keys: Iterable[Hashable]) -> List[Hashable]:
        """Those of `keys` that have never been sent, in the order given.

        Confirmed keys are skipped because they are done. Unknown keys are skipped because sending
        them again is the duplicate this exists to prevent -- they come back from `pending()` instead,
        and a run that ignores `pending()` will quietly under-report rather than over-create.
        """
        return [key for key in keys if self.state(key) == ABSENT]

    def pending(self) -> List[Entry]:
        """Every entry whose outcome is unknown, sorted by key, for human reconciliation.

        A run that finds any of these should say so loudly and exit non-zero. They do not resolve
        themselves, and each one is a possible duplicate already sitting in the remote system.
        """
        return sorted(
            (entry for entry in self._entries.values() if entry.state == UNKNOWN),
            key=lambda entry: repr(entry.key),
        )

    def confirmed(self) -> List[Entry]:
        return sorted(
            (entry for entry in self._entries.values() if entry.state == CONFIRMED),
            key=lambda entry: repr(entry.key),
        )

    # ------------------------------------------------------------------ writing

    def begin(self, key: Hashable) -> Entry:
        """Record that a request for `key` is about to be sent. **Call this before sending.**

        Calling it after the response is the bug: a crash in between then leaves the ledger claiming
        nothing was sent, and the next run duplicates the record. Written first, a crash leaves an
        UNKNOWN entry, which is the truth and is actionable.

        Raises UnknownSubmission when the key is already UNKNOWN, and ValueError when it is already
        CONFIRMED -- re-sending a confirmed key is a straightforward duplicate.
        """
        state = self.state(key)
        if state == UNKNOWN:
            raise UnknownSubmission(
                f"{key!r} was already sent once with no recorded outcome; it must be reconciled "
                "against the remote by hand before anything else is sent for it"
            )
        if state == CONFIRMED:
            raise ValueError(
                f"{key!r} is already confirmed as {self.remote_id(key)!r}; sending it again would "
                "create a duplicate record"
            )
        entry = Entry(key=key, state=UNKNOWN, remote_id=None, attempts=1)
        self._entries[key] = entry
        return entry

    def confirm(self, key: Hashable, remote_id: str) -> Entry:
        """Record the id the remote returned, moving `key` to CONFIRMED.

        Raises ValueError when `key` was never begun -- a confirmation with no attempt behind it means
        the caller skipped `begin`, which removes the crash-window protection -- and when `remote_id`
        is empty, since a confirmation that carries no id cannot support any later operation and is
        indistinguishable from an unknown outcome.
        """
        if not str(remote_id or "").strip():
            raise ValueError(
                f"a confirmation for {key!r} must carry the id the remote returned; without it the "
                "entry cannot be told apart from an unknown outcome"
            )
        existing = self._entries.get(key)
        if existing is None:
            raise ValueError(
                f"{key!r} was confirmed without being begun; call begin() before sending so a crash "
                "between the request and the confirmation leaves an unknown entry rather than none"
            )
        entry = existing._replace(state=CONFIRMED, remote_id=str(remote_id).strip())
        self._entries[key] = entry
        return entry

    def resolve(self, key: Hashable, remote_id: Optional[str]) -> Entry:
        """Settle an UNKNOWN entry by hand, after someone actually looked.

        `remote_id` names the record found in the remote, or None when the check showed there is no
        record -- which returns the key to ABSENT so the next run may legitimately send it. This is
        the only path out of UNKNOWN, and it is deliberately manual: nothing here can look.
        """
        if self.state(key) != UNKNOWN:
            raise ValueError(f"{key!r} is not awaiting reconciliation; its state is {self.state(key)}")
        if remote_id is None:
            self._entries.pop(key, None)
            return Entry(key=key, state=ABSENT, remote_id=None, attempts=0)
        return self.confirm(key, remote_id)

    # ------------------------------------------------------------------ serialising

    def as_dict(self) -> Dict[str, Any]:
        """Plain data for committing. Keys are rendered as lists so a tuple key survives JSON."""
        return {
            "entries": [
                {
                    "key": list(entry.key) if isinstance(entry.key, tuple) else entry.key,
                    "state": entry.state,
                    "remote_id": entry.remote_id,
                    "attempts": entry.attempts,
                }
                for entry in sorted(self._entries.values(), key=lambda e: repr(e.key))
            ]
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Ledger":
        """Rebuild from `as_dict` output. A list key is read back as a tuple."""
        entries: Dict[Hashable, Entry] = {}
        for raw in data.get("entries", []):
            key: Hashable = tuple(raw["key"]) if isinstance(raw["key"], list) else raw["key"]
            state = raw.get("state", UNKNOWN)
            if state not in (ABSENT, UNKNOWN, CONFIRMED):
                raise ValueError(f"unknown ledger state {state!r} for {key!r}")
            entries[key] = Entry(
                key=key,
                state=state,
                remote_id=raw.get("remote_id"),
                attempts=int(raw.get("attempts", 0)),
            )
        return cls(entries)
