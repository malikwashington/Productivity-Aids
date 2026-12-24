"""Capability: a closed catalogue that is the ONLY constructor of a classified problem, with user
wording held as literals so no value can be interpolated into a message.

Design problem:
    Every system reports problems, and the ad-hoc way produces four defects that compound.

    - **Codes nobody declared.** A raise site invents `"INVALID_RANGE"` because `"INVALID_VALUE"` felt
      imprecise. Callers branch on strings; the new one matches no branch and falls through to whatever
      the default is, which is usually "unknown error, 500". The code looks like an enum and is a
      typo-shaped free-text field.
    - **Severity decided at the raise site.** The same condition is a warning in one path and an error in
      another, because two authors made the call independently. A caller cannot tell whether a problem
      blocks, so it treats everything as blocking or nothing as.
    - **Values interpolated into user wording.** `f"value {amount} is out of range"` ships the input back
      to the user and into the log -- and when the input is the sensitive thing, into every downstream
      system that touches the message. The wording has to be a literal with no slot, and the specifics go
      in structured fields beside it.
    - **No reconciliation.** The catalogue, the raise sites and the user-facing explanation drift apart:
      codes declared and never raised, codes raised and never declared, codes with no explanation. Each
      is invisible without a three-way check, and the second is the one that reaches a user.

    So the catalogue is the sole constructor. A code that is not declared cannot be built, which makes the
    typo a startup error instead of a runtime fall-through. Severity and HTTP status come from the
    declaration, not the call. The message is a literal. And the three-way reconciliation is a function,
    because a two-way one always leaves one direction open.

    One deliberate asymmetry: a non-error carries no HTTP status at all. An informational note that has a
    status can be returned as one by a handler that treats status as presence, and then an explanation
    fails the request it was explaining.

Shape:
    ERROR / WARNING / INFO
    Declared(severity, message, http_status=None, reserved=False)
    Issue(code, severity, message, path, detail)
    Catalogue(declarations)
      .raise_for(code, path="", **detail) -> Issue        the only way to build one
      .blocking(issues) -> list[Issue]
      .status_for(issues) -> int | None
    reconcile(catalogue, raised, explained) -> list[str]

Deliberately not:
    - It does not raise. `raise_for` builds an Issue the caller returns or raises, because a problem is
      usually one of many collected before anything is thrown.
    - It does not render a message with values. That is the defect; detail travels in structured fields.
    - It does not scan source for raise sites. `reconcile` takes the set; collecting it is the caller's
      (a grep, an AST pass, or a test that exercises every path).
    - It does not define severity policy. What blocks is declared per code; whether a warning should
      eventually block is a product decision.

Evidence:
    Failure class 1 and class 4. Named in a survey as a capability with no counterpart anywhere in the
    estate: "a code registry that is the only constructor of a classified record; non-errors carry no
    status so they cannot fail a request; user messages are literals with no interpolation slot; a
    reserved field; and a three-way reconciliation (catalogue, raise-sites, user-facing explanation)."
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set

__all__ = [
    "ERROR",
    "WARNING",
    "INFO",
    "SEVERITIES",
    "Declared",
    "Issue",
    "Catalogue",
    "UndeclaredCode",
    "reconcile",
]

#: Blocks the operation.
ERROR = "error"
#: Does not block; shows on a readiness check or a report.
WARNING = "warning"
#: Explains a result -- notably an empty one -- and must never block.
INFO = "info"

SEVERITIES: Sequence[str] = (ERROR, WARNING, INFO)


class UndeclaredCode(KeyError):
    """A code that is not in the catalogue was used.

    Raised rather than accepted, which turns a typo into a loud failure instead of a string that matches
    no caller's branch and falls through to the default.
    """

    def __init__(self, code: str, known: Iterable[str]) -> None:
        self.code = code
        super().__init__(
            f"{code!r} is not declared in the catalogue; declare it rather than inventing a code "
            f"no caller branches on. Declared: {', '.join(sorted(known)) or 'nothing'}"
        )


class Declared(NamedTuple):
    """One code's declaration: what it means, how severe it is, and what to tell a person.

    `message` is a literal with no interpolation slot, deliberately. `http_status` must be None for a
    non-error: an informational note carrying a status can be returned as one by a handler that treats
    status as presence, and then the explanation fails the request it was explaining.

    `reserved` marks a code that is declared but not yet in use -- so reconciliation can tell "planned"
    from "dead", which are different conversations.
    """

    severity: str
    message: str
    http_status: Optional[int] = None
    reserved: bool = False


class Issue(NamedTuple):
    """One reported problem. Built only through a Catalogue.

    `detail` carries the specifics as structured fields. They are never merged into `message`, which is
    what keeps an input value out of the user-facing string and out of every log that copies it.
    """

    code: str
    severity: str
    message: str
    path: str = ""
    detail: Dict[str, Any] = {}

    @property
    def blocks(self) -> bool:
        return self.severity == ERROR


class Catalogue:
    """The closed set of codes, and the only constructor of an Issue."""

    def __init__(self, declarations: Mapping[str, Declared]) -> None:
        if not declarations:
            raise ValueError("declare at least one code")
        for code, declared in declarations.items():
            if declared.severity not in SEVERITIES:
                raise ValueError(
                    f"{code}: severity {declared.severity!r} is not one of {', '.join(SEVERITIES)}"
                )
            if not str(declared.message).strip():
                raise ValueError(f"{code}: a declaration needs user-facing wording")
            if "{" in declared.message or "%s" in declared.message:
                raise ValueError(
                    f"{code}: the message carries an interpolation slot; wording is a literal and "
                    "specifics travel in detail fields, or an input value ends up in every log"
                )
            if declared.severity != ERROR and declared.http_status is not None:
                raise ValueError(
                    f"{code}: a non-error must carry no HTTP status, or a handler that treats status "
                    "as presence will fail the request this was explaining"
                )
        self.declarations: Dict[str, Declared] = dict(declarations)

    @property
    def codes(self) -> Set[str]:
        return set(self.declarations)

    def raise_for(self, code: str, *, path: str = "", **detail: Any) -> Issue:
        """Build the Issue for `code`. The only way to make one.

        Severity and wording come from the declaration, not from the call site, so the same condition
        cannot be a warning in one path and an error in another.

        Raises UndeclaredCode for an unknown code, and ValueError for a reserved one -- a code declared
        but not yet in use being raised means the declaration and the implementation disagree about
        whether it is ready.
        """
        if code not in self.declarations:
            raise UndeclaredCode(code, self.codes)
        declared = self.declarations[code]
        if declared.reserved:
            raise ValueError(
                f"{code} is declared reserved and must not be raised yet; clear the flag when the "
                "behaviour it describes actually exists"
            )
        return Issue(
            code=code,
            severity=declared.severity,
            message=declared.message,
            path=path,
            detail=dict(detail),
        )

    def blocking(self, issues: Iterable[Issue]) -> List[Issue]:
        """Just the issues that block, in the order given."""
        return [issue for issue in issues if issue.blocks]

    def status_for(self, issues: Iterable[Issue]) -> Optional[int]:
        """The HTTP status for a set of issues: the first blocking one's. None when nothing blocks.

        None rather than 200, because deciding that no problem means success is the handler's -- an
        operation can produce only warnings and still have nothing to return.
        """
        for issue in issues:
            if issue.blocks:
                return self.declarations[issue.code].http_status
        return None


def reconcile(
    catalogue: Catalogue,
    *,
    raised: Iterable[str],
    explained: Iterable[str],
) -> List[str]:
    """The three-way check: declared, raised in code, and explained to users.

    Every pairwise gap is reported, because a two-way check always leaves one direction open:

    - raised but not declared -- impossible through `raise_for`, but a direct construction or a string
      comparison elsewhere can still do it;
    - declared and never raised, and not marked reserved -- dead code in the catalogue, which makes the
      catalogue less trustworthy as documentation;
    - declared and not explained -- a user can receive it with nowhere to look it up;
    - explained but not declared -- documentation for a code that cannot occur.

    Reserved codes are exempt from the never-raised check only, since that is exactly what reserved
    means.
    """
    declared = catalogue.codes
    raised_set = {str(code) for code in raised}
    explained_set = {str(code) for code in explained}
    reserved = {code for code, spec in catalogue.declarations.items() if spec.reserved}

    problems: List[str] = []
    for code in sorted(raised_set - declared):
        problems.append(f"{code}: raised in code but not declared in the catalogue")
    for code in sorted(declared - raised_set - reserved):
        problems.append(f"{code}: declared but never raised; mark it reserved or remove it")
    for code in sorted(declared - explained_set):
        problems.append(f"{code}: declared but has no user-facing explanation")
    for code in sorted(explained_set - declared):
        problems.append(f"{code}: explained to users but cannot occur")
    return problems
