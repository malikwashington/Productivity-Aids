"""Capability: redact, then re-scan the RESULT -- and refuse to hand back the artifact if anything
survived.

Design problem:
    A redaction step takes text and removes the things that must not leave. It writes the output, and
    usually a manifest: how many spans were replaced, a hash of the result. That manifest proves a
    transform *ran*. It does not prove the output is clean, and those are different claims that look
    identical in a report.

    The gap matters because a redaction that silently no-ops is indistinguishable from a document that
    had nothing to redact. Both produce zero replacements and a valid output file. So any of these
    ships the original:

    - The token arrived in a different case, or re-wrapped across a line break between capture and
      render, so the pattern did not match.
    - A shorter token was replaced first and consumed part of a longer one, leaving the tail of the
      longer one in place -- `Ann` replaced inside `Ann Smith` leaves ` Smith`.
    - The token list was empty, or built from a field that was itself absent.
    - The caller redacted a copy and wrote the original.

    Re-scanning the output is the whole capability. It is cheap, it is the only thing that
    distinguishes "the transform ran" from "the output is clean", and it converts every one of those
    failures into a loud refusal at the moment it happens rather than a disclosure discovered later.

    Two details follow from the failure modes. Longest token first, so a prefix cannot shadow a longer
    match. And whitespace-tolerant, case-insensitive matching on both the redaction and the re-scan,
    because an artifact may be re-wrapped or re-cased between capture and render -- a re-scan stricter
    than the redaction would pass output the redaction missed.

    The exception exists to be uncatchable in practice: catching it and emitting the original is the
    exact fail-open this prevents, so it carries the survivors and says so.

Shape:
    RedactionFailed                               -- carries .survivors
    redact(text, tokens, placeholder) -> (text, count)
    redact_or_fail(text, tokens, placeholder) -> str
    survivors(text, tokens) -> list[str]

Deliberately not:
    - It does not discover what the forbidden tokens are. Detection is a separate, much harder job
      with its own false-negative profile; this enforces that the tokens you *named* are gone.
    - It does not write. Returning the text means the caller cannot write the original by accident
      while believing it wrote the redacted version.
    - It does not mask structurally -- no format-preserving replacement, no hashing to a stable
      pseudonym. Those change what downstream can do and belong in the caller's choice of placeholder.
    - It does not redact by pattern class (every email, every number). A pattern-based scan needs its
      own precision measurement; a named-token list is checkable, and that is what makes the re-scan
      conclusive.

Evidence:
    Failure class 4 (identity reaching an artifact that outlives its access controls). Drawn from a
    survey finding that a redaction tool wrote output and a manifest of counts and hashes, but nothing
    re-ran the span finder on the result -- "the manifest proves a transform ran, not that the output
    is clean" -- and that its unclassified columns defaulted to *keep* under a manifest attesting
    redaction.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Sequence, Tuple

__all__ = ["RedactionFailed", "redact", "redact_or_fail", "survivors"]


class RedactionFailed(Exception):
    """A forbidden token survived redaction.

    Catching this and emitting the original is the exact fail-open this capability exists to prevent.
    `.survivors` names which tokens are still present -- by token, so the caller can report *that*
    something survived without quoting the output, which is the thing that must not be logged.
    """

    def __init__(self, found: Sequence[str]) -> None:
        self.survivors = list(found)
        super().__init__(
            f"{len(self.survivors)} forbidden token(s) survived redaction; "
            "the artifact must not be released"
        )


def _pattern(token: str) -> str:
    """A whitespace-tolerant pattern for one token.

    Each run of whitespace in the token matches any run of whitespace in the text, because an artifact
    may be re-wrapped between capture and render -- a name split across a line break is still the
    name.
    """
    return r"\s+".join(re.escape(part) for part in token.split())


def _tokens(tokens: Iterable[str]) -> List[str]:
    """Clean, de-duplicated, longest first.

    Longest first is not cosmetic: replacing a shorter token before a longer one that contains it
    leaves the longer one's tail in the output, which is a partial redaction that reports success.
    """
    cleaned = {str(token).strip() for token in tokens if token and str(token).strip()}
    return sorted(cleaned, key=len, reverse=True)


def redact(text: str, tokens: Iterable[str], placeholder: str = "[redacted]") -> Tuple[str, int]:
    """Replace every occurrence of every token. Returns the text and how many replacements were made.

    The count is diagnostic only. It is explicitly not proof: zero replacements is what both a clean
    document and a completely broken redaction produce, which is why `redact_or_fail` exists.
    """
    out = str(text)
    total = 0
    for token in _tokens(tokens):
        out, hits = re.subn(_pattern(token), placeholder, out, flags=re.IGNORECASE)
        total += hits
    return out, total


def survivors(text: str, tokens: Iterable[str]) -> List[str]:
    """Which of `tokens` are still present in `text`, sorted. Empty when none are.

    Matching is case-insensitive and whitespace-tolerant, exactly as the redaction is. A re-scan
    stricter than the redaction would pass output that the redaction missed, which would make the
    check worse than useless -- it would certify the gap.
    """
    return sorted(
        token
        for token in _tokens(tokens)
        if re.search(_pattern(token), str(text), flags=re.IGNORECASE)
    )


def redact_or_fail(text: str, tokens: Iterable[str], placeholder: str = "[redacted]") -> str:
    """Redact, then re-scan the result. The re-scan is the capability.

    Returns the redacted text only if no token survives it. Raises RedactionFailed otherwise, naming
    the survivors.

    A placeholder that itself contains one of the tokens is refused: substituting it would reinsert
    the token on every replacement, and the re-scan would then correctly report that redaction failed
    for a reason nobody would guess from the output.
    """
    cleaned = _tokens(tokens)
    for token in cleaned:
        if re.search(_pattern(token), str(placeholder), flags=re.IGNORECASE):
            raise ValueError(
                "the placeholder contains a forbidden token; every replacement would reinsert it"
            )
    out, _ = redact(text, cleaned, placeholder)
    still_there = survivors(out, cleaned)
    if still_there:
        raise RedactionFailed(still_there)
    return out
