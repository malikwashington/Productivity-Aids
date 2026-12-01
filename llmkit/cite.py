"""Addressable sources, so an LLM judge's citations can be checked by lookup.

A citation that is a free-text quote checked by substring search proves only that the
characters occur somewhere; a judge can satisfy it by quoting half of one statement and
half of the next. A citation that names a parsed unit (`experience[1].bullets[2]`,
`doc[17]`) is a reference: it resolves or it does not, and one that does not is a
fabricated citation to re-ask.

  tree_index(obj)       one entry per scalar leaf of parsed JSON/YAML, with its path id
  yaml_index(text)      the same over YAML text (needs PyYAML)
  sentence_index(text)  prose split into numbered sentences, `doc[0]`, `doc[1]`, ...
  render(items)         what the judge is shown: `id | text`, one unit per line
  source_problems(...)  why a judge's citation list is unacceptable; [] when it resolves

Pure: no I/O.
"""
from __future__ import annotations

import re

__all__ = ["MIN_UNIT_CHARS", "tree_index", "yaml_index", "sentence_index", "render",
           "index_map", "resolve", "source_problems", "resolved"]

MIN_UNIT_CHARS = 3     # shorter than this is punctuation or noise, not a citable claim

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;:])\s+(?=[A-Z0-9(\"'•\-])")
# A neutralized fence marker (see untrusted.py) left on its own line.
_FENCE_RESIDUE = re.compile(r"[‹›</U:0-9a-f ]+")


def _walk(value, path: str, out: list) -> None:
    if isinstance(value, str):
        if value.strip():
            out.append((path, " ".join(value.split())))
    elif isinstance(value, dict):
        for k, v in value.items():
            _walk(v, f"{path}.{k}" if path else str(k), out)
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _walk(v, f"{path}[{i}]", out)
    elif value is not None and path:
        out.append((path, str(value)))          # a bare number or bool is still a fact


def tree_index(obj, root: str = "") -> list[tuple[str, str]]:
    """`[(id, text), ...]` for every scalar leaf, in document order. Lossless: every
    string gets exactly one id, so a judge can cite anything the source says and
    nothing it does not."""
    out: list = []
    _walk(obj, root, out)
    return out


def yaml_index(yaml_text: str, root: str = "") -> list[tuple[str, str]]:
    import yaml
    return tree_index(yaml.safe_load(yaml_text) or {}, root)


def sentence_index(text: str, prefix: str = "doc") -> list[tuple[str, str]]:
    """Lines first, then sentence boundaries within a line. Deterministic, no model."""
    units = []
    for line in (text or "").splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        for sent in _SENTENCE_SPLIT.split(line):
            sent = sent.strip()
            if len(sent) >= MIN_UNIT_CHARS and not _FENCE_RESIDUE.fullmatch(sent):
                units.append(sent)
    return [(f"{prefix}[{i}]", s) for i, s in enumerate(units)]


def render(items: list) -> str:
    return "\n".join(f"{i} | {t}" for i, t in items)


def index_map(items: list) -> dict:
    return dict(items)


def resolve(index: dict, ref) -> str | None:
    return index.get(ref) if isinstance(ref, str) else None


def source_problems(sources, indexes: dict, *, min_items: int = 1, required_kinds: tuple = (),
                    supports_required: tuple = (), id_key: str = "id",
                    kind_key: str = "kind", default_kind: str | None = None) -> list[str]:
    """Why a judge's citation list is unacceptable; [] when every citation resolves.

    `indexes` maps a source kind to `{id: text}`, e.g. `{"profile": ..., "doc": ...}`.
    Each citation must name a known kind (or fall back to `default_kind`) and an id in
    that kind's index. Every kind in `required_kinds` must be cited at least once, and
    every field in `supports_required` must be named by some citation's `supports`."""
    if not isinstance(sources, list) or len(sources) < min_items:
        return [f"needs at least {min_items} citation(s), got "
                f"{len(sources) if isinstance(sources, list) else 'none'}"]
    problems, kinds, supports = [], set(), set()
    for n, it in enumerate(sources):
        if not isinstance(it, dict):
            problems.append(f"citation {n}: not an object")
            continue
        kind = it.get(kind_key) or default_kind
        if kind not in indexes:
            problems.append(f"citation {n}: unknown source kind {kind!r} "
                            f"(known: {', '.join(sorted(indexes))})")
            continue
        ref = it.get(id_key)
        if resolve(indexes[kind], ref) is None:
            example = next(iter(indexes[kind]), "?")
            problems.append(f"citation {n}: {kind} id {ref!r} does not exist; cite an id "
                            f"exactly as listed (e.g. {example})")
            continue
        kinds.add(kind)
        if it.get("supports"):
            supports.add(it["supports"])
    problems += [f"no citation of kind {k!r} (at least one is required)"
                 for k in required_kinds if k not in kinds]
    problems += [f"no citation supports {f!r}" for f in supports_required if f not in supports]
    return problems


def resolved(sources, indexes: dict, *, id_key: str = "id", kind_key: str = "kind",
             default_kind: str | None = None) -> list[dict]:
    """The citations with their unit text attached under `text`, for an audit record a
    reader can check without rebuilding the index."""
    out = []
    for it in sources or []:
        if isinstance(it, dict):
            kind = it.get(kind_key) or default_kind
            out.append(dict(it, text=resolve(indexes.get(kind, {}), it.get(id_key))))
    return out
