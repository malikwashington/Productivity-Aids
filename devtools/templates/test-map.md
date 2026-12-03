# <Milestone> test map

Tests for <the spec or plan, with its path>, written before the code. Where <a later ruling> differs from <the spec>, <the ruling> governs and the tests follow it.

Each test is cited as `file::Class::method`, the file as a path from the repository root. A long path can be given a letter in the legend below and cited as `S::Class::method`. `python3 devtools/check_map.py <this file>` fails on any citation that does not resolve to a test method.

- `S` = `tests/store/test_store.py`
- `X` = `tests/seams/store_search/test_seam.py`

<N> tests: `S` <n>, `X` <n>. State when written: <e.g. the 120 existing tests pass; of these N, 3 pass (deliberate pins, listed below) and the rest fail because the code does not exist yet>.

## Requirements

| Requirement | What is asserted | Tests |
|---|---|---|
| ST1 `open_store` | Reading works; a write raises `sqlite3.OperationalError`. | `S::OpenStoreTests::test_open_store_is_read_only` |
| ST2 refusal codes | An empty allowlist is refused with exactly `empty_allowlist`; a changed page with exactly `page_changed`; no output file either way. | `S::LoadGateTests::test_empty_allowlist`<br>`S::LoadGateTests::test_page_changed_after_pinning` |
| ST3 seam | Real loader output crosses into the real search and comes back unchanged. | `X::StoreSearchCrossingTests::test_loaded_rows_are_what_search_returns` |

## Deliberate pins

<Tests that pass today on purpose, because they pin behaviour that must not change, each with one line on why.>

## Questions for the owner

1. **<Requirement>:** <the ambiguity, and what the tests assume meanwhile>.

## Not covered here

- **<Requirement>:** <why it has no test, and what would let it have one>.
