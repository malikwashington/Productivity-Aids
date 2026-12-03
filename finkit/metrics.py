"""Curated financial metric definitions, their validator, and the pick rules.

`metrics.json` maps a metric name to how it is found in a filing's XBRL facts.
A tagged metric (kind "duration" or "instant") has

- `candidates`: us-gaap (or company) tags in rank order. With rule "first" the
  best-ranked tag a filing reports wins; with rule "largest" the largest value
  among them wins (used where filers tag the total and its parts with
  overlapping tags, e.g. depreciation and amortisation).
- `unit`: the ISO 4217 measure the fact must be in ("USD").
- `positive`: a value <= 0 is refused as "wrong sign" (an expense tagged with
  the wrong sign, not a real negative).
- `annual_only`: not served by quarter (cash-flow items are year-to-date in a
  10-Q, so a "quarter" value would be wrong).
- `label`: `accept` / `reject` regexes run against the normalised printed row
  label (finkit.labels.normalise). A label must match one accept and no reject.
- `label_strict`: refuse the fact if any printed place has a rejected label,
  even when another place passes.
- `statements` / `statement_required`: the primary statements the fact belongs
  in; with `statement_required` a fact printed outside them is refused.
- `parts`: separately tagged pieces summed only for filings that never tag the
  whole (see `part_definitions`).

A calculated metric (kind "calculated") combines tagged metrics: rule "sum"
(`plus` minus `minus`), "ratio" (that sum `over` the sum of `over`) or
"growth" (`of` against the prior period), rounded to `places`. A `fallback`
is a second route used only for periods where `when_missing` has no value.

`load()` validates on the way in: no tag may belong to two metrics (one fact
would answer two questions) and every calculated input must be a tagged
metric. The pick helpers at the bottom (`refusal`, `strongest_refusal`,
`pick`, `restatements`) are the selection rules as pure functions over plain
dicts, independent of any store.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

__all__ = ["DEFAULT_PATH", "STATEMENTS", "REFUSAL_ORDER", "load", "validate",
           "tagged", "part_definitions", "refusal", "strongest_refusal", "pick", "restatements"]

DEFAULT_PATH = Path(__file__).resolve().with_name("metrics.json")
STATEMENTS = ("income", "balance_sheet", "cash_flow")
# When one period was refused for several reasons, the first listed is reported.
REFUSAL_ORDER = ("conflict", "wrong sign", "wrong unit")
_PART_FIELDS = {"candidates", "label", "label_strict", "statements", "statement_required"}


def load(path=None) -> dict:
    """Metric name -> definition, validated. Defaults to the bundled metrics.json."""
    metrics = json.loads(Path(path or DEFAULT_PATH).read_text(encoding="utf-8"))
    return validate(metrics)


def tagged(metrics: dict) -> Set[str]:
    """Names of the metrics read straight from tags (not calculated)."""
    return {name for name, metric in metrics.items() if metric["kind"] in ("duration", "instant")}


def validate(metrics) -> dict:
    """Return `metrics` unchanged, or raise ValueError naming the first problem."""
    if not isinstance(metrics, dict):
        raise ValueError("metrics must be a JSON object")

    owners: Dict[str, str] = {}

    def claim(tag: str, name: str) -> None:
        owner = owners.setdefault(tag, name)
        if owner != name:
            raise ValueError(f"duplicate candidate {tag!r} in metrics {owner!r} and {name!r}")

    for name, metric in metrics.items():
        calculated = isinstance(metric, dict) and metric.get("kind") == "calculated"
        required = ("kind", "unit", "rule") if calculated else ("kind", "unit", "rule", "candidates")
        for key in required:
            if not isinstance(metric, dict) or key not in metric:
                raise ValueError(f"metric {name!r} is missing {key}")
        if metric["kind"] not in ("duration", "instant", "calculated"):
            raise ValueError(f"metric {name!r} has invalid kind")
        if not isinstance(metric["unit"], str) or not metric["unit"]:
            raise ValueError(f"metric {name!r} unit must be a non-empty string")
        if calculated:
            continue
        if metric["rule"] not in ("first", "largest"):
            raise ValueError(f"metric {name!r} has invalid rule")
        for flag in ("positive", "annual_only", "statement_required", "label_strict"):
            if flag in metric and not isinstance(metric[flag], bool):
                raise ValueError(f"metric {name!r} {flag} must be a boolean")
        _validate_label_rule(name, metric)
        _validate_candidates(name, metric.get("candidates"), "candidates")
        for tag in metric["candidates"]:
            claim(tag, name)
        for part in _validate_parts(name, metric):
            for tag in part["candidates"]:
                claim(tag, name)

    names = tagged(metrics)
    for name, metric in metrics.items():
        if metric["kind"] == "calculated":
            _validate_calculated(name, metric, names)
    return metrics


def _validate_candidates(name: str, candidates, what: str) -> None:
    if not isinstance(candidates, list) or not candidates or not all(
        isinstance(tag, str) for tag in candidates
    ):
        raise ValueError(f"metric {name!r} {what} must be a nonempty list of strings")


def _validate_label_rule(name: str, metric: dict) -> None:
    if "label" in metric:
        label = metric["label"]
        if not isinstance(label, dict):
            raise ValueError(f"metric {name!r} label must be an object")
        for key in ("accept", "reject"):
            patterns = label.get(key)
            if not isinstance(patterns, list) or (key == "accept" and not patterns) or not all(
                isinstance(pattern, str) for pattern in patterns
            ):
                requirement = "a non-empty list" if key == "accept" else "a list"
                raise ValueError(f"metric {name!r} label.{key} must be {requirement} of strings")
            for pattern in patterns:
                try:
                    re.compile(pattern)
                except (re.error, OverflowError, RecursionError) as exc:
                    raise ValueError(f"metric {name!r} label.{key} has an invalid pattern: {exc}") from exc

    if "statements" in metric:
        statements = metric["statements"]
        if not isinstance(statements, list) or not statements or not all(
            statement in STATEMENTS for statement in statements
        ):
            raise ValueError(f"metric {name!r} statements must be a non-empty list of statement names")
    elif metric.get("statement_required"):
        raise ValueError(f"metric {name!r} statement_required needs statements")


def _validate_parts(name: str, metric: dict) -> List[dict]:
    if "parts" not in metric:
        return []
    parts = metric["parts"]
    if metric["kind"] != "duration" or not isinstance(parts, list) or len(parts) < 2:
        raise ValueError(f"metric {name!r} parts must be a list of at least two parts on a duration metric")
    for part in parts:
        if not isinstance(part, dict) or not part.keys() <= _PART_FIELDS:
            raise ValueError(f"metric {name!r} parts must be objects with fields {sorted(_PART_FIELDS)}")
        _validate_candidates(name, part.get("candidates"), "part candidates")
        for flag in ("statement_required", "label_strict"):
            if flag in part and not isinstance(part[flag], bool):
                raise ValueError(f"metric {name!r} part {flag} must be a boolean")
        _validate_label_rule(name, part)
    return parts


def _validate_calculated(name: str, metric: dict, tagged_names: Set[str]) -> None:
    rule = metric["rule"]
    if rule not in ("sum", "ratio", "growth"):
        raise ValueError(f"metric {name!r} has invalid rule")
    if "candidates" in metric:
        raise ValueError(f"metric {name!r} cannot have candidates")

    inputs = []
    for key in ("plus", "minus", "over"):
        names = metric.get(key, [])
        if not isinstance(names, list) or not all(isinstance(item, str) for item in names):
            raise ValueError(f"metric {name!r} {key} must be a list of metric names")
        inputs.extend(names)
    if rule in ("sum", "ratio") and not (metric.get("plus") or metric.get("minus")):
        raise ValueError(f"metric {name!r} needs a plus or minus input")
    if rule == "ratio" and not metric.get("over"):
        raise ValueError(f"metric {name!r} needs an over input")
    if rule == "growth" or "of" in metric:
        source = metric.get("of")
        if not isinstance(source, str):
            raise ValueError(f"metric {name!r} 'of' must be a metric name")
        inputs.append(source)
    # type() and not isinstance(): True is an int and must not pass as places.
    if (rule in ("ratio", "growth") or "places" in metric) and type(metric.get("places")) is not int:
        raise ValueError(f"metric {name!r} places must be a whole number")
    for source in inputs:
        if source not in tagged_names:
            raise ValueError(f"metric {name!r} input {source!r} must name a duration or instant metric")
    for key in ("basis", "label"):
        if key in metric and not isinstance(metric[key], str):
            raise ValueError(f"metric {name!r} {key} must be a string")
    if "fallback" in metric:
        fallback = metric["fallback"]
        if not isinstance(fallback, dict) or rule not in ("sum", "ratio"):
            raise ValueError(f"metric {name!r} fallback must be an object on a sum or ratio")
        for key in ("basis", "label", "when_missing"):
            if not isinstance(fallback.get(key), str):
                raise ValueError(f"metric {name!r} fallback.{key} must be a string")
        if fallback["when_missing"] not in inputs:
            raise ValueError(f"metric {name!r} fallback.when_missing must be an input of the metric")
        for key in ("plus", "minus", "over"):
            names = fallback.get(key, [])
            if not isinstance(names, list) or not all(item in tagged_names for item in names):
                raise ValueError(f"metric {name!r} fallback.{key} must name duration or instant metrics")
        if not (fallback.get("plus") or fallback.get("minus")) or (rule == "ratio") != bool(fallback.get("over")):
            raise ValueError(f"metric {name!r} fallback needs the inputs its rule needs")


def part_definitions(definition: dict) -> List[dict]:
    """Each part as a tagged-metric definition: the parent's kind, unit and sign
    rule, the part's own tags and label rule, rule "first". Sum the parts only
    for a filing period where every part has a value from that same filing; a
    missing part means no figure, never a partial sum."""
    inherited = {key: definition[key] for key in ("kind", "unit", "positive") if key in definition}
    return [dict(inherited, rule="first", **part) for part in definition.get("parts", ())]


def refusal(definition: dict, value, *, conflict: bool = False, unit_ok: bool = True) -> Optional[str]:
    """Why one fact cannot answer a tagged metric, or None. `conflict` means the
    filing reports two different values for the same tag and period; `unit_ok`
    that the fact's unit is exactly the metric's unit (finkit.units)."""
    if conflict:
        return "conflict"
    if definition.get("positive", False) and Decimal(str(value)) <= 0:
        return "wrong sign"
    if not unit_ok:
        return "wrong unit"
    return None


def strongest_refusal(causes: Iterable[str]) -> Optional[str]:
    """The cause to report when a period's facts were refused for several reasons."""
    causes = set(causes)
    return next((cause for cause in REFUSAL_ORDER if cause in causes), None)


def pick(facts: Iterable[dict], definition: dict,
         check_label: Optional[Callable[[dict], dict]] = None) -> Tuple[List[dict], List[dict]]:
    """Apply a tagged metric's rule to the facts of one company.

    Each fact is a dict with at least `tag`, `value` (decimal string or number),
    `filing` (any id; one pick per filing and period) and `period_end`;
    optional `conflict` and `unit_ok` feed `refusal`. Pass the facts in filing
    order (earliest filed first): ties keep the earlier fact.

    `check_label(fact)` returns a verdict like finkit.labels.check
    ({"ok", "cause", "label", ...}); it is used only when the definition has a
    label rule. With rule "first" the candidates are tried best tag first until
    one passes. With rule "largest" only the largest value is checked, and if
    its label fails the period has no pick: a smaller value is a part, not the
    total.

    Returns (picks, refused). Refused entries are the fact plus `cause` (and
    `label` for a label refusal).
    """
    ranks: Dict[str, int] = {}
    for rank, tag in enumerate(definition["candidates"]):
        ranks.setdefault(tag, rank)
    largest = definition["rule"] == "largest"
    check_labels = check_label is not None and "label" in definition
    picks: Dict[tuple, tuple] = {}
    options: Dict[tuple, list] = {}
    refused: List[dict] = []
    for fact in facts:
        if fact["tag"] not in ranks:
            continue
        cause = refusal(definition, fact["value"], conflict=fact.get("conflict", False),
                        unit_ok=fact.get("unit_ok", True))
        if cause is not None:
            refused.append(dict(fact, cause=cause))
            continue
        key = (fact["filing"], fact["period_end"])
        priority = (Decimal(str(fact["value"])) if largest else 0, -ranks[fact["tag"]])
        if check_labels and not largest:
            options.setdefault(key, []).append((priority, fact))
            continue
        current = picks.get(key)
        if current is None or priority > current[0]:
            picks[key] = (priority, fact)

    if check_labels:
        if largest:
            options = {key: [chosen] for key, chosen in picks.items()}
        picks = {}
        for key, choices in options.items():
            # sorted() is stable with reverse=True, so equal priorities keep filing order.
            for priority, fact in sorted(choices, key=lambda choice: choice[0], reverse=True):
                verdict = check_label(fact)
                if verdict["ok"]:
                    picks[key] = (priority, fact)
                    break
                refused.append(dict(fact, cause=verdict["cause"], label=verdict.get("label")))
    return [fact for _, fact in picks.values()], refused


def restatements(picks: Iterable[dict]) -> Dict[str, dict]:
    """period_end -> {"original": first pick, "restated_in": later picks whose
    value differs}. Pass picks in filing order. A later filing that reports a
    different value for a period already reported is a restatement (or a
    recast, e.g. after a discontinued operation); one repeating the value is not."""
    periods: Dict[str, dict] = {}
    for chosen in picks:
        entry = periods.get(chosen["period_end"])
        if entry is None:
            periods[chosen["period_end"]] = {"original": chosen, "restated_in": []}
        elif Decimal(str(chosen["value"])) != Decimal(str(entry["original"]["value"])):
            entry["restated_in"].append(chosen)
    return periods
