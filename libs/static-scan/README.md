# static-scan

Rules over source text: Python syntax trees, shell command text and SQL. Package `static_scan`; depends on `ground-rules`, found by name. A lib never prints or exits: bad input raises an `InputError` (an unparseable source is its subclass `Unparseable`), and a requirement that failed raises an `Unsatisfied` subclass. Text that cannot be read is a finding, and scanning nothing is never clean.

| Submodule | What it does |
|---|---|
| `experiment_quarantine` | `check(files, quarantined=)` finds every import of a quarantined dotted module, or of anything under it, with path and line; `assert_isolated` raises `Breached`. `imports_of(files)` lists top-level names. |
| `oracle_independence` | `faults(source, allowed_top_level=)` lists every route by which an answer key could reach what it judges: imports outside the allowlist, relative imports, code loaders, `exec`/`eval`, `sys.path`/`modules` by any door, and process spawns. |
| `monolith_pin` | `pin(source)` digests each top-level definition and the module-level statements from a normalised syntax tree; `diff` and `assert_unchanged` compare two pins. |
| `unfalsifiable_test` | `audit(files, assertion_names=)` finds test bodies with no assertion, a swallowed exception, or a discarded comparison; `assert_falsifiable` raises `Unfalsifiable`. |
| `effect_adjudication` | `adjudicate(command, effects, inspectors=, modes=)` returns `(allow\|ask\|deny, reason)` for a shell command by the effect the executables it names produce. |
| `gate_command` | `check_commands(entries)` lints the strings that register a gate; `check_registration_tree(root)` walks the JSON registration files under a root and returns a `Report`; `assert_live` raises `GateMayNotRun`. |

## Verdicts

- `experiment_quarantine.Report.verdict`, `unfalsifiable_test.Report.verdict` and `gate_command.Report.verdict`: a finding is FAIL, a file that did not parse or read is UNREADABLE, and nothing scanned (no files, no tests, no commands) is INCONCLUSIVE. FAIL outranks UNREADABLE.
- `oracle_independence` and `monolith_pin` map their finding kinds in `VERDICT_OF`: every kind is FAIL. They raise `EmptyInput` for an empty source or two empty pins, so neither reports clean over nothing.
- `effect_adjudication` is a decision: only `allow` is permissive, and an empty command or an empty `effects` is `EmptyInput`.

## Defects fixed in the move

- b1 D15: `effect_adjudication` skipped a whole segment when its first word was an inspector, so `cat x & drop.py` and `echo $(drop.py)` were allowed. The text is now cut at `;`, `&&`, `||`, `|`, a newline and a lone `&` outside quotes, and the body of `$( )`, backticks, `<( )` and `>( )` is adjudicated as a command of its own, to a depth of 16. An inspector head is skipped only when its segment has no substitution. Text that does not scan is denied.
- b1 D20: `experiment_quarantine` reduced every quarantined name to its top-level package. It now compares the full dotted name: `pkg.experiments` and what lies under it breach, `pkg.experiments_v2` and `pkg` do not, and `from pkg import experiments` is `pkg.experiments`. A relative import is not placed.
- b1 D25: `gate_command.check_registration_tree` skipped a file it could not read or parse. A file, a directory or a dangling link it could not read is an `unreadable-file` finding, a file that is not JSON a `malformed-file` finding. `harvest_commands` raises `Malformed` rather than return no commands. Labels are relative to the root.
- b2 D12: `monolith_pin` digested `ast.dump`, which changes when an interpreter adds a field. The digest is over `FIELDS`, an explicit allowlist per node type, with empty fields dropped, and the pin records its normaliser. A definition made twice is kept as `name#2`; tuple targets and augmented assignments are module keys. The digests are committed as goldens and agree on Python 3.9 and 3.14.
- b2 D14: `oracle_independence` saw only the literal `sys.path`. It follows `sys` through an alias and an assignment, and `from sys import path`, and it flags `subprocess`, `ctypes` and the `os` spawn functions whether or not the allowlist names them.
- b3 16: `unfalsifiable_test` did not know `assertIsInstance`, `assertRegex`, the ordering and sequence forms, or pytest's `raises`, and it skipped a file with a syntax error. All are assertions now, `async with` is read, and a file that does not parse is an `unparseable` finding.

## Not covered

- Before Python 3.10 `stdlib_names()` uses a frozen list written out from 3.14.
- `experiment_quarantine` does not follow a dynamic import or place a relative one.
- A `command`, `cmd`, `run`, `script` or `exec` value that is not a string (a list, say) makes its file `malformed-file`.
- `oracle_independence` follows `sys` and `os` through aliases, but `getattr(os, ...)` is not tracked as a value the way `sys` is.
- `monolith_pin`'s module-level digest does not record where a definition sits among the statements.
- `merge_lint` is no longer here: it became two Databricks rules in sql-lint (folds Task 31), `missing-by-source-arm` and `overwrite-without-column-list`, plus `merge-authority-without-by-source` for a comment that claims authority. b2 D11 (comments and strings each hid inside the other) is fixed there, because the sql-lint tokenizer reads them in one pass.
