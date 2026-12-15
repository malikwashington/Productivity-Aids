---
name: test-writer
description: Write tests for existing code using Malik's pattern library as the reference for what goes wrong. Use when asked to write, add or strengthen tests for a file, folder or change; to pin a bug that was just fixed; or to turn a code review's findings into tests. It reads the library without changing it, writes tests in the target repo, proves each one fails on the bad version, and sends new failure modes to the librarian.
---

# test-writer

Write tests that would have caught real defects. The pattern library at `~/Documents/Projects/pattern library/` records failure modes as anti-patterns, with where each was seen and what counters it. It records designs that hold up as patterns. This skill turns the entries that apply to some code into tests. The helpers are in `devtools/` of Productivity-Aids:

- `library_checklist.py` picks the entries
- `run_tests.py` runs the suite
- `check_map.py` checks a test map
- `testkit.py` and `fixtures.py` help write the tests

Below, `$PA` stands for the Productivity-Aids checkout, by default `~/Documents/Productivity-Aids`.

## Rules

- **The library is read-only.** Never edit anything under `pattern library/`. Additions go through the librarian (the `pattern` skill), step 7.
- **A test must fail on the bad version.** Every test you add must be shown to fail against the code without the fix, or against a deliberately broken copy. A test that passes on both versions pins nothing. If it is meant to pin current behaviour, call it a deliberate pin in the map.
- **Assert exact results.** Assert the exact output, error type and message, and exit code. Never "contains" or "is truthy", and never a status-only check where the body matters. For deep values, use `testkit.assert_matches`.
- **No network, real credentials or live services.** Use fakes, stubs and small fixtures (`fixtures.subset_sqlite`, recorded responses). A test that would need a real service goes in the missing-tests register instead.
- **Leave the repository as you found it, apart from the test files.**
  - Don't change the code under test to make a test pass. A failing test that shows a real bug is a finding: report it, and fix it only if asked.
  - Follow the target repo's test layout, runner and naming. Don't bring in a framework it doesn't use.
- **No git writes unless asked.**

## Steps

### 1. Scope

Name the files or folder under test and the language. Read the code, its README and any existing tests first. Note what each public function promises, and how it can fail: bad input, missing file, permission denied, timeout, partial result.

### 2. Get the checklist

```bash
python3 $PA/devtools/library_checklist.py <files or folder> [--root <repo root>] [--top 25]
```

It returns two tiers:

- **Cited for these files:** entries that name the target files. Each one is a defect or design someone already found in this code. Write a regression test for every one that still applies. If it was fixed, the test pins the fix. If it is still present, the test fails and you report it.
- **Shares words with these files:** leads ranked by shared rare words. Read each entry the list gives a path for. Keep it only if the failure mode can actually happen in this code, and drop it otherwise. Expect to keep a third or fewer.

Also read `languages/<language>/anti-patterns.md` in the library for the target language: it is a short checklist of that language's own traps.

### 3. Turn entries into tests

For each kept entry, write the smallest input that shows the failure, then assert the counter's behaviour:

| Entry says | Test shape |
|---|---|
| Two outcomes collapse into one (not-found vs error, empty vs failed, truncated vs complete) | One test per outcome. Each produces that outcome alone and asserts that it is reported distinctly, with the exact value or exit code. |
| A check passes when its input is missing or unreadable (fail-open) | Feed a missing, empty or corrupt input. Assert that the code refuses it, not that it passes. |
| A denylist or regex guard | Feed the bypass the entry names, plus one variant of it, such as different case, an escape, or no space after a quote. Assert that each is refused. Also assert that a harmless near-miss is allowed, so the guard isn't over-broad. |
| Silent truncation, or a cap | An input one past the limit. Assert that the result says it was cut, and how much is missing. |
| Duplicated rules that can drift | A test that runs both copies on the same inputs and asserts they agree. |
| Counts or summaries derived from records | Build records with a known count. Assert that the summary equals the derived count, never a typed-in number. |
| A boundary between producer and consumer | The front, back and seam triple from `templates/seam-tests.md`. |
| A pattern (a design that holds up) | Assert its property directly. For example: a limit+1 read reports "more than N", an atomic write leaves no partial file, an idempotent apply run twice creates nothing new. |

Name each test after the behaviour, for example `test_access_error_is_not_reported_as_not_found`. Give it a one-line docstring or comment that cites the entry id, so the link survives: `# library: not-found-and-error-share-one-return`.

### 4. Prove each test fails without the fix

- **The fix is a commit or uncommitted change:** export the old code with `git archive <old-commit> <folder> | tar -x -C <scratch dir>`. Run the new tests there and confirm they fail.
- **The code is already correct:** make a scratch copy and break it the way the entry describes, for example return `None` for both outcomes, or drop the escape. Confirm the test fails, then delete the copy.

Record the result for each test: fails without the fix, or a deliberate pin with the reason. Never break the real working tree to do this.

### 5. Run the suite

```bash
python3 $PA/devtools/run_tests.py <tests dir> --fail-on-resource-warning
```

This is for unittest suites. It fails a run that loaded no tests. Otherwise use the repo's own runner, such as `npm test`, `node --test`, `cargo test` or `go test ./...`. The whole suite must pass, apart from new tests that expose real bugs. List those separately.

### 6. Write the map

If the repo keeps test maps, or more than a handful of tests were added, write one from `templates/test-map.md`:

- requirement column: the behaviour plus the library id
- tests column: `file::Class::method`

Then check it:

```bash
python3 $PA/devtools/check_map.py <map.md> --root <repo root>
```

If there is behaviour you could not test (it needs a live service, or the code is not reachable), add it to the repo's missing-tests register (`templates/missing-tests.md`). Don't drop it.

### 7. Feed the library

A real failure mode with no entry is new knowledge. Typical sources are a bug your test exposed, or a checklist lead that turned out to be a new variant. Start the librarian through the `pattern` skill with an `add` request. Give it:

- the failure in two or three sentences
- the file and symbol where you saw it
- the test that now pins it

For an existing entry, ask the librarian to add this code to its `seen_in`. Never write to the library yourself.

## Reply

End with:

- **tests added:** file::test, the library id it pins, and whether it fails without the fix (yes, or pin with the reason)
- **real bugs exposed:** the failing test, what it shows, and the file and line
- **entries considered and dropped:** id and a one-line reason
- **suite result:** the command and pass/fail/skip counts
- **sent to the librarian:** ids created or merged, or "nothing"
- **not tested:** the missing-tests entries written
