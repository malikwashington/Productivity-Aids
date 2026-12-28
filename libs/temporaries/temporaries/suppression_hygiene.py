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
    Result(findings, problems, used, examined)
      .ok / .verdict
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

    Rules are tracked by their position, not their key: two rules can share a key, and a dead one next
    to a live one must still be reported. Expiry and owner problems come from
    `temporary_lifecycle.audit`, the one rule for everything temporary.

Evidence:
    Failure class 2 (a bound that stops binding) and class 5. Drawn from a survey of a waiver system that
    required rule, address, owner, reason and expiry and made an expired waiver a high finding -- with
    three edges open: the address and rule were globs so `*` waived a namespace, an unused-but-unexpired
    waiver was not a finding, and waivers keyed by resource address meant a rename dropped one silently.
"""
from __future__ import annotations

import datetime as _dt
from typing import List, NamedTuple, Sequence, Set, Tuple

from ground_rules.errors import InputError
from ground_rules.require import require_sequence_not_str
from ground_rules.verdict import FAIL, PASS, INCONCLUSIVE

from . import temporary_lifecycle as _tl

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
    """What survived, what is wrong with the rules, and which rule keys were used.

    `problems` is separate from `findings` on purpose: a surviving finding is about the code, and a
    problem is about the suppression file. A caller usually reports them differently and fails on both.
    `examined` counts the findings and rules that were looked at: nothing examined is INCONCLUSIVE,
    never a clean pass.
    """

    findings: List[str]
    problems: List[str]
    used: Set[str]
    examined: int = 0

    @property
    def verdict(self) -> str:
        if self.findings or self.problems:
            return FAIL
        return PASS if self.examined else INCONCLUSIVE

    @property
    def ok(self) -> bool:
        return self.verdict == PASS


def _rules(rules: Sequence[Suppression]) -> Tuple[Suppression, ...]:
    found = require_sequence_not_str(rules, what="rules")
    for rule in found:
        if not isinstance(rule, Suppression):
            raise InputError(f"rules must hold Suppression rows, not {type(rule).__name__}")
        if not isinstance(rule.expires, _dt.date) or isinstance(rule.expires, _dt.datetime):
            raise InputError(f"suppression {rule.key}: expires must be a date, not {rule.expires!r}")
    return tuple(found)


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
    it is unused: the file is what people read to understand what is being ignored. Rules are tracked
    by index, so a dead rule that shares a key with a live one is still reported.
    """
    if not isinstance(today, _dt.date) or isinstance(today, _dt.datetime):
        raise InputError(f"today must be a date, not {type(today).__name__}")
    pairs = require_sequence_not_str(findings, what="findings")
    rules = _rules(rules)

    used: Set[int] = set()
    surviving: List[str] = []

    for pair in pairs:
        if not (isinstance(pair, (tuple, list)) and len(pair) == 2):
            raise InputError(f"a finding is a (key, text) pair, not {pair!r}")
        key, text = pair
        suppressed = False
        for index, rule in enumerate(rules):
            if (
                rule.key == key
                and rule.pattern in text
                and rule.expires >= today
                and str(rule.reason or "").strip()
            ):
                used.add(index)
                suppressed = True
                break
        if not suppressed:
            surviving.append(f"{key}: {text}")

    # Expiry and owner come from the one rule for temporary things. Rules go in by index because two
    # may share a key.
    audited = _tl.audit(
        {
            str(index): _tl.Temporary(owner=rule.owner, expires=rule.expires.isoformat())
            for index, rule in enumerate(rules)
        },
        today=today,
    )
    kinds = {}
    for finding in audited:
        kinds.setdefault(int(finding.key), set()).add(finding.kind)

    problems: List[str] = []
    for index in sorted(range(len(rules)), key=lambda i: (rules[i].key, i)):
        rule = rules[index]
        if not str(rule.reason or "").strip() or _tl.NO_OWNER in kinds.get(index, ()):
            problems.append(
                f"suppression {rule.key}: no reason or no owner; a decision that cannot be reviewed"
            )
            continue
        if _tl.EXPIRED in kinds.get(index, ()):
            problems.append(
                f"suppression {rule.key}: expired {rule.expires.isoformat()} ({rule.owner})"
            )
            continue
        if index not in used:
            problems.append(
                f"suppression {rule.key}: matched nothing; delete it ({rule.owner}) -- it hides "
                "nothing and tells the next reader the scanner is covering something it is not"
            )

    return Result(
        findings=surviving,
        problems=problems,
        used={rules[index].key for index in used},
        examined=len(pairs) + len(rules),
    )
