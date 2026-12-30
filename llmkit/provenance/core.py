"""Pure core of the provenance gate: build the worklist, merge judge runs, join verdicts.

No file I/O and no model calls; cli.py and judge.py do those.
"""
from __future__ import annotations

import hashlib
import json

__all__ = ["VERDICTS", "RANK", "INSTRUCTIONS", "VERDICT_SCHEMA", "RESPONSE_SCHEMA",
           "content_hash", "build_worklist", "leaked_terms", "merge_runs", "join_verdicts",
           "tally"]

VERDICTS = ("supported", "stretch", "unsupported")
RANK = {v: i for i, v in enumerate(VERDICTS)}

INSTRUCTIONS = """\
You are a PROVENANCE judge. Each item has `text` (one generated statement) and
`sources` (the ONLY ground truth for it). You know nothing else about where the
statement will be used, and you must not seek anything else. Judge entailment only.

Split `text` into its factual claims and classify EVERY claim:
  supported    a source says this. Paraphrase, synonyms and inflections are fine, and
               fusing several sources into one sentence is not a violation.
  stretch      rooted in a source but amplified past it: a stronger verb of ownership,
               a broader scope, or an implied recency, scale or seniority the source
               does not state. Two separately-true facts joined into a ratio, a cause or
               a before/after that no source states is a stretch at best.
  unsupported  no source backs it, including any tool, metric, name or event that
               appears in no source.
For each claim quote the single best supporting source, or null.

Also report `information_lost`: anything materially weaker in `text` than the sources
justify (underselling is a failure too), else null.

The item verdict is the WORST of its claims' statuses. Judge every item. Be precise and
literal: you are the last check before this text reaches a real document.
"""

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "claims": {"type": "array", "minItems": 0, "items": {
            "type": "object",
            "properties": {
                "claim": {"type": "string"},
                "status": {"type": "string", "enum": list(VERDICTS)},
                "source": {"type": ["string", "null"]},
            },
            "required": ["claim", "status"],
            "additionalProperties": False,
        }},
        "information_lost": {"type": ["string", "null"]},
    },
    "required": ["verdict", "claims"],
    "additionalProperties": False,
}

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {"responses": {"type": "object", "additionalProperties": VERDICT_SCHEMA}},
    "required": ["responses"],
    "additionalProperties": False,
}

# Folded into every cache key, so editing the judge's instructions invalidates verdicts
# produced under the old wording instead of silently serving them.
_PROMPT_VERSION = hashlib.sha256(INSTRUCTIONS.encode("utf-8")).hexdigest()[:12]


def _canonical(value) -> str:
    """A string as itself (stripped); any other JSON value as sorted JSON. Hashing only."""
    if isinstance(value, str):
        return value.strip()
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _json_copy(value):
    """A JSON copy of `value`. A leaf JSON cannot hold becomes its str(); a value JSON
    cannot copy at all (a key it cannot hold, a cycle) becomes str(value), as every source
    did before sources were kept structured."""
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return str(value)


def content_hash(text, sources: list) -> str:
    """Cache key for one statement. Source order does not matter."""
    h = hashlib.sha256(_PROMPT_VERSION.encode("ascii") + b"\x00")
    h.update(_canonical(text or "").encode("utf-8") + b"\x00")
    for s in sorted(str(x).strip() for x in (sources or [])):
        h.update(s.encode("utf-8") + b"\x01")
    return h.hexdigest()


def build_worklist(statements: list, cache: dict) -> tuple[list, dict, dict]:
    """-> (items, mapping, carried).

    statements  `[{"ref": any, "text": str, "sources": [str, ...]}, ...]`. `ref` is the
                caller's own key (a question id, a section path) and never reaches a
                judge; items get opaque ids instead. A text or source that is not a
                string is kept as a JSON value (a dict, a list, a number), never turned
                into text here, so the judge's gate redacts each string inside it before
                anything is serialized. A source JSON cannot hold becomes its str(); a
                text JSON cannot hold raises ValueError.
    items       the judge worklist `[{"id", "text", "sources"}]`, holding only statements
                whose (text, sources) has no cached verdict.
    mapping     item id -> {"ref", "text", "hash"} for every statement, judged or cached.
    carried     item id -> cached verdict for unchanged statements.

    Raises ValueError on a statement without text or sources: a statement with no
    sources would come back "unsupported" and look like a finding about the text."""
    items, mapping, carried = [], {}, {}
    for n, st in enumerate(statements, start=1):
        text = st.get("text") if isinstance(st, dict) else None
        text = text.strip() if isinstance(text, str) else text
        sources = st.get("sources") if isinstance(st, dict) else None
        if not text or not isinstance(sources, list) or not sources:
            raise ValueError(f"statement {n} needs a non-empty `text` and a non-empty "
                             f"`sources` list: {str(st)[:120]}")
        try:        # the base took only a str text; a JSON value is the branch's addition
            text = json.loads(json.dumps(text, ensure_ascii=False, allow_nan=False))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"statement {n}: `text` must be a JSON value: {exc}") from None
        sources = [_json_copy(s) for s in sources]
        iid = f"item-{n:04d}"
        hsh = content_hash(text, sources)
        mapping[iid] = {"ref": st.get("ref"), "text": text, "hash": hsh}
        if hsh in cache:
            carried[iid] = cache[hsh]
        else:
            items.append({"id": iid, "text": text, "sources": sources})
    return items, mapping, carried


def leaked_terms(doc: dict, terms: list) -> list:
    """The blind terms (case-insensitive) that appear anywhere in the serialized doc."""
    blob = json.dumps(doc, ensure_ascii=False).casefold()
    return [t for t in terms if t and t.casefold() in blob]


def merge_runs(runs: list) -> dict:
    """Worst verdict wins per item across judge runs. The claims and information_lost
    come from the run that gave the worst verdict. Entries with an unknown verdict are
    ignored, so an item only one bad run answered stays unanswered."""
    merged = {}
    for doc in runs:
        for iid, r in ((doc or {}).get("responses") or {}).items():
            if not isinstance(r, dict) or r.get("verdict") not in RANK:
                continue
            cur = merged.get(iid)
            if cur is None or RANK[r["verdict"]] > RANK[cur["verdict"]]:
                merged[iid] = r
    return merged


def join_verdicts(mapping: dict, merged: dict, carried: dict) -> tuple[list, list, dict]:
    """-> (results, unanswered, cache_updates).

    A fresh verdict wins over a cached one. `results` holds one record per answered
    item, in worklist order; `cache_updates` maps hash -> verdict for fresh verdicts."""
    results, unanswered, cache_updates = [], [], {}
    for iid, meta in mapping.items():
        r, cached = merged.get(iid), False
        if r is None:
            r, cached = carried.get(iid), True
        if r is None:
            unanswered.append(iid)
            continue
        verdict = {"verdict": r["verdict"], "claims": r.get("claims", []),
                   "information_lost": r.get("information_lost")}
        results.append({"id": iid, "ref": meta.get("ref"), "text": meta.get("text", ""),
                        "cached": cached, **verdict})
        if not cached and meta.get("hash"):
            cache_updates[meta["hash"]] = verdict
    return results, unanswered, cache_updates


def tally(results: list) -> dict:
    counts = {v: 0 for v in VERDICTS}
    for r in results:
        counts[r["verdict"]] += 1
    counts["information_lost"] = sum(1 for r in results if r.get("information_lost"))
    return counts
