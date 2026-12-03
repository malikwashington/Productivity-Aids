"""Find which known entities a piece of text names, deterministically.

The entity table is plain data, one record per entity:

    {"id": "ACME", "name": "Acme Holdings Inc", "names": ["acme holdings", "acme"],
     "former_names": ["acme widget co"], "aliases": ["ACME.B"], "group": "Widgets"}

  id            the identifier text may use as-is ("ACME"); matched case-insensitively
                by `lookup`, and only when written in capitals by `resolve`
  name          display name
  names         other names it goes by, in any case or punctuation
  former_names  names it used to go by; any later entity's current name wins
  aliases       alternate identifiers (another share class, an old code), matched
                like the id
  group         a category label ("Widgets"), or null

Only `id` and `name` are required; extra fields are kept and ignored. A table adds
table-wide entries beside the records:

    {"entities": [...],
     "aliases": {"acme co": "ACME"},           nickname -> id
     "groups": {"widget makers": ["Widgets"]}, phrase -> group labels
     "id_stop_words": ["IT", "ON"],            ids that are also ordinary words
     "common_words": ["target"]}               names that count only when capitalised

`lookup(table, text)` answers "which entity is this?" for a short string, through an
ordered cascade whose `how` says which step matched. `resolve(table, text)` finds every
entity a sentence mentions, with offsets into the original text. `effective_scope`,
`ranking_count` and `spelling_names` turn a resolution into what the rest of a
pipeline needs: the ids to query, a "top N" request, and the names an answer must
spell correctly (`spelling_names` feeds a spelling check of generated text).

Matching is on normalised words: casefolded, "&" read as "and", apostrophes dropped,
any other non-alphanumeric character a word break. Stdlib only, no I/O but `load`.
"""
from __future__ import annotations

import hashlib
import json
import re
from difflib import SequenceMatcher
from typing import Callable, NamedTuple

__all__ = ["NEAREST_CUTOFF", "NEAREST_COUNT", "MAX_MENTIONS", "Table", "normalise",
           "share_class_keys", "make_table", "load", "lookup", "resolve",
           "effective_scope", "ranking_count", "spelling_names"]

# difflib ratio below which a spelling is not offered as "did you mean". 0.6 is
# difflib's own get_close_matches default; it keeps one-typo names and drops strangers.
NEAREST_CUTOFF = 0.6
NEAREST_COUNT = 3
# A sentence naming more than this many entities is a list to be handled another way.
MAX_MENTIONS = 12

_APOSTROPHES = "'’"
_WORD = re.compile(r"[^\W_]+")
_ID_TOKEN = re.compile(r"(?<!\w)[A-Z][A-Z0-9]*(?:[.-][A-Z])?(?!\w)")
_POSSESSIVE = re.compile(r"(?<=\w)['’][sS](?!\w)")
_TABLE_KEYS = ("entities", "aliases", "groups", "id_stop_words", "common_words")


class Table(NamedTuple):
    entities: tuple       # entity records, as given
    aliases: dict         # nickname -> id
    groups: dict          # phrase -> tuple of group labels
    id_stop_words: frozenset
    common_words: frozenset
    sha256: str           # of the canonical table content, to stamp resolutions with


def _words(text: str, strip_possessives: bool = False) -> list:
    """[(word, start, end)] over the normalised text, offsets into `text`.

    Casefolding and "&" -> " and " can lengthen the text ("ß" -> "ss"), so every
    output character keeps the span of the input character it came from."""
    possessive_s = set()
    if strip_possessives:
        possessive_s = {match.end() - 1 for match in _POSSESSIVE.finditer(text)}
    parts, offsets = [], []
    for index, char in enumerate(text):
        if index in possessive_s:
            # Drop the "s" of "Acme's" but keep it inside the matched span.
            offsets[-1] = (offsets[-1][0], index + 1)
            continue
        if char in _APOSTROPHES:
            continue
        part = " and " if char == "&" else char.casefold()
        parts.append(part)
        offsets.extend([(index, index + 1)] * len(part))
    folded = "".join(parts)
    return [(match.group(), offsets[match.start()][0], offsets[match.end() - 1][1])
            for match in _WORD.finditer(folded)]


def normalise(text) -> str:
    """"Smith & Sons, Inc." -> "smith and sons inc"; "O'Brien’s" -> "obriens"."""
    return " ".join(word for word, _, _ in _words(text or ""))


def share_class_keys(token: str) -> set:
    """Keys under which two identifier spellings count as one entity's variants.

    "BRK.B", "BRK-B", "brk/b" and "BRKB" share the key "BRKB"; a one-letter class
    suffix also yields the base ("BRK"), so "BRK.A" finds the entity listed as
    "BRK.B". Pass another callable as `variant` for other identifier schemes."""
    text = token.strip().upper()
    keys = {re.sub(r"[\s./-]+", "", text)}
    base = re.fullmatch(r"([A-Z0-9]+)[\s./-][A-Z]", text)
    if base:
        keys.add(base.group(1))
    keys.discard("")
    return keys


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _validate(entities, aliases, groups, id_stop_words, common_words) -> list:
    errors = []
    if not isinstance(entities, (list, tuple)):
        return [f"entities: expected a list, got {type(entities).__name__}"]
    owner = {}       # uppercased id or alias -> id of the entity that claims it
    seen_ids = set()
    for index, record in enumerate(entities):
        where = f"entities[{index}]"
        if not isinstance(record, dict):
            errors.append(f"{where}: expected an object, got {type(record).__name__}")
            continue
        entity_id = record.get("id")
        if not isinstance(entity_id, str) or not entity_id.strip():
            errors.append(f"{where}: id must be a non-empty string, got {entity_id!r}")
            continue
        where = f"entity {entity_id!r}"
        if entity_id.strip().upper() in seen_ids:
            errors.append(f"{where}: duplicate id")
            continue
        seen_ids.add(entity_id.strip().upper())
        if not isinstance(record.get("name"), str) or not record["name"].strip():
            errors.append(f"{where}: name must be a non-empty string")
        for field in ("names", "former_names", "aliases"):
            if field in record and not _strings(record[field]):
                errors.append(f"{where}: {field} must be a list of strings")
        if record.get("group") is not None and not isinstance(record["group"], str):
            errors.append(f"{where}: group must be a string or null")
        spellings = [entity_id] + (record.get("aliases") if _strings(record.get("aliases"))
                                   else [])
        for spelling in spellings:
            key = spelling.strip().upper()
            if key in owner and owner[key] != entity_id:
                errors.append(f"{where}: {spelling!r} is already the id or an alias of "
                              f"{owner[key]!r}")
            owner.setdefault(key, entity_id)
    ids = {record["id"] for record in entities
           if isinstance(record, dict) and isinstance(record.get("id"), str)}
    if not isinstance(aliases, dict):
        errors.append(f"aliases: expected an object, got {type(aliases).__name__}")
    else:
        for alias, target in aliases.items():
            if not normalise(alias):
                errors.append(f"aliases: {alias!r} has no letters or digits")
            if target not in ids:
                errors.append(f"aliases: {alias!r} points to unknown id {target!r}")
    if not isinstance(groups, dict) or not all(_strings(labels) for labels in groups.values()):
        errors.append("groups: expected an object of phrase -> list of group labels")
    for field, value in (("id_stop_words", id_stop_words), ("common_words", common_words)):
        if isinstance(value, str) or not _strings(list(value) if hasattr(value, "__iter__")
                                                  else value):
            errors.append(f"{field}: expected a list of strings")
    return errors


def make_table(entities, aliases=None, groups=None, id_stop_words=(),
               common_words=()) -> Table:
    """A `Table` from records built in code. Raises ValueError listing every problem:
    a duplicate id, an id or alias claimed by two entities, a nickname pointing at an
    id the table does not have, a malformed field."""
    aliases = {} if aliases is None else aliases
    groups = {} if groups is None else groups
    errors = _validate(entities, aliases, groups, id_stop_words, common_words)
    if errors:
        raise ValueError("entity table: " + "; ".join(errors))
    content = {"entities": list(entities), "aliases": aliases, "groups": groups,
               "id_stop_words": sorted(id_stop_words), "common_words": sorted(common_words)}
    digest = hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":")).encode("utf-8")).hexdigest()
    return Table(
        entities=tuple(entities),
        aliases=dict(aliases),
        groups={phrase: tuple(labels) for phrase, labels in groups.items()},
        id_stop_words=frozenset(word.upper() for word in id_stop_words),
        common_words=frozenset(normalise(word) for word in common_words),
        sha256=digest,
    )


def load(path) -> Table:
    """The table in the JSON file at `path` (shape in the module docstring). Keys
    starting with "_" are comments. Raises ValueError naming the file and every
    problem, including an unknown top-level key, which is usually a typo."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object, got {type(data).__name__}")
    unknown = sorted(key for key in data if key not in _TABLE_KEYS and not key.startswith("_"))
    if unknown:
        raise ValueError(f"{path}: unknown keys {unknown}; expected {list(_TABLE_KEYS)}")
    if "entities" not in data:
        raise ValueError(f"{path}: missing \"entities\"")
    try:
        return make_table(data["entities"], data.get("aliases", {}), data.get("groups", {}),
                          data.get("id_stop_words", []), data.get("common_words", []))
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc


def _found(record, how) -> dict:
    return {"status": "found", "id": record["id"], "name": record["name"], "how": how}


def _by_id(table) -> dict:
    return {record["id"]: record for record in table.entities}


def lookup(table: Table, text: str, variant: Callable | None = share_class_keys) -> dict:
    """Which entity `text` names, trying in order (the first match wins):

      "id"           the text is an entity's id (any case)
      "alias"        it is one of the table's nicknames
      "variant"      it is one of an entity's `aliases`, or shares a `variant(text)` key
                     with exactly one entity's id or aliases; None disables keys
      "name"         it is the entity's name or one of its `names`
      "former name"  it is one of its `former_names`

    Found: {"status": "found", "id", "name", "how"}. Otherwise {"status": "unknown",
    "nearest": [{"id", "name", "score"}]}, up to 3 entities whose closest spelling has
    a difflib ratio >= 0.6, best first, ties by id. An ambiguous variant key (two
    entities) does not match.
    """
    token = (text or "").strip().upper()
    phrase = normalise(text)
    records = _by_id(table)
    for record in table.entities:
        if record["id"].upper() == token:
            return _found(record, "id")

    for alias, target in table.aliases.items():
        if phrase and phrase == normalise(alias):
            return _found(records[target], "alias")

    for record in table.entities:
        if token in (alias.upper() for alias in record.get("aliases", ())):
            return _found(record, "variant")
    if variant is not None and token:
        wanted = variant(token)
        hits = [record for record in table.entities
                if any(wanted & variant(spelling)
                       for spelling in (record["id"], *record.get("aliases", ())))]
        if len(hits) == 1:
            return _found(hits[0], "variant")

    if phrase:
        for record in table.entities:
            if phrase == normalise(record["name"]) or \
                    phrase in (normalise(name) for name in record.get("names", ())):
                return _found(record, "name")
        for record in table.entities:
            if phrase in (normalise(name) for name in record.get("former_names", ())):
                return _found(record, "former name")

    return {"status": "unknown", "nearest": _nearest(table, phrase)}


def _nearest(table, phrase) -> list:
    if not phrase:
        return []
    nicknames = {}
    for alias, target in table.aliases.items():
        nicknames.setdefault(target, []).append(normalise(alias))
    scored = []
    for record in table.entities:
        spellings = [normalise(record["name"]),
                     *(normalise(name) for name in record.get("names", ())),
                     *(normalise(name) for name in record.get("former_names", ())),
                     *(alias.lower() for alias in record.get("aliases", ())),
                     *nicknames.get(record["id"], ())]
        score = max(SequenceMatcher(None, phrase, spelling).ratio() for spelling in spellings)
        if score >= NEAREST_CUTOFF:
            scored.append((-score, record["id"], record["name"]))
    return [{"id": entity_id, "name": name, "score": round(-score, 3)}
            for score, entity_id, name in sorted(scored)[:NEAREST_COUNT]]


def _phrase_spans(text, phrases):
    """(start, end, phrase) for every run of words in `text` that is in `phrases`,
    read once as written and once with possessive "'s" dropped."""
    lengths = sorted({len(phrase.split()) for phrase in phrases if phrase})
    for strip_possessives in (False, True):
        words = _words(text, strip_possessives)
        for index, (_, start, _) in enumerate(words):
            for length in lengths:
                end_index = index + length
                if end_index > len(words):
                    break
                phrase = " ".join(word for word, _, _ in words[index:end_index])
                if phrase in phrases:
                    yield start, words[end_index - 1][2], phrase


def _name_index(table) -> dict:
    """normalised phrase -> (record, how). Former names lose to any current name, and
    a nickname overrides both, so a renamed entity's old name never shadows a new one."""
    names = {}
    for record in table.entities:
        for name in record.get("former_names", ()):
            names.setdefault(normalise(name), (record, "former name"))
    for record in table.entities:
        for name in (record["name"], *record.get("names", ())):
            phrase = normalise(name)
            previous = names.get(phrase)
            if previous is None or previous[1] == "former name":
                names[phrase] = (record, "name")
    records = _by_id(table)
    for alias, target in table.aliases.items():
        names[normalise(alias)] = (records[target], "alias")
    names.pop("", None)
    return names


def _resolve_groups(table, text) -> list:
    phrases = {normalise(phrase): tuple(labels) for phrase, labels in table.groups.items()}
    members = {}
    for record in table.entities:
        label = record.get("group")
        if not label:
            continue
        members.setdefault(label, []).append(record["id"])
        phrase = normalise(label)
        # The label read singular and plural: "Regional Banks" also matches "regional bank".
        other = phrase[:-1] if phrase.endswith("s") else phrase + "s"
        for spelling in (phrase, other):
            labels = phrases.setdefault(spelling, ())
            if label not in labels:
                phrases[spelling] = (*labels, label)
    phrases.pop("", None)

    results, seen, end_of_span = [], set(), 0
    for start, end, phrase in sorted(_phrase_spans(text, phrases),
                                     key=lambda span: (span[0], -span[1])):
        if start < end_of_span:
            continue
        end_of_span = end
        for label in phrases[phrase]:
            if label not in seen:
                seen.add(label)
                results.append({"label": label, "text": text[start:end],
                                "members": sorted(members.get(label, ()))})
    return results


def resolve(table: Table, text: str, limit: int = MAX_MENTIONS) -> dict:
    """Every entity `text` mentions, in order of first mention, at most `limit`.

    Identifier-shaped tokens written in capitals ("ACME", "ACME.B") count when they are
    an id or alias and not in the table's `id_stop_words`. Then names, nicknames and
    former names are matched as whole-word phrases, longest first, on spans no earlier
    match took; a name listed in `common_words` counts only when written with a
    capital. One entity named several ways is listed once, under its first mention.

    Returns {"entities": [{"id", "name", "how", "text"}], "groups": [...],
    "table_sha256"}. `how` is "id", "variant", "alias", "name" or "former name";
    `text` is the span as written. Only when no entity is named, group phrases are
    matched into "groups": [{"label", "text", "members": [ids]}], and a ranking request
    ("top five", "largest 10") adds "largest": the count, or True when none is given.
    """
    text = text or ""
    spellings = {}
    for record in table.entities:
        spellings.setdefault(record["id"].upper(), (record, "id"))
    for record in table.entities:
        for alias in record.get("aliases", ()):
            spellings.setdefault(alias.upper(), (record, "variant"))
    for word in table.id_stop_words:
        spellings.pop(word, None)

    hits, occupied = [], set()
    for match in _ID_TOKEN.finditer(text):
        found = spellings.get(match.group())
        if found is not None and len(match.group()) >= 2:
            start, end = match.span()
            hits.append((start, end, found))
            occupied.update(range(start, end))

    names = _name_index(table)
    spans = sorted(_phrase_spans(text, names),
                   key=lambda span: (-len(span[2]), span[0], -span[1]))
    for start, end, phrase in spans:
        if phrase in table.common_words and not text[start].isupper():
            continue
        positions = range(start, end)
        if not occupied.isdisjoint(positions):
            continue
        hits.append((start, end, names[phrase]))
        occupied.update(positions)

    entities, seen = [], set()
    for start, end, (record, how) in sorted(hits, key=lambda hit: hit[0]):
        if record["id"] in seen:
            continue
        seen.add(record["id"])
        entities.append({"id": record["id"], "name": record["name"], "how": how,
                         "text": text[start:end]})
        if len(entities) >= limit:
            break

    resolution = {"entities": entities,
                  "groups": [] if hits else _resolve_groups(table, text),
                  "table_sha256": table.sha256}
    if not hits:
        count = ranking_count(text)
        if count is not None:
            resolution["largest"] = count
    return resolution


def effective_scope(resolution, given_ids) -> dict:
    """Which ids to work on when the text names entities and the user also picked some.

    Named entities override a disjoint user selection, which is reported in
    "set_aside" so the caller can say so instead of silently ignoring it. When they
    overlap, both are kept. Returns {"ids", "how", "set_aside"} with "how" one of
    "open" (nothing named or given), "named", "given", "named_and_given".
    """
    named = {}
    if isinstance(resolution, dict) and "error" not in resolution:
        named = dict.fromkeys(item["id"] for item in resolution.get("entities", ()))
    given = dict.fromkeys(given_ids or ())
    if not given:
        return {"ids": list(named), "how": "named" if named else "open", "set_aside": []}
    if not named:
        return {"ids": list(given), "how": "given", "set_aside": []}
    if not named.keys().isdisjoint(given):
        return {"ids": list({**named, **given}), "how": "named_and_given", "set_aside": []}
    return {"ids": list(named), "how": "named", "set_aside": list(given)}


_COUNT_WORDS = {
    word: count for count, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen twenty".split(), start=1)
}
for _tens, _word in ((20, "twenty"), (30, "thirty"), (40, "forty")):
    for _unit, _value in tuple(_COUNT_WORDS.items())[:9]:
        _COUNT_WORDS[f"{_word} {_unit}"] = _tens + _value
    _COUNT_WORDS[_word] = _tens
_COUNT_WORDS["fifty"] = 50
del _tens, _word, _unit, _value

_SCALE_WORD = "hundred|thousand|million|billion|trillion"
_NUMBER_WORD = (
    "zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    "fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|"
    f"fifty|sixty|seventy|eighty|ninety|{_SCALE_WORD}"
)
_DIGIT_COUNT = rf"[0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?(?:[\s-]+(?:{_SCALE_WORD})\b)*"
_WORD_COUNT = rf"(?:{_NUMBER_WORD})\b(?:[\s-]+(?:and\s+)?(?:{_NUMBER_WORD})\b)*"
# Each alternative must match atomically: backtracking into "1,000.5" could otherwise
# settle on "1" and read a count out of a larger number. `(?>...)` needs Python 3.11,
# so the atomic group is spelled as a lookahead capture plus backreference, which
# Python never backtracks into.
_COUNT = (rf"(?=(?P<digits>{_DIGIT_COUNT}))(?P=digits)"
          rf"|(?=(?P<words>{_WORD_COUNT}))(?P=words)")
_COUNT_BEFORE = re.compile(rf"\b(?<!\w[-./])(?<![\d,.])({_COUNT})[\s-]+\Z", re.IGNORECASE)
_COUNT_AFTER = re.compile(rf"[\s-]+({_COUNT})\b(?![-./]\w)", re.IGNORECASE)
_RANKING = re.compile(r"\b(?:largest|biggest|top)\b", re.IGNORECASE)


def ranking_count(text: str):
    """How many a ranking request asks for: "top five" -> 5, "largest 10" -> 10,
    "the 3 biggest" -> 3. True when there is a ranking word but no usable count (none
    given, a year such as "top 2024", or more than 50); None when there is no ranking
    word."""
    ranking = _RANKING.search(text or "")
    if ranking is None:
        return None
    for match in (_COUNT_AFTER.match(text, ranking.end()),
                  _COUNT_BEFORE.search(text, 0, ranking.start())):
        if match is None:
            continue
        count = match.group(1).lower()
        if count[0].isdigit():
            if len(count) == 4 and count.isdecimal():
                continue
            digits = count.replace(",", "").lstrip("0")
            if digits.isdecimal() and len(digits) <= 2 and int(digits) <= 50:
                return int(digits)
            return True
        return _COUNT_WORDS.get(re.sub(r"[\s-]+", " ", count), True)
    return True


def spelling_names(table: Table, scope_ids, min_length: int = 6) -> dict:
    """Name words an answer about `scope_ids` should spell exactly, for a spelling check.

    {"scope": {id: [words]}, "known": [words]}: "scope" holds the words of each in-scope
    entity's names, "known" every name word in the table, so a correctly spelled other
    entity is not flagged. Words are letter runs of at least `min_length` characters
    from the normalised names; shorter words are too easily a real word one typo away.
    Ids not in the table (or matching an alias) are skipped.
    """
    letters = re.compile(rf"[^\W\d_]{{{min_length},}}")
    known = {word for alias in table.aliases for word in letters.findall(normalise(alias))}
    words_by_id, owner = {}, {}
    for record in table.entities:
        words = {word for name in (record["name"], *record.get("names", ()),
                                   *record.get("former_names", ()))
                 for word in letters.findall(normalise(name))}
        known.update(words)
        words_by_id[record["id"]] = words
        for spelling in (record["id"], *record.get("aliases", ())):
            owner.setdefault(spelling.upper(), record["id"])
    scope = {}
    for given in scope_ids or ():
        entity_id = owner.get(str(given).upper())
        if entity_id is not None:
            scope[entity_id] = sorted(words_by_id[entity_id])
    return {"scope": dict(sorted(scope.items())), "known": sorted(known)}
