"""column_actions.actions: one action vocabulary, one strictness order, one way to apply an action.

An action is a dict, `{"action": <name>, <param>: <value>, ...}`. `normalise` turns a config
value into one and refuses anything it does not know, so a typo fails at load time instead of
leaking a column. `apply` changes one value.

`redact` means a constant (`text`). With `scope: detected` it means "scrub what the detectors
find and keep the rest"; that is the weakest action short of `keep`, so it ranks just above it,
and only a caller that passes `scrub` can apply it.
"""
import datetime as dt
import re
from typing import Callable, Iterable, Mapping, Optional, Union

from . import tokenizer

VOCABULARY = ("keep", "drop", "null", "redact", "mask", "hmac", "preserve", "generalize", "date_shift", "fake")
STRICTNESS = ("drop", "null", "redact", "hmac", "fake", "mask", "preserve", "date_shift", "generalize",
              "redact:detected", "keep")
PARAMS = {
    "keep": (), "drop": (), "null": (),
    "redact": ("text", "scope"),
    "mask": ("keep_last", "keep_domain"),
    "hmac": ("label",),
    "preserve": ("keep_last", "letters", "label"),
    "generalize": ("how", "n"),
    "date_shift": ("key_column", "span_days"),
    "fake": ("kind", "label"),
}
SCOPES = ("value", "detected")
GENERALIZE_HOW = ("year", "month", "zip3", "prefix", "bucket")
FAKE_KINDS = ("text", "email", "phone", "name", "digits")
KEYED = ("hmac", "preserve", "fake", "date_shift")
DATE_FORMATS = ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S")
FAKE_FIRST = ["Alex", "Sam", "Jordan", "Taylor", "Casey", "Riley", "Morgan", "Jamie", "Quinn", "Avery"]
FAKE_LAST = ["Sample", "Example", "Tester", "Placeholder", "Demo", "Mock", "Dummy", "Fixture"]


class ActionError(ValueError):
    """A bad action, a bad resolution or a misuse of apply. CLIs map it to exit 2."""


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _check(name: str, param: str, value, where: str) -> None:
    def bad(want):
        raise ActionError(f"{where}: {name}.{param} must be {want}, not {value!r}")

    if param == "keep_last" and not (_is_int(value) and value >= 0):
        bad("an integer >= 0")
    if param in ("n", "span_days") and not (_is_int(value) and value >= 1):
        bad("an integer >= 1")
    if param in ("keep_domain", "letters") and not isinstance(value, bool):
        bad("true or false")
    if param in ("label", "key_column") and not (isinstance(value, str) and value):
        bad("a non-empty string")
    if param == "text" and not isinstance(value, str):
        bad("a string")
    if param == "scope" and value not in SCOPES:
        bad(" | ".join(SCOPES))
    if param == "how" and value not in GENERALIZE_HOW:
        bad(" | ".join(GENERALIZE_HOW))
    if param == "kind" and value not in FAKE_KINDS:
        bad(" | ".join(FAKE_KINDS))


def normalise(spec: Union[str, Mapping], *, where: str) -> dict:
    """Return `spec` as a new action dict. An unknown action or param, or a bad value, raises."""
    if isinstance(spec, str):
        spec = {"action": spec}
    if not isinstance(spec, Mapping) or "action" not in spec:
        raise ActionError(f"{where}: an action is a name or an object with an `action` key, not {spec!r}")
    name = spec["action"]
    if name not in VOCABULARY:
        raise ActionError(f"{where}: unknown action {name!r}; use one of {', '.join(VOCABULARY)}")
    for param in spec:
        if param != "action" and param not in PARAMS[name]:
            raise ActionError(f"{where}: {name} takes no param {param!r}"
                              + (f"; it takes {', '.join(PARAMS[name])}" if PARAMS[name] else ""))
        if param != "action":
            _check(name, param, spec[param], where)
    if name == "generalize" and "how" not in spec:
        raise ActionError(f"{where}: generalize needs how = {' | '.join(GENERALIZE_HOW)}")
    if name == "generalize" and spec["how"] == "bucket" and "n" not in spec:
        raise ActionError(f"{where}: generalize how=bucket needs n (the bucket width)")
    if name == "date_shift" and "key_column" not in spec:
        raise ActionError(f"{where}: date_shift needs key_column (the entity whose dates move together)")
    return dict(spec)


def strictness_key(action: Mapping) -> str:
    """The action's name in STRICTNESS: its name, or `redact:detected` for a detector scrub."""
    name = action.get("action")
    if name == "redact" and action.get("scope") == "detected":
        return "redact:detected"
    if name not in VOCABULARY:
        raise ActionError(f"unknown action {name!r}")
    return name


def rank(action: dict) -> int:
    """Position in STRICTNESS: 0 is the strictest (drop)."""
    return STRICTNESS.index(strictness_key(action))


def stricter(a: dict, b: dict) -> dict:
    """The stricter of two actions; `a` on a tie."""
    return a if rank(a) <= rank(b) else b


def require_supported(action: dict, supported: Iterable[str], *, tool: str, where: str) -> None:
    """Raise unless `tool` can apply `action`. A detector scrub needs `redact:detected` in `supported`."""
    key = strictness_key(action)
    if key not in set(supported):
        raise ActionError(f"{where}: {tool} does not support action {key}")


def _mask(value: str, keep_last: int, keep_domain: bool) -> str:
    if keep_domain and "@" in value:
        return "***@" + value.rsplit("@", 1)[1]           # fixed width: the local part's length is hidden
    keep = value[-keep_last:] if 0 < keep_last < len(value) else ""
    return "*" * (len(value) - len(keep)) + keep


def _generalize(value: str, how: str, n: int) -> Optional[str]:
    """Coarsen a value. A value the rule cannot read becomes None: an unreadable value is not kept."""
    if how in ("year", "month"):
        m = re.search(r"\b(\d{4})-(\d{1,2})", value)
        if m:
            return m.group(1) if how == "year" else f"{m.group(1)}-{int(m.group(2)):02d}"
        m = re.search(r"\b(\d{4})\b", value)
        return m.group(1) if (m and how == "year") else None
    if how == "zip3":
        return value.strip()[:3]
    if how == "prefix":
        return value[:n]
    try:                                                   # bucket, n=10: "47" -> "40-49"
        low = int(float(value) // n * n)
    except ValueError:
        return None
    return f"{low}-{low + n - 1}"


def _fake(key: bytes, value: str, kind: str, label: str) -> str:
    h = tokenizer.digest(key, value, "FAKE_" + label)
    if kind == "email":
        return f"user.{h[:8]}@example.com"
    if kind == "phone":
        return f"555-01{int(h[:4], 16) % 100:02d}"
    if kind == "name":
        return f"{FAKE_FIRST[int(h[:4], 16) % len(FAKE_FIRST)]} {FAKE_LAST[int(h[4:8], 16) % len(FAKE_LAST)]}"
    if kind == "digits":
        return tokenizer.preserve(key, value, label)
    return f"{label.lower()}_{h[:10]}"


def _date_shift(key: bytes, value: str, action: Mapping, row: Optional[Mapping[str, str]]) -> Optional[str]:
    """Move a date by the entity's keyed offset. An unparseable date or a missing entity becomes None."""
    entity = (row or {}).get(action["key_column"])
    if entity in (None, ""):
        return None
    for fmt in DATE_FORMATS:
        try:
            parsed = dt.datetime.strptime(value, fmt)
        except ValueError:
            continue
        days = tokenizer.shift_days(key, str(entity), action.get("span_days", 30))
        return (parsed + dt.timedelta(days=days)).strftime(fmt)
    return None


def apply(value: Optional[str], action: dict, *, key: Optional[bytes], label: str,
          row: Optional[Mapping[str, str]] = None, scrub: Optional[Callable[[str], str]] = None) -> Optional[str]:
    """Apply one action to one value.

    `""` and None come back unchanged. Misuse raises whatever the value, so a wrong call fails on
    the first row: `drop` (the caller drops the column instead), a keyed action without `key`, a
    detector scrub without `scrub`. `label` is the token label unless the action sets its own.
    """
    action = normalise(action, where="apply")
    name = action["action"]
    if name == "drop":
        raise ActionError("drop is not applied to a value; the caller drops the column")
    if name in KEYED and not key:
        raise ActionError(f"{name} needs a key; refusing to run without one")
    detected = name == "redact" and action.get("scope") == "detected"
    if detected and scrub is None:
        raise ActionError("redact with scope detected needs a scrub function")
    if value is None or value == "":
        return value
    value = str(value)
    label = action.get("label") or label
    if name == "keep":
        return value
    if name == "null":
        return None
    if name == "redact":
        return scrub(value) if detected else action.get("text", "[REDACTED]")
    if name == "mask":
        return _mask(value, action.get("keep_last", 0), action.get("keep_domain", False))
    if name == "hmac":
        return tokenizer.token(key, value, label)
    if name == "preserve":
        return tokenizer.preserve(key, value, label, letters=action.get("letters", False),
                                  keep_last=action.get("keep_last", 0))
    if name == "generalize":
        return _generalize(value, action["how"], action.get("n", 3))
    if name == "date_shift":
        return _date_shift(key, value, action, row)
    return _fake(key, value, action.get("kind", "text"), label)
