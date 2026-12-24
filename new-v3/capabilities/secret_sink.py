"""At a non-log sink, fail on a resolved secret rather than masking it.

Capability
    Check a value about to leave the process by a non-log route -- a URL, an
    upload, an attachment, a command line -- against the set of secrets this
    process actually resolved, and raise rather than substitute a mask.

Design problem
    Redacting at the logging sink is the right answer for logs, and it is exactly
    the wrong answer everywhere else.  A log line with a token masked is a log
    line that did its job.  A *URL* with a token masked is a request that will
    fail, or worse, succeed against the wrong thing -- and in both cases the
    author never learns they put a credential in a URL, because the mask made it
    look handled.

    Pattern-based redaction has a second limit that matters more at a non-log
    sink: it can only recognise shapes it was taught.  It does not know what
    *this* process resolved from its secret store a moment ago, which is the one
    set that is certainly sensitive and the one set most likely to be an
    unremarkable-looking string.

    So the rule inverts at the boundary.  At a log sink: mask and continue.  At
    any other sink: raise, name the sink, name which secret by *key*, and never
    reproduce the value -- including in the exception, which will itself be
    logged.

Shape
    Vault() -- records what was resolved, by key
    check_outbound(value, *, vault, sink) -> None   (raises on a hit)
    scrub_for_log(value, *, vault) -> str           (masks, for log sinks only)

Deliberately not
    Does not resolve or fetch a secret.  Does not mask at a non-log sink --
    silently substituting a mask is the defect.  Does not put a secret value in
    the exception message.  Does not try to recognise secrets by pattern: the
    vault is the authority, and a caller wanting pattern matching should combine
    this with one rather than hide it here.

Evidence
    Failure class 4 (identity in artifacts that outlive their access controls)
    and class 6.  Observed where a sink-level redactor masked a token in a
    navigation URL, so the credential reached the destination and the author
    never learned it had been included.
"""

from __future__ import annotations

from typing import Iterable, List, Mapping, NamedTuple, Tuple

MASK = "***"

LOG = "log"


class SecretInSink(ValueError):
    """A resolved secret reached a sink that is not a log.  No value is reproduced."""


class Hit(NamedTuple):
    key: str
    sink: str


class Vault:
    """The set of secret values this process actually resolved, keyed by name.

    Keyed, because the finding has to say *which* secret without saying what it
    is.  Values are held to compare against, never emitted.
    """

    def __init__(self) -> None:
        self._by_key: dict = {}

    def record(self, key: str, value: str) -> str:
        """Record a resolved secret and return it, so this sits on the resolve path."""
        if not key:
            raise ValueError("a resolved secret must be recorded under a key")
        if not isinstance(value, str) or not value:
            raise ValueError("a resolved secret must be a non-empty string")
        if len(value) < 4:
            raise ValueError(
                "refusing to track a value shorter than 4 characters: it would match "
                "ordinary text and turn every sink check into a false positive"
            )
        self._by_key[key] = value
        return value

    @property
    def keys(self) -> Tuple[str, ...]:
        return tuple(sorted(self._by_key))

    def __len__(self) -> int:
        return len(self._by_key)

    def hits(self, text: str) -> Tuple[str, ...]:
        """Keys whose resolved value appears in ``text``."""
        if not isinstance(text, str):
            return ()
        return tuple(
            sorted(key for key, value in self._by_key.items() if value in text)
        )

    def mask(self, text: str) -> str:
        """Replace every resolved value with a mask.  For log sinks only."""
        if not isinstance(text, str):
            return text
        # Longest first, so a secret that contains another is masked whole.
        for value in sorted(self._by_key.values(), key=len, reverse=True):
            text = text.replace(value, MASK)
        return text


def check_outbound(value: str, *, vault: Vault, sink: str) -> str:
    """Raise if a resolved secret is about to leave by a non-log route.

    Returns the value unchanged when it is clean, so this can sit inline on the
    call that sends it -- a check that has to be remembered separately is a check
    that will be forgotten at the one sink that matters.
    """
    if not sink:
        raise ValueError("the sink must be named; a finding has to say where")
    if sink == LOG:
        raise ValueError(
            "use scrub_for_log for a log sink; raising there stops the logging that "
            "would have shown the problem"
        )

    found = vault.hits(value)
    if found:
        raise SecretInSink(
            "secret(s) %s would leave by sink %r; refusing. No value is reproduced "
            "here, because this message will itself be logged"
            % (", ".join(found), sink)
        )
    return value


def scrub_for_log(value: str, *, vault: Vault) -> str:
    """Mask every resolved secret.  Correct at a log sink, wrong anywhere else."""
    return vault.mask(value)


def audit_sinks(
    values: Mapping[str, str], *, vault: Vault
) -> Tuple[Hit, ...]:
    """Check several sink/value pairs at once and report every hit.

    For a preflight over a batch of outbound values, where raising on the first
    one would hide the rest.
    """
    hits: List[Hit] = []
    for sink in sorted(values):
        if sink == LOG:
            continue
        for key in vault.hits(values[sink]):
            hits.append(Hit(key, sink))
    return tuple(hits)


def require_clean_sinks(values: Mapping[str, str], *, vault: Vault) -> None:
    """Raise listing every sink carrying a resolved secret, by key."""
    hits = audit_sinks(values, vault=vault)
    if hits:
        lines = "\n".join("  %s would leave by %r" % (hit.key, hit.sink) for hit in hits)
        raise SecretInSink(
            "%d resolved secret(s) reach a non-log sink:\n%s" % (len(hits), lines)
        )
