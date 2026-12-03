# Tests still to write

Behaviour that was built without the test it needs. Each entry says what the test must pin and why, so that someone else can write it later without reconstructing the context. An entry is added in the same pull request as the untested change, and removed in the pull request that commits its test.

## Built without a test

### <Short name of the change> (<task ids>, <date>)

<One or two sentences: what was built and why it went in without a test (deadline, the fixture did not exist, the harness could not reach it).>

- <A behaviour the test must pin, stated so that it can fail: inputs, the exact expected output or refusal.>
- <Another.>
- Fixture that must fail the wrong build: <an input a plausible broken implementation would get wrong, e.g. items in an order that is neither alphabetical nor by the ranking key>.

### <Order-dependent test> (<date>)

<The symptom and the guard that was added, e.g. "passes alone, fails after test_x: a leaked connection is collected while it captures stderr; guarded with gc.collect() before the capture". A guard is a fix, not a test.>

- A run of the suite in a shuffled order, or of the known bad pairs, that passes.

## Tests written but not reviewed

- <Task id>: `<test file>`. Untested still: <what the unreviewed tests do not cover>.

## Gaps in reviewed tests

- <Task id>: <the case not pinned, e.g. upper-case input>, so <the wrong implementation it lets through>. Add it at `<file>:<line>`.

## Test hygiene

- <A leak or slow test, where it is (`file:line`), and the fix.>

## Expected failures from intended changes

<Tests that fail because a pinned value was changed on purpose. Name each as unittest reports it (`module.Class.test`), grouped by the change, with the decision still to make: revise to the new value, or delete as obsolete.>
