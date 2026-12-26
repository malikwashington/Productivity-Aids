# Report Pin

Pin report and view definitions by content hash, then detect drift.

**Technology:** Python 3.9+ (sqlglot only for `--normalize ast`)

## Why

Answers *"is this report still the report we signed off?"*. A report is only as trustworthy as the
views underneath it, and those change without the report changing. The usual way you find out is a
user noticing the numbers moved.

This is the complement to `Reports/reference-compare/`: that compares **outputs** after the fact,
this catches a changed **definition** before you bother running anything.

Certification is a hash over both halves:

```
certified_sha256 = sha256(sql_sha256 + objects_sha256)
```

so a report is bound to the exact definitions it was tested against. Change the report SQL or any
view it reads, and the recomputed hash no longer matches — the report loses `certified` on the next
`pin` or `verify`. Nothing re-certifies itself; re-certifying is an explicit, dated, attributed act.

## Usage

```bash
# first pin: hash every object, and every report that reads them
python report_pin.py pin --sql-dir ./ddl --reports defs.json

# sign off a report that has passed its parity test
python report_pin.py certify --report RPT-001 --by "A. Analyst"

# in CI, or before trusting a number: exit 1 on any drift
python report_pin.py verify --sql-dir ./ddl --reports defs.json

# what is pinned, and what is certified
python report_pin.py show --report RPT-001
```

### Inputs

| Flag | Meaning |
|---|---|
| `--sql-dir` | folder of `.sql` files, one per deployed object; the object id is the **file stem** (`c.s.v_order.sql` → `c.s.v_order`). Repeatable. |
| `--reports` | report definitions JSON — copy `report-pin.example.json`. Each report names its template `sql` and the `objects` it reads. Optional: without it, only objects are pinned. |
| `--pins` | the pin file (default `pins.json` beside the definitions) |
| `--normalize` | `raw` \| `text` \| `ast` (default `text`) |
| `--dialect` | sqlglot read dialect for `--normalize ast` (default `databricks`) |

Pair `--sql-dir` with `Investigation Tools/evidence-fetchers/fetch_object_ddl.js` or
`Lineage/catalog-harvest/harvest_*_catalog.py` to get the deployed DDL in the first place.

### Normalization modes

Choosing this well is the whole difference between a useful check and an ignored one.

| Mode | A reformat is drift? | Needs | Use when |
|---|---|---|---|
| `raw` | yes — exact bytes | — | the file itself is the artefact of record |
| `text` | no — comments stripped, whitespace collapsed, trailing `;` dropped | — | **default**; a changed literal, column or join is drift, a tidy-up is not |
| `ast` | no — sqlglot canonical form | sqlglot, parseable SQL | aliases and layout churn constantly and you only care what the parser sees |

Comment stripping in `text` mode respects string literals, so `'--'` inside a value is not mistaken
for a comment.

## Output

`pins.json` holds every object (`sha256`, source file, `pinned_at`) and every report
(`sql_sha256`, `objects_sha256`, `certified_sha256`, `certified_at`, `certified_by`, `status`).
`objects_sha256` is one hash over the sorted `id:hash` lines of the objects a report reads, so a
change in any one of them moves it.

`verify` prints one line per object and report and exits 1 if anything differs:

```
CHANGED    object  c.s.v_order  ba4c6d84b2e4 -> 16ccf86e4fe7
CHANGED    report  RPT-001  an object it reads changed
LOST CERTIFIED  RPT-001  certified 2026-12-15T20:58:52Z by analyst; re-test and re-certify
```

Exit codes: 0 clean, 1 drift found, 2 bad input.

## Notes

- A report that reads an object missing from `--sql-dir` is reported as `missing_objects` and
  **cannot be certified** — a pin over a partial set would certify less than it appears to.
- `pin` never grants certification. It carries forward one that still holds, and drops one that does
  not (recording `decertified_at`).
- Commit `pins.json`. The point of a pin is that it is older than the thing it is checking.
- Comment stripping comes from the `sql-text` lib (`depends_on`), found by name through `_kitpath.py`. That file is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`): it is the registry bootstrap, so it cannot be loaded by name itself.
