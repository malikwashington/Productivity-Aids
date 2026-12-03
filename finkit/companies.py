"""S&P 500 companies as an entity table: who a question or a document is about.

`companies.json` is in the llmkit.entities table shape, so
`llmkit.entities.load("finkit/companies.json")` reads it as is. 500 companies,
captured 2026-12-01. One record:

    {"id": "GOOGL", "name": "Alphabet Inc.", "names": ["alphabet"],
     "former_names": [], "aliases": ["GOOG"], "group": "Communication Services",
     "cik": 1652044, "tickers": ["GOOGL", "GOOG"],
     "sub_industry": "Interactive Media & Services",
     "sic": "7370", "sic_label": "Services-Computer Programming, Data Processing, Etc."}

- `id` is the primary ticker; `tickers` lists every listed share class.
- `name` is the registrant name as SEC prints it.
- `names` and `former_names` are normalised (`normalise()` below, legal
  suffixes such as "inc" dropped).
- `aliases` are alternate identifiers only: the other share classes and their
  spellings ("BRK-B", "BRK.A") and old codes. Nicknames ("bofa", "google")
  are in the table-level `aliases` map, nickname -> id.
- `group` is the GICS sector. GICS assignments are MSCI/S&P property and this
  copy, taken from Wikipedia, is unlicensed: fine for a prototype, not for a
  client deliverable without a licensed source.
- `predecessor_ciks` is present on the two companies that re-registered under
  a new CIK (BlackRock, ExxonMobil); their filings before the change are under
  the old number.

Table-level: `id_stop_words` are tickers that are ordinary words ("ALL", "ON",
"NOW"); `common_words` are company names that are ordinary words ("target",
"block"). `groups` is empty because the curated phrases ("big pharma",
"chipmakers") name GICS sub-industries, not sectors; they are kept in the
comment key `_sub_industry_groups`. `table_data(group="sub_industry")` returns
the table regrouped by sub-industry with those phrases as `groups`.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import List

__all__ = ["DEFAULT_PATH", "ENTITY_FIELDS", "TABLE_KEYS", "normalise", "load", "entities",
           "table_data", "validate_entities"]

DEFAULT_PATH = Path(__file__).resolve().with_name("companies.json")
ENTITY_FIELDS = ("id", "name", "names", "former_names", "aliases", "group")
TABLE_KEYS = ("entities", "aliases", "groups", "id_stop_words", "common_words")


def normalise(text: str) -> str:
    """The spelling `names` and `former_names` are stored in: case folded,
    "&" read as "and", apostrophes dropped, other punctuation a space."""
    text = text.casefold().replace("&", " and ").replace("'", "").replace("’", "")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def validate_entities(records) -> list:
    """Return `records` unchanged, or raise ValueError naming the first record
    that does not have the entity-table shape: a unique non-empty string `id`,
    a non-empty string `name`, lists of strings `names`, `former_names` and
    `aliases`, a string or None `group`, and no id or alias claimed by two
    records (compared without case). Other fields are kept as they are."""
    if not isinstance(records, list):
        raise ValueError("entities must be a list")
    owner = {}
    for index, record in enumerate(records):
        where = f"entity {index}"
        if not isinstance(record, dict):
            raise ValueError(f"{where} must be an object")
        missing = [key for key in ENTITY_FIELDS if key not in record]
        if missing:
            raise ValueError(f"{where} is missing {', '.join(missing)}")
        if not isinstance(record["id"], str) or not record["id"].strip():
            raise ValueError(f"{where} id must be a non-empty string")
        where = f"entity {record['id']!r}"
        if not isinstance(record["name"], str) or not record["name"].strip():
            raise ValueError(f"{where} name must be a non-empty string")
        for key in ("names", "former_names", "aliases"):
            if not _strings(record[key]):
                raise ValueError(f"{where} {key} must be a list of strings")
        if record["group"] is not None and not isinstance(record["group"], str):
            raise ValueError(f"{where} group must be a string or null")
        for spelling in (record["id"], *record["aliases"]):
            key = spelling.strip().upper()
            if key in owner:
                raise ValueError(f"{where}: {spelling!r} is already the id or an alias of {owner[key]!r}")
            owner[key] = record["id"]
    return records


def load(path=None) -> dict:
    """The whole file, validated. Defaults to the bundled companies.json."""
    path = Path(path or DEFAULT_PATH)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    unknown = sorted(key for key in data if key not in TABLE_KEYS and not key.startswith("_"))
    if unknown:
        raise ValueError(f"{path}: unknown keys {unknown}")
    records = validate_entities(data.get("entities"))
    ids = {record["id"] for record in records}
    for nickname, target in data.get("aliases", {}).items():
        if target not in ids:
            raise ValueError(f"{path}: nickname {nickname!r} points to unknown id {target!r}")
    for key in ("id_stop_words", "common_words"):
        if not _strings(data.get(key, [])):
            raise ValueError(f"{path}: {key} must be a list of strings")
    return data


def entities(path=None) -> List[dict]:
    """Just the entity records."""
    return load(path)["entities"]


def table_data(path=None, group: str = "sector") -> dict:
    """The table-level keys only (no "_" comments), ready for
    `llmkit.entities.make_table(**table_data())`. With group="sub_industry",
    each record's `group` is its GICS sub-industry and `groups` holds the
    curated sub-industry phrases ("big pharma" -> Pharmaceuticals, Biotechnology)."""
    if group not in ("sector", "sub_industry"):
        raise ValueError("group must be 'sector' or 'sub_industry'")
    data = load(path)
    table = {key: data[key] for key in TABLE_KEYS if key in data}
    if group == "sub_industry":
        table["entities"] = [dict(record, group=record["sub_industry"]) for record in data["entities"]]
        table["groups"] = data.get("_sub_industry_groups", {})
    return table
