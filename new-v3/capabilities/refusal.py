"""Capability: a refusal that carries the facts and no prose, so each surface writes its own sentence
instead of inheriting another surface's vocabulary.

Design problem:
    A shared library refuses things: a claim is held by someone else, a quota is spent, a record is
    locked, a version is superseded. It raises, and the natural thing is to put a helpful message in
    the exception. That message then ships to every caller, and the callers are not alike.

    The same refusal reaches an interactive tool that should say "this graph is being loaded by
    another submission -- run `status` to watch it", an automated feed that should say "held by tag
    `nightly`, retry after it releases", an HTTP API that should return a code and a structured body,
    and a log line that should be greppable and name nobody. One sentence cannot be all four. What
    happens instead is that whichever caller was written first supplies the wording, and afterwards:

    - **Every other surface inherits the wrong vocabulary.** The API returns a message telling a
      machine to run a CLI command. The log line contains a suggestion meant for a human. These read
      as minor awkwardness and are actually a library publishing one consumer's interface to all the
      others.
    - **Surfaces start parsing the message to work out what happened.** Because the facts they need --
      who holds it, until when -- are only available as English inside the string. A regex over an
      error message becomes load-bearing, and then the message cannot be improved without breaking a
      caller.
    - **The message leaks what one surface may show and another may not.** The holder's identity is
      fine in an internal tool and not in a public API response, and a single baked sentence cannot
      make that distinction.

    So the refusal carries structured facts -- a stable reason code and the specific values -- and no
    user-facing sentence at all. Each surface renders from the facts. The library's job is to know
    *that* it refused and *why*; the sentence belongs to whoever is speaking.

    The reason code has to be from a closed set, because an open one is a message string wearing a
    costume: callers would branch on strings nobody declared, and a typo would route to no branch at
    all rather than failing.

Shape:
    Refused                                        -- the exception; .reason, .facts
      .fact(name)                                  -> one fact, or raise
    Reasons(codes)                                 -- the closed set of reason codes
      .refuse(code, **facts)                       -> Refused, ready to raise
    render(refusal, templates)                     -> one surface's sentence

Deliberately not:
    - It does not write any message. `str(refusal)` is the reason code and the fact names -- useful in
      a traceback, deliberately not a sentence, so nothing is tempted to show it to a person.
    - It does not decide which facts a surface may show. Rendering is per surface and so is that
      judgement; the refusal carries what is true and the template chooses what to say.
    - It does not retry, back off or classify as retryable. Whether a refusal is worth retrying
      depends on the reason, and the caller owns that table.
    - It does not localise. A template per surface is the hook; translation plugs in there.

Evidence:
    Failure class 4 (one consumer's interface leaking into every other) and class 1. Drawn from a
    load journal whose refusal is "an exception carrying the holder rather than a message", on the
    stated grounds that "the producer-facing wording belongs to the surface: one path's refusal names
    the tool to call next and the other's names a tag. A journal that composed either would publish
    one surface's vocabulary to the other, so it reports the FACT (held, by whom) and the surface
    writes the sentence."
"""
from __future__ import annotations

from typing import Any, Dict, FrozenSet, Iterable, Mapping

__all__ = ["Refused", "Reasons", "render"]


class Refused(Exception):
    """A refusal: a stable reason code plus the facts behind it. No user-facing prose.

    `str()` renders as `reason(fact=value, ...)` -- readable in a traceback and obviously not a
    sentence, which is the point. A surface that shows this to a person has visibly skipped the
    rendering step, rather than quietly shipping someone else's wording.
    """

    def __init__(self, reason: str, facts: Mapping[str, Any]) -> None:
        self.reason = reason
        self.facts: Dict[str, Any] = dict(facts)
        rendered = ", ".join(f"{name}={value!r}" for name, value in sorted(self.facts.items()))
        super().__init__(f"{reason}({rendered})")

    def fact(self, name: str) -> Any:
        """One fact by name, or KeyError.

        Going through this rather than indexing `facts` gives a surface a clear failure when the
        library stops supplying a fact it used to -- instead of a template silently rendering `None`
        into a sentence that reads as if it knew.
        """
        if name not in self.facts:
            raise KeyError(
                f"refusal {self.reason!r} carries no fact {name!r}; "
                f"it carries: {', '.join(sorted(self.facts)) or 'nothing'}"
            )
        return self.facts[name]


class Reasons:
    """The closed set of reason codes a component may refuse with.

    Closed because an open set is a message string in disguise: callers would branch on codes nobody
    declared, and a typo would match no branch and fall through to whatever the default is. Declaring
    them also gives every surface a list to be exhaustive against.
    """

    def __init__(self, codes: Iterable[str]) -> None:
        self.codes: FrozenSet[str] = frozenset(codes)
        if not self.codes:
            raise ValueError("declare at least one reason code")
        bad = sorted(code for code in self.codes if not code or " " in code)
        if bad:
            raise ValueError(
                f"reason codes must be single tokens so they can be branched on and counted: {bad}"
            )

    def refuse(self, code: str, **facts: Any) -> Refused:
        """Build a Refused for `code` with `facts`. Raise the result; this only constructs it.

        Returning rather than raising keeps the traceback rooted at the caller's `raise`, which is
        where the refusal actually happened -- a helper that raised would put itself in every
        traceback and obscure the line that mattered.
        """
        if code not in self.codes:
            raise ValueError(
                f"{code!r} is not a declared reason; declared: {', '.join(sorted(self.codes))}"
            )
        return Refused(code, facts)


def render(refusal: Refused, templates: Mapping[str, str]) -> str:
    """One surface's sentence for `refusal`, from its own template table.

    Templates use `str.format` field names matching the facts: `"held by {holder} until {expires}"`.
    Each surface keeps its own table, which is how the interactive tool names the next command and
    the feed names a tag without either knowing about the other.

    Raises KeyError when the surface has no template for this reason -- a surface that has not
    decided what to say about a refusal it can receive should fail in its own tests, not fall back to
    a generic sentence that tells the user nothing. Raises KeyError too when a template names a fact
    the refusal does not carry, rather than rendering an empty field.
    """
    if refusal.reason not in templates:
        raise KeyError(
            f"this surface has no wording for refusal {refusal.reason!r}; "
            f"it handles: {', '.join(sorted(templates)) or 'nothing'}"
        )
    try:
        return templates[refusal.reason].format(**refusal.facts)
    except KeyError as error:
        raise KeyError(
            f"the template for {refusal.reason!r} names {error.args[0]!r}, which the refusal does "
            f"not carry; it carries: {', '.join(sorted(refusal.facts)) or 'nothing'}"
        ) from error
