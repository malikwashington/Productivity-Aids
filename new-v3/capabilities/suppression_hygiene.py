"""Capability: a suppression that dies with the line it excuses -- and an unused one that reports
itself rather than quietly misleading the next reader.

Design problem:
    A scanner finds something, a human decides it is acceptable, and a suppression is written. Three
    things then go wrong, and only the first is ever guarded against.

    - **It is keyed by a file path or a line number.** The file moves, the function is extracted, the
      lines shift -- and the suppression silently stops matching. Nobody notices, because a suppression
      that matches nothing produces no output; the finding it excused reappears and is triaged again from
      scratch. Keying by a stable id instead means a move cannot silently drop it, and a rename shows up
      as an unused rule rather than as a returning finding.
    - **It outlives its reason, and nothing says so.** This is the one that compounds. An unused
      suppression is not harmless: it is a standing claim that a finding exists and is accepted, so the
      next reader believes the scanner is covering something it is not. A suppression that matched
      nothing is a defect and has to be reported as one -- it hides nothing and misleads everybody.
    - **It has no reason or no owner.** A suppression is a decision, and a decision with no rationale
      cannot be reviewed, only inherited. The reason has to be a required field, and an empty one must
      be a finding rather than an empty string in a file.

    The expiry rule matters too, and with one twist worth stating: an expired suppression must be
    reported *even when it matched nothing*. The tempting optimisation -- only complain about expired
    rules that are actually in use -- means an expired, unused rule stays in the file forever, and the
    file is the thing people read to understand what is being ignored.

Shape:
    Suppression(key, pattern, reason, owner, expires)
    Result(findings, problems, used)
      .ok
    apply(findings, rules, *, today) -> Result

    `findings` are (key, text) pairs. The key is the scanner's stable identity for the finding, not a
    location.

Deliberately not:
    - It does not scan or define what a finding is. It takes findings and rules and decides which
      survive.
    - It does not match by glob. A pattern that can contain `*` becomes a rule that waives a namespace,
      which is how one suppression silently covers findings nobody reviewed; `pattern` is a plain
      substring of the finding text.
    - It does not remove expired rules. Deleting someone's decision is not a thing to automate.
    - It does not read a clock. `today` is injected so a CI run and a test agree about expiry.

Evidence:
    Failure class 2 (a bound that stops binding) and class 5. Drawn from a survey of a waiver system that
    required rule, address, owner, reason and expiry and made an expired waiver a high finding -- with
    three edges open: the address and rule were globs so `*` waived a namespace, an unused-but-unexpired
    waiver was not a finding, and waivers keyed by resource address meant a rename dropped one silently.
"""
from __future__ import annotations

import datetime as _dt
from typing import List, NamedTuple, Sequence, Set, Tuple

__all__ = ["Suppression", "Result", "apply"]


class Suppression(NamedTuple):
    """One accepted finding.

    `key` is the scanner's stable id for the finding -- never a file path or a line number, because a
    move must not silently drop the rule. `pattern` is a plain substring of the finding's text, so one
    rule cannot widen into a namespace.
    """

    key: str
    pattern: str
    reason: str
    owner: str
    expires: _dt.date


class Result(NamedTuple):
    """What survived, what is wrong with the rules, and which rules were used.

    `problems` is separate from `findings` on purpose: a surviving finding is about the code, and a
    problem is about the suppression file. A caller usually reports them differently and fails on both.
    """

    findings: List[str]
    problems: List[str]
    used: Set[str]

    @property
    def ok(self) -> bool:
        return not self.findings and not self.problems


def apply(
    findings: Sequence[Tuple[str, str]],
    rules: Sequence[Suppression],
    *,
    today: _dt.date,
) -> Result:
    """Filter `findings` through `rules`, and report every rule that is not doing honest work.

    A finding is suppressed when a rule shares its key, the rule's pattern appears in the finding text,
    the rule has not expired, and the rule has a reason. All four: an expired or reasonless rule
    suppresses nothing, so the finding comes back rather than being hidden by a rule that is itself
    broken.

    Problems are reported for every rule that has no reason or no owner, has expired, or matched
    nothing. The last one is the point -- an unused suppression is a standing claim that something is
    being accepted, and it misleads every future reader of the file.

    Rules are checked for problems whether or not they matched, and an expired rule is reported even if
    it is unused: the file is what people read to understand what is being ignored.
    """
    used: Set[str] = set()
    surviving: List[str] = []

    for key, text in findings:
        suppressed = False
        for rule in rules:
            if (
                rule.key == key
                and rule.pattern in text
                and rule.expires >= today
                and str(rule.reason or "").strip()
            ):
                used.add(rule.key)
                suppressed = True
                break
        if not suppressed:
            surviving.append(f"{key}: {text}")

    problems: List[str] = []
    for rule in sorted(rules, key=lambda item: item.key):
        if not str(rule.reason or "").strip() or not str(rule.owner or "").strip():
            problems.append(
                f"suppression {rule.key}: no reason or no owner; a decision that cannot be reviewed"
            )
            continue
        if rule.expires < today:
            problems.append(
                f"suppression {rule.key}: expired {rule.expires.isoformat()} ({rule.owner})"
            )
            continue
        if rule.key not in used:
            problems.append(
                f"suppression {rule.key}: matched nothing; delete it ({rule.owner}) -- it hides "
                "nothing and tells the next reader the scanner is covering something it is not"
            )

    return Result(findings=surviving, problems=problems, used=used)
