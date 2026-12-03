# finkit

Helpers for client work on financial statements and SEC inline XBRL (iXBRL) filings: read a filing page's tables and tagged figures, resolve its units, decide whether a tagged figure really is the metric it claims to be, and know which S&P 500 company a question names. Standard library only (Python 3.9+). Nothing here fetches from SEC; give it the page bytes.

Copy the `finkit/` folder into a project, or put this repo on `PYTHONPATH`.

| Module | Use it for |
|---|---|
| `ixbrl.py` | `read_page(markup) -> Page`: the page as prose runs and tables (rows, cells with colspan/rowspan and grid column), and every `ix:nonFraction` figure with its value (format, `scale`, `sign`, nil), period, dimension members and whether it is visible. `canonical(page)` / `digest(form)` give one spelling and a SHA-256 for a reading, to pin an extractor against. The module docstring is the reading contract. It shares no code with any extractor, so it can check one. |
| `units.py` | `read_units(page) -> {unit_id: Unit}` from the ix:header: prefixes resolved through their xmlns scope, `divide` units (USD per share), an id declared twice with different measures flagged `conflict`. `Unit.is_usd()` is exactly iso4217:USD. |
| `metrics.json`, `metrics.py` | 18 curated metric definitions (revenue, operating income, net income, cash, capex, D&A, EBITDA, margins, free cash flow, ...): ranked candidate tags, rule `first` or `largest`, `positive`, `annual_only`, label accept/reject regexes, required statements, D&A parts, calculated metrics with a pre-tax fallback for EBITDA. `load()` validates: no tag in two metrics, every calculated input a tagged metric, every regex compiles. `pick(facts, definition, check_label)` applies a rule to plain fact dicts; `refusal` / `strongest_refusal` give the cause (conflict > wrong sign > wrong unit); `restatements(picks)` lists later filings that report a different value for a period. |
| `labels.py` | `check(definition, page, ordinals)`: does the printed row label (or, for "Total", the section or column heading above it) mean the metric, and is the table one of the metric's statements. `statements_of(page, block)` classifies a table as income / balance sheet / cash flow from the us-gaap tags it holds and its caption. `places`, `normalise`, `is_generic`, `passes` are the pieces. Input is a `Page` from `ixbrl`, or anything with the same attributes (see the module docstring). |
| `companies.json`, `companies.py` | 500 S&P 500 companies as an `llmkit.entities` table: `llmkit.entities.load("finkit/companies.json")` reads it as is. `id` is the primary ticker, `group` the GICS sector, nicknames ("bofa") in the table-level `aliases`; CIK, tickers, sub-industry and SIC are kept as extra fields. `table_data(group="sub_industry")` regroups by sub-industry with the curated phrases ("big pharma", "chipmakers") as groups. |

## Tests

```bash
python3 -m unittest discover -s finkit/tests -t .
```

Run from the repo root. 132 tests, all offline; all pass on Python 3.14.8 and 3.9.6. The fixture `tests/fixtures/dis-20251227.htm.gz` (103 KB) is Disney's 10-Q for the quarter ended 2025-12-27; its reading is pinned by digest, and the label checks run against its real statements. Two tests load `companies.json` through `llmkit.entities` and are skipped if llmkit is not beside finkit.

## Where it came from

Ported from a filing question-answering project (filingqa: `units.py`, `meaning.py`, `facts.py`, resources; `scripts/page_truth.py`), as of its dev branch on 2026-12-02. The metric definitions are unchanged from there; they were field-tested on S&P 500 10-K and 10-Q filings filed from 2022 to early 2026, and the tag and label lists reflect what those filers actually did. A new client's filers may tag differently: run `labels.check` over their filings and read the refusals before trusting a metric.

`companies.json` was captured on 2026-12-01 from Wikipedia's "List of S&P 500 companies" (ticker, CIK, GICS sector and sub-industry) and SEC's submissions API (registrant name, former names, SIC). The index changes every quarter. **GICS assignments are MSCI/S&P property; this copy is unlicensed and for illustration only.** Use a licensed source in a client deliverable.

Fixed in the port, each with a regression test: a colspan or rowspan written in non-ASCII digits ("²") crashed `read_page`; a figure with more than 28 significant digits was rounded when scaled; "1e5" and "1_000" were read as numbers; `xsi:nil="1"` was read as an unparsable number instead of nil. None of them changes the Disney reading, but `READER_VERSION` is "2" because readings of such pages changed. BlackRock and ExxonMobil re-registered under new CIKs and had two records each with the same ticker; they are merged into one record per company, with `predecessor_ciks`.

## What is not obvious

- A figure's tag is not enough. Filers put `OperatingIncomeLoss` on segment totals and `Revenues` on reconciliations, so `labels.check` refuses on the printed label and the statement, and a refusal names the label it saw.
- Under rule `largest` only the largest value's label is checked; if it fails, the period has no value rather than falling back to a smaller one, which would be a part, not the total.
- Statement classification by tags looks for the literal prefix `us-gaap:`; a filing that binds the namespace to another prefix is classified by caption only.
- `html.parser` reads some malformed markup differently on 3.9 and 3.14 (an unclosed tag or comment at end of input, a comment closed with `--!>`, `</ p>`). 3.14 reads it as a browser does; 3.9 shows it as words. `ParserVersionDifferences` in `tests/test_ixbrl.py` pins both. A digest taken on one version of such a page will differ on the other.

## Limits

- Only `ix:nonFraction` numbers are read: no text blocks (`ix:nonNumeric`), no `ix:continuation`, no footnotes, and formats other than dot/comma decimal and zero (numbers written as words, dates) are reported as `format_unsupported`.
- No fetching, no XBRL taxonomy, no calculation linkbase. Calculated metrics are defined here but computed by the caller.
