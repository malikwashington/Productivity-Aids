"""Answers the model cannot make up: every figure and quotation comes from served data.

A model asked to answer from evidence will still type a number it half-remembers or a
quotation it paraphrased. Here the reply is not prose. It is claims built from parts:

    {"text": "Revenue for the quarter was "}     the model's own words
    {"ref": "doc7#p3"}                            a served evidence item, shown in full
    {"ref": "doc7#p3", "start": 12, "end": 40}    characters 12..39 of that item's text

`check` drops a claim that cites nothing, cites a handle that was not served, points a
span outside the served text, or types a number or a quotation in a text part. `render`
then fills each ref from the evidence, so the figures and quotes a reader sees were
copied from data by code, never typed by the model. A claim that breaks a rule is
dropped, not repaired; the reply says what it could not answer in `not_found`.

Evidence is `{handle: {"text": ..., ...any other fields}}`. To count only evidence the
model was actually shown, build it with `served(entries, payloads)`: a payload counts
when the sha256 of its canonical JSON matches a hash recorded when the tool served it
(`toolbudget.Budget.entries` records exactly that).

  REPLY_SCHEMA / reply_schema(...)   the reply shape, for jsonschema_lite or a provider
  INSTRUCTIONS / instructions(...)   the prompt fragment that explains it to the model
  reply_problems(reply, ...)         why a reply's shape is wrong; [] when it is right
  claim_reason(claim, evidence, ...) why one claim is dropped, or None
  check(reply, evidence, ...)        kept sections, rejected claims, outcome
  render(checked, evidence)          kept sections with each ref filled from evidence
  to_text(rendered)                  the rendered claims as plain text
  served(entries, payloads)          evidence from payloads whose hash was recorded
  responses_mcp_payloads(response)   tool outputs from an OpenAI Responses reply

Pure: no I/O.
"""
from __future__ import annotations

import hashlib
import json
import re

__all__ = ["SECTION_KINDS", "NOT_FOUND_REASONS", "LITERAL_NUMBER", "REPLY_SCHEMA",
           "INSTRUCTIONS", "reply_schema", "instructions", "reply_problems",
           "claim_reason", "check", "render", "to_text", "canonical", "payload_sha256",
           "served", "responses_mcp_payloads"]

SECTION_KINDS = ("summary", "details", "comparison")
NOT_FOUND_REASONS = ("no_evidence", "out_of_scope", "ambiguous")

# Digits in any script, and the number words a model uses to slip a figure past a
# digit check ("roughly half", "two million").
LITERAL_NUMBER = re.compile(
    r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|"
    r"hundred|thousand|million|billion|trillion|half|double|triple|percent)\b",
    re.IGNORECASE,
)

_QUOTES = "\"“”„«»‘‚"
_APOSTROPHES = "'’"
_AFTER_PLURAL_POSSESSIVE = " \t\n,;:.!?)"


def reply_schema(kinds=SECTION_KINDS, reasons=NOT_FOUND_REASONS) -> dict:
    """The reply shape as JSON Schema. `kinds=None` accepts any section kind.

    It is looser than `reply_problems`: the subset jsonschema_lite understands cannot
    say "a part is either text or a ref", so `check` re-checks the exact shape."""
    kind = {"type": "string"}
    if kinds is not None:
        kind["enum"] = list(kinds)
    part = {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "ref": {"type": "string"},
            "start": {"type": "integer", "minimum": 0},
            "end": {"type": "integer", "minimum": 0},
        },
        "additionalProperties": False,
    }
    claim = {
        "type": "object",
        "properties": {"parts": {"type": "array", "items": part}},
        "required": ["parts"],
        "additionalProperties": False,
    }
    section = {
        "type": "object",
        "properties": {"kind": kind, "claims": {"type": "array", "items": claim}},
        "required": ["kind", "claims"],
        "additionalProperties": False,
    }
    missing = {
        "type": "object",
        "properties": {"reason": {"type": "string", "enum": list(reasons)},
                       "subject": {"type": "string"}},
        "required": ["reason", "subject"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"sections": {"type": "array", "items": section},
                       "not_found": {"type": "array", "items": missing}},
        "required": ["sections", "not_found"],
        "additionalProperties": False,
    }


def instructions(kinds=SECTION_KINDS, reasons=NOT_FOUND_REASONS, *,
                 literal_numbers: bool = True, literal_quotes: bool = True) -> str:
    """The prompt fragment that tells the model how to write a reply `check` accepts.
    Pass the same options you pass to `check`, so the model is not told a rule that is
    not enforced, or punished for one it was not told."""
    kind_line = (f"K is one of: {', '.join(kinds)}." if kinds is not None
                 else "K is a short label for the section.")
    rules = [
        "Every claim cites at least one handle that a tool returned to you in this "
        "task. Never invent a handle or reuse one from memory.",
        "A span counts characters in the item's \"text\", from 0; \"end\" is "
        "exclusive and must be greater than \"start\".",
    ]
    if literal_numbers:
        rules.append("Never write a number in a text part, as digits or as words "
                     "(\"two\", \"half\", \"million\"). Cite the item or a span that "
                     "contains it.")
    if literal_quotes:
        rules.append("Never type a quotation or quotation marks in a text part. To "
                     "quote, cite a span; it is shown as a quotation.")
    rules.append("A claim that breaks a rule is dropped, not repaired. If the evidence "
                 "does not answer part of the question, say so in not_found instead "
                 "of guessing.")
    return (
        "Reply with JSON only, in this shape:\n"
        '{"sections": [{"kind": K, "claims": [{"parts": [PART, ...]}, ...]}, ...],\n'
        ' "not_found": [{"reason": R, "subject": "what you could not answer"}, ...]}\n'
        f"{kind_line} R is one of: {', '.join(reasons)}.\n"
        "A PART is exactly one of:\n"
        '  {"text": "your own words"}\n'
        '  {"ref": HANDLE}                         the served item, shown in full\n'
        '  {"ref": HANDLE, "start": i, "end": j}   characters i..j-1 of its text\n'
        "Parts are joined in order to make the claim's sentence.\n"
        "Rules:\n" + "\n".join(f"- {r}" for r in rules) + "\n"
    )


REPLY_SCHEMA = reply_schema()
INSTRUCTIONS = instructions()


def _is_int(value) -> bool:
    return type(value) is int    # bool is an int subclass; true/false is not an offset


def _part_problem(part) -> str | None:
    if not isinstance(part, dict):
        return "not an object"
    keys = set(part)
    if keys == {"text"}:
        if not isinstance(part["text"], str) or not part["text"]:
            return "text must be a non-empty string"
        return None
    if keys != {"ref"} and keys != {"ref", "start", "end"}:
        return f"keys must be {{text}}, {{ref}} or {{ref, start, end}}, got {sorted(keys)}"
    if not isinstance(part["ref"], str) or not part["ref"]:
        return "ref must be a non-empty string"
    if "start" in part and not (_is_int(part["start"]) and _is_int(part["end"])):
        return "start and end must be integers"
    return None


def reply_problems(reply, kinds=SECTION_KINDS, reasons=NOT_FOUND_REASONS, *,
                   subject_pattern: str | None = None) -> list[str]:
    """Readable reasons the reply is not the expected shape; [] when it is.

    Exact keys everywhere, at least one part per claim. `subject_pattern`, when given,
    must fullmatch every not_found subject."""
    if not isinstance(reply, dict) or set(reply) != {"sections", "not_found"}:
        return ["reply must be an object with exactly sections and not_found"]
    problems = []
    if not isinstance(reply["sections"], list):
        problems.append("sections must be a list")
    else:
        for s, section in enumerate(reply["sections"]):
            where = f"sections[{s}]"
            if not isinstance(section, dict) or set(section) != {"kind", "claims"}:
                problems.append(f"{where}: must be an object with exactly kind and claims")
                continue
            kind = section["kind"]
            if not isinstance(kind, str) or not kind or (kinds is not None
                                                         and kind not in kinds):
                problems.append(f"{where}.kind: {kind!r} is not an allowed kind")
            if not isinstance(section["claims"], list):
                problems.append(f"{where}.claims must be a list")
                continue
            for c, claim in enumerate(section["claims"]):
                cwhere = f"{where}.claims[{c}]"
                if not isinstance(claim, dict) or set(claim) != {"parts"}:
                    problems.append(f"{cwhere}: must be an object with exactly parts")
                    continue
                parts = claim["parts"]
                if not isinstance(parts, list) or not parts:
                    problems.append(f"{cwhere}.parts must be a non-empty list")
                    continue
                for p, part in enumerate(parts):
                    problem = _part_problem(part)
                    if problem:
                        problems.append(f"{cwhere}.parts[{p}]: {problem}")
    if not isinstance(reply["not_found"], list):
        problems.append("not_found must be a list")
    else:
        for n, entry in enumerate(reply["not_found"]):
            where = f"not_found[{n}]"
            if not isinstance(entry, dict) or set(entry) != {"reason", "subject"}:
                problems.append(f"{where}: must be an object with exactly reason and subject")
                continue
            if entry["reason"] not in reasons:
                problems.append(f"{where}.reason: {entry['reason']!r} is not an allowed reason")
            subject = entry["subject"]
            if not isinstance(subject, str) or not subject.strip():
                problems.append(f"{where}.subject must be a non-empty string")
            elif subject_pattern is not None and not re.fullmatch(subject_pattern, subject):
                problems.append(f"{where}.subject: {subject!r} does not match {subject_pattern}")
    return problems


def _has_literal_number(claim: dict) -> bool:
    return any(LITERAL_NUMBER.search(part["text"]) is not None
               for part in claim["parts"] if "text" in part)


def _has_literal_quote(claim: dict) -> bool:
    for part in claim["parts"]:
        if "text" not in part:
            continue
        text = part["text"]
        for i, ch in enumerate(text):
            if ch in _QUOTES:
                return True
            if ch not in _APOSTROPHES:
                continue
            # An apostrophe is fine inside a word (it's, O'Neil) and after a plural
            # (the companies' revenue, or "the companies'" just before a ref part).
            between_letters = 0 < i < len(text) - 1 and text[i - 1].isalpha() \
                and text[i + 1].isalpha()
            plural_possessive = i >= 2 and text[i - 2].isalpha() and text[i - 1] == "s" \
                and (i == len(text) - 1 or text[i + 1] in _AFTER_PLURAL_POSSESSIVE)
            if not (between_letters or plural_possessive):
                return True
    return False


def claim_reason(claim: dict, evidence: dict, *, literal_numbers: bool = True,
                 literal_quotes: bool = True, verify_fn=None) -> str | None:
    """Why the claim is dropped, or None when it stands. `claim` must already have the
    right shape (see `reply_problems`).

    Reasons, first match wins: no_reference, unknown_reference, span_outside_served,
    whatever `verify_fn(handle, item)` returns for a cited item (verify_error if it
    raises), literal_number, literal_quote. `verify_fn` is where a domain check goes,
    such as recomputing a derived figure from its inputs."""
    refs = [part for part in claim["parts"] if "ref" in part]
    if not refs:
        return "no_reference"
    if any(part["ref"] not in evidence for part in refs):
        return "unknown_reference"
    for part in refs:
        if "start" not in part:
            continue
        text = evidence[part["ref"]].get("text") if isinstance(evidence[part["ref"]], dict) \
            else None
        if not isinstance(text, str) or not 0 <= part["start"] < part["end"] <= len(text):
            return "span_outside_served"
    if verify_fn is not None:
        for handle in dict.fromkeys(part["ref"] for part in refs):
            try:
                reason = verify_fn(handle, evidence[handle])
            except Exception:
                # Fail closed: a check that cannot run has not passed.
                reason = "verify_error"
            if reason:
                return reason
    if literal_numbers and _has_literal_number(claim):
        return "literal_number"
    if literal_quotes and _has_literal_quote(claim):
        return "literal_quote"
    return None


def check(reply, evidence: dict, kinds=SECTION_KINDS, reasons=NOT_FOUND_REASONS, *,
          literal_numbers: bool = True, literal_quotes: bool = True, verify_fn=None,
          subject_pattern: str | None = None) -> dict:
    """Split a reply into the claims that stand and the ones that do not.

    Returns `{"schema_ok", "problems", "sections", "rejected", "not_found", "outcome"}`.
    A wrongly shaped reply keeps nothing: schema_ok False, outcome None, and `problems`
    says why. Otherwise `sections` keeps each section's surviving claims (a section left
    with none is dropped), `rejected` lists `{"section", "claim", "reason", "parts"}`,
    and `outcome` is "answered" (nothing dropped or missing), "partial", or "not_found"
    (no claim survived)."""
    problems = reply_problems(reply, kinds, reasons, subject_pattern=subject_pattern)
    if problems:
        return {"schema_ok": False, "problems": problems, "sections": [], "rejected": [],
                "not_found": [], "outcome": None}

    sections, rejected = [], []
    for s, section in enumerate(reply["sections"]):
        kept = []
        for c, claim in enumerate(section["claims"]):
            reason = claim_reason(claim, evidence, literal_numbers=literal_numbers,
                                  literal_quotes=literal_quotes, verify_fn=verify_fn)
            if reason is None:
                kept.append(claim)
            else:
                rejected.append({"section": s, "claim": c, "reason": reason,
                                 "parts": claim["parts"]})
        if kept:
            sections.append({"kind": section["kind"], "claims": kept})

    not_found = reply["not_found"]
    if not sections:
        outcome = "not_found"
    elif rejected or not_found:
        outcome = "partial"
    else:
        outcome = "answered"
    return {"schema_ok": True, "problems": [], "sections": sections, "rejected": rejected,
            "not_found": not_found, "outcome": outcome}


def render(checked: dict, evidence: dict) -> list[dict]:
    """The kept sections with every ref part given a `rendered` copy of its evidence
    item: the item's fields plus `handle`, and for a span, `text` cut to the span with
    `start`/`end`. Text parts pass through. Call it on `check`'s result, so every ref
    is known to resolve."""
    out = []
    for section in checked["sections"]:
        claims = []
        for claim in section["claims"]:
            parts = []
            for part in claim["parts"]:
                part = dict(part)
                if "ref" in part:
                    item = dict(evidence[part["ref"]])
                    item["handle"] = part["ref"]
                    if "start" in part:
                        item["text"] = item["text"][part["start"]:part["end"]]
                        item["start"], item["end"] = part["start"], part["end"]
                    part["rendered"] = item
                parts.append(part)
            claims.append({**claim, "parts": parts})
        out.append({**section, "claims": claims})
    return out


def to_text(rendered: list, *, quote_spans: bool = True) -> str:
    """One line per claim: text parts as written, refs as their evidence text. Spans
    are wrapped in curly quotes, since a span is a quotation."""
    lines = []
    for section in rendered:
        for claim in section["claims"]:
            pieces = []
            for part in claim["parts"]:
                if "rendered" not in part:
                    pieces.append(part["text"])
                    continue
                text = str(part["rendered"].get("text", part["ref"]))
                pieces.append(f"“{text}”" if quote_spans and "start" in part else text)
            lines.append("".join(pieces))
    return "\n".join(lines)


def canonical(obj) -> bytes:
    """The bytes a payload is hashed over: sorted keys, no whitespace, UTF-8. Two sides
    that hash the same object this way agree whatever order or spacing it travelled in."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def payload_sha256(obj) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def _default_evidence(payload):
    items = payload.get("evidence") if isinstance(payload, dict) else None
    if isinstance(items, dict):
        for handle, item in items.items():
            if isinstance(item, dict):
                yield handle, item
    elif isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("handle"), str):
                yield item["handle"], item


def served(entries, payloads, *, evidence_fn=None) -> dict:
    """Evidence by handle, from the payloads the model saw that were recorded as served.

    `entries` are call records with `disposition` and `payload_sha256` (what
    `toolbudget.Budget.entries` returns). `payloads` are what the model saw, as JSON
    text or decoded objects. A payload counts only if its canonical hash belongs to an
    entry with disposition "served"; one the model saw altered, or that no tool call
    produced, contributes nothing. `evidence_fn(payload)` yields `(handle, item)`; the
    default reads `payload["evidence"]`, either `{handle: item}` or a list of items that
    each carry `"handle"`."""
    recorded = {entry.get("payload_sha256") for entry in entries
                if isinstance(entry, dict) and entry.get("disposition") == "served"}
    recorded.discard(None)
    extract = evidence_fn or _default_evidence
    evidence = {}
    for payload in payloads:
        if isinstance(payload, (bytes, bytearray)):
            payload = payload.decode("utf-8", "replace")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (ValueError, RecursionError):
                continue
        try:
            digest = payload_sha256(payload)
        except (TypeError, ValueError, RecursionError):
            continue
        if digest not in recorded:
            continue
        for handle, item in extract(payload):
            evidence[handle] = item
    return evidence


def responses_mcp_payloads(response) -> list[str]:
    """The output text of each completed, error-free `mcp_call` item in an OpenAI
    Responses API reply, ready for `served`."""
    output = response.get("output") if isinstance(response, dict) else None
    if not isinstance(output, list):
        return []
    return [item["output"] for item in output
            if isinstance(item, dict) and item.get("type") == "mcp_call"
            and item.get("status") == "completed" and item.get("error") is None
            and isinstance(item.get("output"), str)]
