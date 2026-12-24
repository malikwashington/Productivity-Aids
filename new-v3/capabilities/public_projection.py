"""Capability: project an internal record onto a public surface by whitelist, so a field nobody
thought about is absent rather than published.

Design problem:
    A job turns internal records -- tickets, runs, incidents, orders -- into something published: a
    static JSON file, a status page, an export, a feed. The source records carry far more than the
    audience should see: internal identifiers, URLs into internal tools, assignee names, statuses,
    descriptions, the raw API payload the record came from.

    Written as "remove the sensitive fields", this is wrong on the first schema change and silently
    wrong forever after. The upstream API adds a field, the enrichment step attaches one, somebody
    passes the whole record through for debugging -- and it ships. Nothing in the pipeline objects,
    because nothing is checking for fields it does not know about. A blocklist can only exclude what
    its author had already thought of, and the field that leaks is by definition the one nobody
    thought of.

    A whitelist inverts the default: the projection *is* the schema, and anything not named is gone.
    A new upstream field then appears nowhere until someone adds it deliberately, which is the
    decision point the blocklist never provides. Three details make it hold up:

    - **It has to apply at every depth.** A whitelist on the top level that passes a nested object
      through whole is a blocklist with extra steps. Nested structures are projected recursively, or
      excluded.
    - **Text fields need scrubbing, not just selecting.** A summary written by a human carries the
      internal reference in its own text -- a prefix like `KEY-123 :`, a trailing workflow tag. The
      field is on the whitelist and still leaks, so declared patterns are stripped from the text.
    - **Not-yet-public is a state.** An item that exists internally but whose release date has not
      arrived must be withheld, and that is a different decision from "this field is private". A
      time gate belongs beside the projection, not inside each consumer.

    And one on the failure path: errors from the fetch must not carry response bodies, URLs or
    tokens. The error text from a publishing job is itself close to published.

Shape:
    project(record, fields, *, scrub=()) -> dict
    project_all(records, fields, *, scrub=(), published_before=None, date_field=None,
                exclude_when=None, dedupe_on=None) -> list[dict]
    Fields -- a mapping: name -> True for a scalar, or a nested Fields mapping

Deliberately not:
    - It does not fetch, write or serialise. Reading the source and writing the artifact are the
      caller's; this is the shape of what goes out.
    - It does not decide what is public. The whitelist is the policy and must be written by someone
      who knows the audience; a default would be a guess about a thing that cannot be un-published.
    - It does not encrypt, hash or tokenise. A field that needs to survive in a disguised form is a
      transformation, which belongs in the caller before projection.
    - It does not validate the output against a schema. Projecting *is* the schema here; a second
      schema would be a copy that can drift from it.

Evidence:
    Failure class 4 (identity reaching an artifact that outlives its access controls). Drawn from a
    release-notes generator whose output is served publicly, and which is therefore "a strict
    whitelist: board, version, date, type, summary, component. It never contains keys, URLs,
    descriptions, statuses, assignees or any API detail" -- stripping a leading reference and a
    trailing workflow tag out of the summary text, keeping a line repeated in one release once, and
    including only items whose release date is today or earlier.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Hashable, Iterable, List, Mapping, Optional, Sequence, Tuple

__all__ = ["project", "project_all", "scrubbed"]


def scrubbed(text: str, patterns: Iterable[str]) -> str:
    """`text` with each pattern removed and whitespace collapsed.

    For the internal reference a human typed into a field that is otherwise public: a `KEY-123 :`
    prefix, a trailing workflow tag, a bracketed ticket number. The field passes the whitelist; its
    contents still need the patterns taken out.

    Patterns are full regular expressions and are applied in order, so a caller can anchor them
    (`^...`, `...$`) rather than removing a reference-shaped string from the middle of a sentence
    where it may be meaningful.
    """
    result = str(text)
    for pattern in patterns:
        result = re.sub(pattern, "", result)
    return " ".join(result.split())


def project(
    record: Mapping[str, Any],
    fields: Mapping[str, Any],
    *,
    scrub: Sequence[Tuple[str, Sequence[str]]] = (),
) -> Dict[str, Any]:
    """One record reduced to `fields`, recursively. Anything not named is absent.

    `fields` maps a name to True for a scalar, or to a nested mapping for a nested object -- so a
    nested structure is projected rather than passed through whole, which is the difference between
    a whitelist and a blocklist with extra steps. A list of objects is projected element-wise using
    the nested mapping.

    `scrub` is a sequence of (field name, patterns) applied to the projected text, so an internal
    reference inside an otherwise-public string is removed.

    A whitelisted field absent from the record is absent from the output -- not None. An invented key
    with a null value tells a consumer the field exists and is empty, which is a different and
    usually false statement.
    """
    out: Dict[str, Any] = {}
    for name, spec in fields.items():
        if name not in record:
            continue
        value = record[name]
        if spec is True:
            out[name] = value
        elif isinstance(spec, Mapping):
            if isinstance(value, Mapping):
                out[name] = project(value, spec, scrub=scrub)
            elif isinstance(value, (list, tuple)):
                out[name] = [
                    project(item, spec, scrub=scrub)
                    for item in value
                    if isinstance(item, Mapping)
                ]
            # A scalar where a nested shape was declared is dropped: the declaration says what the
            # audience may see, and an unexpected shape is not it.
        else:
            raise ValueError(
                f"field {name!r} must map to True or to a nested field mapping, got {spec!r}"
            )

    for name, patterns in scrub:
        if isinstance(out.get(name), str):
            out[name] = scrubbed(out[name], patterns)
    return out


def project_all(
    records: Iterable[Mapping[str, Any]],
    fields: Mapping[str, Any],
    *,
    scrub: Sequence[Tuple[str, Sequence[str]]] = (),
    published_before: Optional[Any] = None,
    date_field: Optional[str] = None,
    exclude_when: Optional[Callable[[Mapping[str, Any]], bool]] = None,
    dedupe_on: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Project many records, withholding what is not yet public and collapsing repeats.

    `published_before` with `date_field` is the time gate: a record whose date is after it is
    withheld. Both or neither -- a date field with no cut-off silently publishes everything including
    next quarter's plans, and a cut-off with no field silently applies to nothing.

    `exclude_when` drops a record outright, for the internal-only flags and labels that mean "never
    publish this one". It is given the *source* record, because the field it tests is usually not on
    the whitelist.

    `dedupe_on` keeps the first record for each tuple of projected field values, in order. Repeats are
    normal when several internal items describe one externally visible change, and publishing the
    same line four times reads as a defect in the publisher.

    The gate runs before projection, so a record can be withheld on a field the audience never sees.
    """
    if (published_before is None) != (date_field is None):
        raise ValueError(
            "published_before and date_field must be given together; a cut-off with no field "
            "applies to nothing, and a field with no cut-off publishes everything"
        )

    seen: set = set()
    out: List[Dict[str, Any]] = []
    for record in records:
        if exclude_when is not None and exclude_when(record):
            continue
        if date_field is not None:
            when = record.get(date_field)
            if when is None or when > published_before:
                continue
        projected = project(record, fields, scrub=scrub)
        if dedupe_on:
            key: Hashable = tuple(_hashable(projected.get(name)) for name in dedupe_on)
            if key in seen:
                continue
            seen.add(key)
        out.append(projected)
    return out


def _hashable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return tuple(sorted((key, _hashable(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_hashable(item) for item in value)
    return value
