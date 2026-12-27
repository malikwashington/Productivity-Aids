"""data_classes.policy: parse and query a client policy file.

A class has a severity, a recorded decision (who decided, why, what it covers) and one rule per
destination. A destination with no rule comes back as None, so the failure happens where the rule
is needed (column_actions.resolve counts None as `drop` and reports a gap).

The optional top-level `unclassified` maps a destination to the rule for a column with no class.
It is a default, not a decision about data anyone has looked at, so it needs no decision. Without
it, or for a destination it leaves out, such a column is kept.

Any other top-level key is refused, so a misspelt `unclassified` fails closed; a key starting with
`$` (`$comment`) is ignored but, like everything in the file, part of the hash.
"""
import hashlib
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, Iterable, Mapping, NamedTuple, Optional

from column_actions.actions import ActionError, normalise

__all__ = ["DESTINATIONS", "SEVERITIES", "MIN_JUSTIFICATION", "PolicyError", "DataClass", "Policy",
           "parse_policy", "load_policy", "rules_for", "rule_for_unclassified", "validate_decision"]

DESTINATIONS = ("dev_copy", "release", "message", "llm")
SEVERITIES = ("low", "medium", "high")
MIN_JUSTIFICATION = 20
TOP_LEVEL = ("version", "classes", "unclassified")


class PolicyError(ValueError):
    """A policy file that cannot be used. A CLI exits 2."""


class DataClass(NamedTuple):
    name: str
    severity: str
    decision: Mapping[str, Any]
    rules: Mapping[str, Optional[dict]]


class Policy(NamedTuple):
    version: str
    sha256: str
    classes: Mapping[str, DataClass]
    unclassified: Mapping[str, dict] = MappingProxyType({})


def _hash(doc: Mapping) -> str:
    text = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_decision(name: str, decision: Any) -> dict:
    """The one check of a recorded decision (by, justification, covers); `name` labels the error."""
    if not isinstance(decision, dict):
        raise PolicyError(f"class {name}: decision must be an object with by, justification and covers")
    by, why, covers = decision.get("by"), decision.get("justification"), decision.get("covers")
    if not isinstance(by, str) or not by.strip():
        raise PolicyError(f"class {name}: decision.by is required")
    if not isinstance(why, str) or len(why.strip()) < MIN_JUSTIFICATION:
        raise PolicyError(f"class {name}: decision.justification needs at least {MIN_JUSTIFICATION} characters")
    if (not isinstance(covers, list) or not covers
            or not all(isinstance(c, str) and c.strip() for c in covers)):
        raise PolicyError(f"class {name}: decision.covers needs at least one scope")
    return dict(decision)


def _rule(spec: Any, where: str) -> dict:
    try:
        return normalise(spec, where=where)
    except ActionError as exc:
        raise PolicyError(str(exc)) from exc


def _unclassified(doc: Mapping) -> Dict[str, dict]:
    raw = doc.get("unclassified", {})
    if not isinstance(raw, dict):
        raise PolicyError("unclassified must be an object mapping a destination to a rule")
    for dest in raw:
        if dest not in DESTINATIONS:
            raise PolicyError(f"unclassified: unknown destination {dest!r}; use one of {', '.join(DESTINATIONS)}")
    return {dest: _rule(spec, f"unclassified, destination {dest}") for dest, spec in raw.items()}


def parse_policy(doc: Mapping) -> Policy:
    if not isinstance(doc, dict):
        raise PolicyError("policy must be a JSON object")
    for key in doc:
        if key not in TOP_LEVEL and not (isinstance(key, str) and key.startswith("$")):
            raise PolicyError(f"policy: unknown key {key!r}; use {', '.join(TOP_LEVEL)} "
                              f"(a key starting with $, such as $comment, is ignored)")
    version = doc.get("version")
    if not isinstance(version, str) or not version.strip():
        raise PolicyError("policy needs a non-blank version")
    raw = doc.get("classes")
    if not isinstance(raw, dict):
        raise PolicyError("policy needs a classes object")
    classes: Dict[str, DataClass] = {}
    for name, body in raw.items():
        if not isinstance(body, dict):
            raise PolicyError(f"class {name}: must be an object")
        severity = body.get("severity")
        if severity not in SEVERITIES:
            raise PolicyError(f"class {name}: unknown severity {severity!r}; use one of {', '.join(SEVERITIES)}")
        decision = validate_decision(name, body.get("decision"))
        rules_in = body.get("rules", {})
        if not isinstance(rules_in, dict):
            raise PolicyError(f"class {name}: rules must be an object")
        rules: Dict[str, Optional[dict]] = {d: None for d in DESTINATIONS}
        for dest, spec in rules_in.items():
            if dest not in DESTINATIONS:
                raise PolicyError(f"class {name}: unknown destination {dest!r}; use one of {', '.join(DESTINATIONS)}")
            if spec is None:
                continue
            rules[dest] = _rule(spec, f"class {name}, destination {dest}")
        classes[name] = DataClass(name, severity, decision, rules)
    return Policy(version, _hash(doc), classes, _unclassified(doc))


def load_policy(path) -> Policy:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PolicyError(f"cannot read policy {path}: {exc}") from exc
    return parse_policy(doc)


def rules_for(policy: Policy, class_names: Iterable[str], destination: str) -> Dict[str, Optional[dict]]:
    """`{class: rule-or-None}` for one destination, ready for `column_actions.resolve.resolve`.

    An unknown class or destination raises rather than being left out: resolve({}) keeps a column,
    so a dropped entry would fail open.
    """
    if destination not in DESTINATIONS:
        raise PolicyError(f"unknown destination {destination!r}; use one of {', '.join(DESTINATIONS)}")
    out: Dict[str, Optional[dict]] = {}
    for name in class_names:
        if name not in policy.classes:
            raise PolicyError(f"unknown class {name!r}; the policy defines {', '.join(sorted(policy.classes)) or 'none'}")
        out[name] = policy.classes[name].rules[destination]
    return out


def rule_for_unclassified(policy: Policy, destination: str) -> dict:
    """The rule for a column with no class: the policy's `unclassified` entry, else keep."""
    if destination not in DESTINATIONS:
        raise PolicyError(f"unknown destination {destination!r}; use one of {', '.join(DESTINATIONS)}")
    return dict(policy.unclassified.get(destination) or {"action": "keep"})
