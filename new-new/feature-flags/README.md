# Feature Flags

Local JSON feature flags with per-env overrides, a stable percentage rollout, and allow/deny lists. Includes a CI lint that fails on stale, ownerless, undefined or unused flags.

**Technology:** Python 3.9+ (stdlib only); Node 18+ for `js/flags.js` (built-in `crypto` only)

## Why

Answers *"is this feature on for this subject, in this environment, and why?"* without depending on
a flag service. In a locked-down environment you often cannot get a SaaS flag vendor approved, and
"deploy dark, release later" is still the fastest way to ship safely. A flag file in the repo is
reviewed, versioned and diffable like any other change.

Flags also rot. Each forgotten flag is a branch that nobody tests. `flags_lint.py` makes the rot a
build failure: every flag needs an owner and an expiry, has to stay in date, and must be both
defined and referenced.

## Usage

```bash
# evaluate one decision (exit 0 = on, 1 = off)
python flags.py eval --flags flags.json --env prod --flag new-checkout --subject user-42
python flags.py eval --flags flags.json --env prod --flag new-checkout --subject user-42 --json

# what is defined, as resolved for an env
python flags.py list --flags flags.json --env prod

# which bucket a subject falls in (0..9999)
python flags.py bucket --flag new-checkout --subject user-42

# CI: exit 1 on expired / no owner / no expiry / undefined / unreferenced
python flags_lint.py --flags flags.json --src ./src --src ./web
python flags_lint.py --flags flags.json --src ./src --pattern "feature:(?P<name>[a-z0-9-]+)" --ext .tpl

# the same evaluator in Node
node js/flags.js eval --flags flags.json --env prod --flag new-checkout --subject user-42
```

Library use:

```python
from flags import Flags
ff = Flags.load("flags.json", env="prod")       # bad file raises FlagConfigError at load time
if ff.enabled("new-checkout", subject=user_id):
    ...
```

```js
const { Flags } = require('./flags.js');
const ff = Flags.load('flags.json', 'prod');
if (ff.enabled('new-checkout', userId)) { ... }
```

### Inputs

`flags.json` (copy `feature-flags.example.json`):

| Field | Meaning |
|---|---|
| `owner` | team or role that removes the flag. Required by the lint. |
| `expires` | `YYYY-MM-DD`. The lint fails after this date. |
| `default` | value when no rule matches (default `false`) |
| `enabled` | `false` is a kill switch: always off, ahead of every other rule |
| `rollout_percent` | 0..100, up to two decimals (12.5 is buckets 0..1249) |
| `allowlist` / `denylist` | subject ids that are forced on or off |
| `env.<env>` | overrides for `default`, `enabled`, `rollout_percent`, `allowlist` and `denylist` only |
| `description`, `created`, `ticket` | documentation only |

`flags_lint.py` flags:

| Flag | Meaning |
|---|---|
| `--src` | folder or file to scan for references. Repeatable. |
| `--ext` | extensions to scan (default: common source types) |
| `--pattern` | reference regex. Group `name` or group 1 is the flag name. |
| `--exclude` | regex on the posix path of files to skip |
| `--today` | pins the date so CI and tests are deterministic |
| `--warn-days` | an `expiring` warning fires within this many days (default 14) |
| `--no-require-expiry` | stop treating a missing `expires` as a finding |
| `--strict` | warnings also exit 1 |

## Output

Evaluation order, where the first match wins:

1. undefined flag gives **off** (`undefined`). It fails closed and never raises at runtime.
2. `enabled: false` gives **off** (`killed`).
3. denylist gives **off**.
4. allowlist gives **on**.
5. `rollout_percent` with a subject: `bucket < percent*100` gives **on** (`rollout`). Otherwise the result is `default` (`rollout-miss`).
6. Anything else gives `default`.

```
bucket = int(sha256("<flag>:<subject>").hexdigest()[:8], 16) % 10000
```

The flag name is part of the hash, so the 10% of users in one rollout are not the same 10% in
every rollout. Raising the percentage only ever adds subjects. Python and JS give identical buckets
and decisions, and the tests verify this with 300+ subjects across every env.

Lint output:

```
expired       old-banner      expired 2026-01-01 (358d ago); remove flag and dead branch
no-owner      orphan          set owner to a team or role
unreferenced  orphan          defined but never referenced in scanned code
undefined     new-chekout     referenced at src/ui.js:3; evaluates off
warn:expiring soon            expires 2027-01-05 (in 11d)
```

Exit codes: `flags.py eval` exits 0 when the flag is on, 1 when off, 2 on bad config. `flags_lint.py` exits 0 when clean, 1 on findings, 2 on bad input.

## Notes

- Tests: `python -m unittest discover -s tests` (20 tests). This includes Python/Node parity, which is skipped if `node` is not on PATH. `node js/flags.test.js` runs the Node tests on their own.
- Subject ids are hashed, not stored. Do not use an email as the subject when an opaque id exists. A flag decision is not an access control, so never gate data access on a flag.
- Reference scanning is a regex, not a parser. A flag name built at runtime (`flag(prefix + "x")`) cannot be seen, so the lint reports it as `unreferenced`. Keep flag names literal.
- `js/flags.js` needs Node's `crypto` module. For browsers, evaluate on the server and send the decisions down, which also keeps the allowlist out of the client.
- Changing the bucket rule reshuffles every rollout. Change it in both `flags.py` and `js/flags.js`, or in neither.
- **Lifecycle rules.** `flags_lint.py` judges owner, expiry, overdue, expiring and undefined flags through `temporary_lifecycle` in `temporaries` (found by name through `_kitpath`, loaded on first use). The lint keeps its own lines, kinds and order, and adds `invalid` and `unreferenced` itself. A missing `temporaries` exits 2.
- An empty flags file with nothing referenced still exits 0 with the same summary line. The lib reads that as inconclusive, so the lint also prints a note on stderr.
- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds `temporaries`.
