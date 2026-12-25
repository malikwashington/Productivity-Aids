# Golden Run

Snapshot (golden-file) tests for any command-line tool, plus a drift check for helper files that are
copied between modules.

**Technology:** Python 3.9+ (standard library only)

## Why

Answers *"does this CLI still produce exactly what we signed off?"*. Most internal tools are scripts.
Nobody writes unit tests for them, but everybody notices when their output changes. A golden test is the
cheapest regression net there is. Run the command, keep the output, and fail when it changes. Two
things usually kill golden tests, and this runner deals with both:

1. **Volatile output.** Timestamps, absolute paths, UUIDs and hashes change on every run. Configured
   normalizers mask them (`<TS>`, `<CWD>`, `<ROOT>`, `<TMP>`, `<HOME>`, `<UUID>`, `<HEX>`) before
   comparing, so a test only fails on a real change.
2. **Updating the snapshots is painful.** `--bless` accepts the current output in one command. The
   golden files are plain text, so the change shows up in code review as a normal diff.

The `drift` subcommand answers a related question: *"are the copies of this shared helper still
identical?"*. Every module in this toolkit stands alone, so small helpers such as a JUnit writer or an
HMAC tokenizer are copied into each module rather than imported. A copy that is edited in one place
will fork without anyone noticing. `drift` hashes each named group of copies, ignoring line-ending
differences, and fails when one of them differs.

## Usage

```bash
# list cases
python golden_run.py list --config golden.json

# first run: create the golden copies (review them, then commit golden/)
python golden_run.py run --config golden.json --bless

# in CI: exit 1 and print a unified diff on any change
python golden_run.py run --config golden.json --junit reports/golden.xml

# only some cases
python golden_run.py run --config golden.json --filter greet

# copied helpers: preview drift, then repair from the canonical copy
python golden_run.py drift --config golden.json
python golden_run.py drift --config golden.json --group junit-writer --apply
```

### Inputs

Copy `golden-run.example.json` to `golden.json`. All paths in it are relative to the config's folder.

| Case key | Meaning |
|---|---|
| `name` | unique, `[A-Za-z0-9._-]+`; also the folder name under `golden/` |
| `cmd` | argv list. No shell is involved. `{python}` is replaced with this interpreter and `{root}` with the config folder. `argv[0]` is resolved on `PATH`, so `npm` and `dotnet` work on Windows. |
| `cwd` | working directory (default `.`) |
| `env` / `env_clear` | env overlay (a `null` value removes the variable). `env_clear: true` starts from a minimal env (PATH, SYSTEMROOT, TEMP...) |
| `stdin` | text fed to stdin (default: empty) |
| `expect_exit` | required exit code (default `0`; `null` = don't care) |
| `compare` | any of `stdout`, `stderr`, `exit_code` (default `["stdout"]`) |
| `files` | files the command writes, relative to `cwd`. They are deleted before the run so that a stale copy cannot pass |
| `timeout` | seconds (default 60) |
| `normalize` | per-case override of the top-level `normalize` block |

| `normalize` key | Default | Masks |
|---|---|---|
| `timestamps` | on | ISO dates and datetimes, `HH:MM:SS`, durations such as `1.2s` / `40ms` |
| `paths` | on | the case cwd, config root, temp dir, and home dir, with separators turned into `/` |
| `uuids` | on | RFC 4122-shaped ids |
| `hex` / `hex_min_len` | on / 12 | lowercase hex runs that contain at least one letter, so long numbers are left alone |
| `replace` | `[]` | your own `[regex, replacement]` pairs, applied last |

`drift.groups[]`: `{name, files: [...], canonical, function}`. The canonical copy defaults to the first file. A path is relative to the config folder, or `<module>:<relative file>`, where the module is found through `registry.json`. With `function` set, only the source text of that top-level function is compared; `--apply` cannot repair it, so reconcile it by hand.

## Output

```
PASS     greet-default
FAIL     greet-env-stdin  (stdout differs)
--- golden/greet-env-stdin/stdout
+++ actual/greet-env-stdin/stdout
@@ -1,4 +1,4 @@
-hi, tester
+hey, tester
golden-run: 2/3 ok
```

`golden/<case>/stdout.txt`, `stderr.txt`, `exit_code.txt` and `files/<path>` are written by `--bless`.
`--junit` writes one `testcase` per case, and the diff goes in the failure body.

`drift` prints `OK` or `DRIFT` for each group. A drifted copy is listed with its hash and the first 40
diff lines. `--apply` copies the canonical file over the drifted copies.

Exit codes: 0 all pass / blessed / no drift, 1 mismatch or drift, 2 bad config.

## Notes

- Golden files are always compared with LF line endings, so the same snapshot passes on Windows and
  Linux runners.
- `--bless` still reports `FAIL` when the exit code is not `expect_exit`. Blessing accepts new
  output. It does not accept a wrong exit code.
- If a value is volatile and none of the built-in normalizers cover it (build numbers, ports), add a
  `replace` rule. Don't turn a normalizer off for the whole suite.
- `drift` is preview-only by default. Fix drift by deciding which copy is right, making it the
  canonical, and then running `--apply`.
