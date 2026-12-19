# KB ID

Give every business definition a stable, content-addressed id, then find the duplicates and the
contradictions.

**Technology:** Python 3.9+ (standard library only)

## Why

Answers *"how many distinct definitions are there really, and where does one field get defined two
different ways?"*

In a catalog of thousands of columns the same sentence is written out hundreds of times, with and
without a full stop. Hashing the normalised text turns each distinct definition into one id:

```
KB-170db2aef079  Primary contact email address for the customer.
```

The id comes from the text, so it is the same in every file, every run and every repo — there is no
registry to keep in sync and nothing to allocate. Reference a definition by id and you can *prove*
two columns share one, instead of hoping they do.

## What it finds

| | Means | Why it matters |
|---|---|---|
| **duplicates** | one definition used by many columns | the definition is the unit of maintenance, not the column — fix it once |
| **conflicts** | one field name defined differently in different objects | the problem this exists for: two readings of the same field, both in production |
| **variants** | one wording differing only in punctuation, case or word order | the same sentence wearing two ids; merge them |

## Usage

```bash
# what is this definition's id?
python kb_id.py id "Primary contact email address for the customer."

# add a kb_id column to a catalog CSV
python kb_id.py assign --csv columns.csv --text-column business_definition

# the full picture, with CSVs to work from
python kb_id.py report --csv columns.csv --text-column business_definition \
                       --name-column column --object-column view --out-dir .
```

| Flag | Meaning |
|---|---|
| `--csv` | UTF-8 CSV with headers (a BOM is tolerated) |
| `--text-column` | the column holding the definition text |
| `--name-column` | the field name — **required for conflict detection** |
| `--object-column` | the table or view name, shown alongside each rival reading |
| `--out`, `--id-column`, `--force` | *(assign)* output path, id column name, recompute an existing one |
| `--out-dir` | *(report)* also write the three CSVs below |
| `--prefix`, `--length` | id shape (default `KB`, 12 hex characters) |

`report` exits 1 when there are conflicts, so it works as a CI gate on a catalog.
`assign` refuses to overwrite an existing id column unless you pass `--force`.

## Output

`report --out-dir` writes:

| File | Columns |
|---|---|
| `kb_definitions.csv` | `kb_id, definition, uses, fields, objects` — every distinct definition, most-used first |
| `kb_conflicts.csv` | `field, kb_id, definition, objects` — one row per rival reading of a field |
| `kb_variants.csv` | `words, kb_id, definition, uses` — ids that share a word-bag |

```
conflicts: 1 field name(s) with more than one definition
  order_id  (2 readings)
    KB-e53fa5897aac  The order this shipment was raised for.   [c.s.v_shipment]
    KB-fa5e2e13638b  Unique identifier for the order.          [c.s.v_customer, c.s.v_order]
```

## How normalization works

The id is taken from the definition after: whitespace collapsed (including non-breaking spaces),
wrapping quotes / brackets / markdown emphasis stripped, trailing stops and commas removed, and
case-folded. So these are **one** id:

```
"Primary contact email address for the customer."
primary contact email address for the customer
   Primary   contact email address for the customer
```

Variant detection goes one step further, on a *bag of meaningful words* with stopwords removed — so
an internal comma or a reordered clause still groups together, while remaining two distinct ids. That
is deliberate: the ids differ because the text differs, and the variant report is how you decide
whether that difference was meant.

## Notes

- A row with no definition text gets **no id** (an empty cell), never a hash of the empty string.
- 12 hex characters is 48 bits. For catalogs in the thousands the collision risk is negligible;
  `--length` raises it if you want more headroom.
- Pairs naturally with `../knowledge-pack/` (carry `kb_id` into the generated pages so a definition
  can be cited) and `../column-classify/` (a conflict on a sensitive field is worth resolving first).
