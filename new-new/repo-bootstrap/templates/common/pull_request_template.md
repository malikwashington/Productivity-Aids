## What and why

<one paragraph: what changes, and the problem it solves>

## Change type

- [ ] Feature
- [ ] Fix
- [ ] Refactor / tech debt (no behaviour change)
- [ ] Config / infrastructure
- [ ] Docs only

## Risk

- [ ] Low: isolated, covered by tests, trivially revertible
- [ ] Medium: shared code path, a migration, or a config change
- [ ] High: data, auth, money, or anything that cannot be rolled back cleanly

What could go wrong, and how would we notice?

## Test evidence

<commands run and their results, a link to the CI run, screenshots for UI changes>

- [ ] Unit / integration tests added or updated
- [ ] `ci.py --event pull_request` passes locally

## Rollback plan

<exact steps to undo: revert commit, flag off, previous artifact version, data restore>

## Verification

<!-- The commands you ran and what they printed, with the tests passed out of the total
     (for example: 292 of 292 passed; or 290 of 292, with the two failures named and why
     they are expected). Say what was not verified and why. -->

## Review record

<!-- Who or what reviewed this (a person, a review tool, a second model), what they found,
     what was fixed, and any findings left open. -->

## Checklist

- [ ] No secrets, credentials, or real data in the diff
- [ ] Docs / CHANGELOG updated
- [ ] A reviewer from CODEOWNERS is requested
