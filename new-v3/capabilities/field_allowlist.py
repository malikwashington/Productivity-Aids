"""Capability: screen the fields a caller controls against a declared allowlist -- rejecting what
is not on it, and recording what was asked for but not honoured.

Design problem:
    A request arrives over two channels with different trust. Identity comes from a channel the
    caller cannot forge -- a gateway authorizer, a signed header, a session the server resolved, a
    verified webhook envelope. Parameters come from the body, which the caller writes entirely.

    The failure is in how the body is handled, and it has two halves that look unrelated and are the
    same mistake:

    - **Ignoring unknown fields.** The standard, permissive choice, and it leaves a loaded weapon in
      the code. Today the handler reads identity from the authorizer and ignores `email` in the body,
      so the extra field is harmless. Then someone adds a feature, writes `body.get("email")` because
      the field is right there in the sample payloads, and that single line is now an authentication
      bypass that no test covers and no reviewer notices, because nothing about the diff looks like
      auth. Rejecting the field outright means that line can never be written against real traffic:
      the request that carries it fails before anyone can read it. The protection is not that the
      field is unused -- it is that the field cannot arrive.

      Crucially, rejection must not depend on whether the value *matches* the trusted channel. It is
      the channel that confers trust, not the content, and a body field that happens to agree with
      the authorizer is still a field the caller chose.

    - **Silently ignoring fields you must accept.** Protocol compatibility often forces a server to
      accept fields it will not honour -- a standard endpoint whose spec includes `scope` and
      `client_id` when the server derives both from its own registration record. Dropping them on the
      floor means a client asks for one scope, is issued another, and has no way to discover the
      divergence; every investigation starts from the false premise that the request was honoured.
      Accepting them while recording what was requested makes the divergence visible in a log line
      instead of a support ticket six months later.

    So: three categories rather than two. Honoured, tolerated-and-recorded, and refused -- with the
    refusal naming the offending fields so the caller can fix their request in one round trip.

Shape:
    IDENTITY_FIELDS                                     -- the usual identity-shaped names
    Screened(honoured, requested)
    RejectedFields                                      -- carries .fields
    screen(body, *, honoured, tolerated=()) -> Screened

Deliberately not:
    - It does not authenticate, and it does not look at the trusted channel at all. Its whole premise
      is that identity was established elsewhere; mixing the two would recreate the confusion.
    - It does not validate types, ranges or formats of the fields it lets through. An allowlist is
      about which fields may exist; a schema is about what they may contain, and the kit has a schema
      validator for that.
    - It does not log. It returns `requested` so the caller can put those values in whatever
      structured log line it already emits, with its own trace id.
    - It does not coerce, default or rename. What the caller sent, under the name they sent it, is
      what comes back -- so a mismatch between the handler's expectations and the wire is visible.

Evidence:
    Failure class 6 (trusting a channel that does not carry the guarantee). Drawn from a token-relay
    endpoint sitting behind a gateway authorizer, which accepts exactly one field in the body and
    rejects every other -- `id_token`, `email`, `sub`, `user_id` explicitly named -- with the comment
    that the authorizer is the single source of truth, and which accepts the standard endpoint's
    `client_id` and `scope` "for wire compatibility and IGNORED: the row decides both", logging them
    as `requested_client_id` and `requested_scope`.
"""
from __future__ import annotations

from typing import Any, Dict, FrozenSet, Iterable, Mapping, NamedTuple

__all__ = ["IDENTITY_FIELDS", "Screened", "RejectedFields", "screen"]

#: Field names that assert who the caller is. None of these may ever be honoured from a channel the
#: caller controls -- which is why putting one in `honoured` is treated as a programming error rather
#: than a configuration choice. Extend it for your own domain's identity-bearing names.
IDENTITY_FIELDS: FrozenSet[str] = frozenset(
    {
        "id_token",
        "access_token",
        "subject_token",
        "email",
        "mail",
        "upn",
        "sub",
        "user",
        "user_id",
        "username",
        "user_name",
        "principal",
        "principal_id",
        "actor",
        "on_behalf_of",
        "impersonate",
        "role",
        "roles",
        "groups",
        "scope_override",
        "tenant",
        "tenant_id",
        "account_id",
        "is_admin",
    }
)


class Screened(NamedTuple):
    """The fields that will affect behaviour, and the ones recorded but not honoured.

    `requested` exists to be logged. Emitting it under a `requested_*` prefix is what turns "the
    server quietly did something else" into a line an engineer can find.
    """

    honoured: Dict[str, Any]
    requested: Dict[str, Any]


class RejectedFields(ValueError):
    """The caller sent fields that are neither honoured nor tolerated.

    `.fields` is the sorted list of offending names, so the caller can name them in a 400 response.
    Echoing the names is safe and useful; echoing their *values* is not, and this never carries them.
    """

    def __init__(self, fields: Iterable[str], allowed: Iterable[str]) -> None:
        self.fields = sorted(fields)
        self.allowed = sorted(allowed)
        super().__init__(
            f"unexpected field(s) in caller-controlled input: {', '.join(self.fields)}; "
            f"only {', '.join(self.allowed) or 'nothing'} may be sent"
        )


def screen(
    body: Mapping[str, Any],
    *,
    honoured: Iterable[str],
    tolerated: Iterable[str] = (),
) -> Screened:
    """Split `body` into honoured and merely-recorded fields, or raise on anything else.

    `honoured` names the fields that actually change what the server does. `tolerated` names fields
    accepted only for protocol compatibility and deliberately not acted on -- they come back in
    `requested` so the caller can log the divergence between what was asked and what was done.

    Raises RejectedFields for any other key, carrying their names. Raises ValueError when `honoured`
    contains an identity-shaped name, because that is a defect in the handler rather than a bad
    request: it would make the caller's own claim about who they are into an input, and no amount of
    downstream checking recovers from that. Put such a field in `tolerated` if the wire format
    requires it to be accepted.
    """
    honoured_names = set(honoured)
    tolerated_names = set(tolerated)

    unsafe = honoured_names & IDENTITY_FIELDS
    if unsafe:
        raise ValueError(
            f"{', '.join(sorted(unsafe))} cannot be honoured from caller-controlled input: "
            "identity comes from the trusted channel. List it in `tolerated` if the wire format "
            "requires accepting it, so it is recorded and ignored rather than obeyed."
        )
    both = honoured_names & tolerated_names
    if both:
        raise ValueError(
            f"{', '.join(sorted(both))} cannot be both honoured and tolerated; "
            "a field is either acted on or recorded and ignored"
        )

    present = set(body)
    unexpected = present - honoured_names - tolerated_names
    if unexpected:
        raise RejectedFields(unexpected, honoured_names | tolerated_names)

    return Screened(
        honoured={name: body[name] for name in body if name in honoured_names},
        requested={name: body[name] for name in body if name in tolerated_names},
    )
