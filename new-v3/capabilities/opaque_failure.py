"""Capability: report a failure by the SHAPE of what was attempted, never the identifier it was
attempted on -- and prove the identifier did not escape.

Design problem:
    An error message is the least-governed output a system has. It is formatted once and then copied
    everywhere: a log line, an alert email, a ticket, a crash aggregator, a third-party monitoring
    vendor, a screenshot in a chat. None of those inherit the access controls of the data that
    produced it. And when the thing being operated on *is* the sensitive value -- a person's address
    in a URL path, an account number in a key, a file path naming a subject -- then the natural,
    helpful error text exports it to all of them: "GET https://host/people/a.person@example.com
    failed". The message is good engineering and a disclosure at the same time.

    Three details make this harder than find-and-replace, and each is a separate way the identifier
    comes back after being removed:

    - `raise Clean("...") from exc` re-exports the original. The clean message is printed, and then
      "The above exception was the direct cause of" prints the dirty one underneath it. Severing the
      chain is a deliberate act -- and `from None` only half does it. It sets `__suppress_context__`,
      which stops `traceback` *printing* the original, but the original object stays reachable on
      `__context__`, where an error reporter that walks the chain itself rather than formatting it
      still finds the identifier. Not printed is not the same as not there.
    - The identifier travels encoded. An address in a path arrives as `%40` rather than `@`, a space
      as `%20`, a slash as `%2F`. A scan for the raw value passes an encoded leak.
    - Case and surrounding punctuation vary between where the value came from and where it lands.

    What replaces the identifier has to stay useful, or the next person deletes the whole mechanism
    to debug an incident. The shape is what is useful: `/people/{person}` says which route failed,
    which is the operational question, while naming nobody. A reader learns the same thing from the
    shape that they would from the full path, minus the one part they were never meant to have.

Shape:
    clean_raise(exc_type, shape, reason) -> NoReturn    (raises with the cause chain severed)
    free_of(text, values, *, labels=None) -> str        (the text, if it names none of them)
    LeakedIdentifier

Deliberately not:
    - It does not detect what is sensitive. The caller passes the values it already knows are
      identifiers; a guesser would miss the ones that matter and redact the ones that do not.
    - It does not redact or mask, and it does not rewrite the text. It verifies and refuses. A
      capability that silently repaired a leaky message would let leaky messages keep being written,
      and the next one would be constructed somewhere this never runs.
    - It does not log, print or exit, and it does not choose the exception class -- a caller's
      retryable/permanent split is its own and this must not flatten it.
    - It does not cover a value appearing in other encodings (base64, a hash, a different charset) or
      split across the message. It covers the raw and percent-encoded forms, case-insensitively, and
      claims nothing more.

Evidence:
    Failure class 4 (identity leaking into an artifact that outlives its access controls). Drawn from
    a read client whose error texts name only the route template -- `/people/{person}`,
    `/accounts/{account}/users/{id}` -- and which re-raises with a severed chain specifically because the
    underlying transport error carries the full URL, and that URL contains a person.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, NoReturn, Optional, Sequence, Type
from urllib.parse import quote

__all__ = ["LeakedIdentifier", "clean_raise", "free_of"]


class LeakedIdentifier(AssertionError):
    """A message about to be raised or logged contains an identifier it must not carry.

    An AssertionError subclass because it reports a defect in the calling code, not a condition of
    the data: the fix is to rewrite the message, never to handle this at run time.
    """


def clean_raise(exc_type: Type[BaseException], shape: str, reason: str) -> NoReturn:
    """Raise `exc_type(f"{shape}: {reason}")` with both the cause and the context chains severed.

    Call it from inside an `except` block. `shape` is the route or operation template -- the thing
    that failed, with its identifiers written as `{placeholders}` -- and `reason` says what went
    wrong in terms that name no value: "network error", "status 500", "answered for another key".

    Severing the chain is the part that is more than string formatting, because the exception being
    handled very often carries the full URL or key that `shape` exists to keep out of the log.
    `from None` alone is not enough: it suppresses the *display* of the original but leaves it on
    `__context__`. So the raise happens twice -- once to let the interpreter attach the context, then
    with that context cleared -- and `__context__` really is None by the time the caller sees it.
    """
    if not shape:
        raise ValueError("shape must name the operation that failed, e.g. '/people/{person}'")
    error = exc_type(f"{shape}: {reason}")
    try:
        raise error from None
    except BaseException:
        # The interpreter has just set error.__context__ to whatever was being handled. Clear it,
        # then raise the same object again: a re-raise of the exception already being handled does
        # not re-attach a context, so this one stays empty.
        error.__context__ = None
        raise error from None


def free_of(
    text: str,
    values: Iterable[Any],
    *,
    labels: Optional[Mapping[Any, str]] = None,
) -> str:
    """Return `text` unchanged if it names none of `values`; otherwise raise LeakedIdentifier.

    Each value is checked in its raw form and in its percent-encoded form, case-insensitively, so an
    address that reached the message as `a.person%40example.com` is caught as well as the plain one.
    Empty and whitespace-only values are skipped: they match every string and would make this
    useless.

    The exception names only *which* value leaked -- its label, or its position -- and never the
    value itself, because this error is logged by the same machinery as the message it is guarding.
    Pass `labels` to get a field name in that report instead of an index.

    Use it as a test assertion over every message a module can emit, and as a guard in the one place
    a message is handed to a logger. It is cheap enough for the second, and the second is what keeps
    it true as the module grows.
    """
    haystack = str(text).lower()
    leaked: Sequence[str] = [
        _label(value, index, labels)
        for index, value in enumerate(values)
        if _appears(value, haystack)
    ]
    if leaked:
        raise LeakedIdentifier(
            f"message carries {len(leaked)} identifier(s) it must not: {', '.join(leaked)}; "
            "report the shape of the operation instead of the value"
        )
    return text


def _appears(value: Any, haystack: str) -> bool:
    raw = str(value if value is not None else "").strip()
    if not raw:
        return False
    forms = {raw.lower(), quote(raw, safe="").lower()}
    return any(form in haystack for form in forms)


def _label(value: Any, index: int, labels: Optional[Mapping[Any, str]]) -> str:
    if labels:
        try:
            named = labels.get(value)
        except TypeError:  # an unhashable value cannot be a key; fall back to the index
            named = None
        if named:
            return str(named)
    return f"value #{index}"
