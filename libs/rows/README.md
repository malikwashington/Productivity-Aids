# rows

Row identity, keys, fingerprints, batches and units for data movement. Package `rows`; depends on `ground-rules`, found by name. A lib never prints or exits: bad input raises an `InputError`, and a requirement that failed raises an `Unsatisfied`.

| Submodule | What it does |
|---|---|
| `rowset_fingerprint` | `fingerprint(rows, metric=, width=, places=)` buckets rows by a prefix of their own digest, so a mismatch narrows to a few buckets; `differing_buckets(left, right)` lists them. `row_digest`, `normalise` and `fixed` are the text rule below. |
| `key_fitness` | `check(rows, key_columns=, declared_by=)` finds duplicate, null and missing key parts on the input of a write; `Report.verdict` is FAIL on any defect, INCONCLUSIVE on no rows, PASS otherwise. `assert_fit` raises `Unsatisfied`. |
| `batch_envelope` | `pack` bounds each message by a row count and by its measured serialized size; `row_id(batch_id, identity)` derives a row's id from its identity; `unpack` restores the rows. |
| `keyed_random` | `stream_for(seed, key=, purpose=)` gives each entity its own stream, so adding an entity reshuffles nothing. `ALGORITHM` is `sha256-parts-mt19937`; `provenance(seed)` records it. |
| `quantity` | `Quantity(value, unit)`: a frozen dataclass. Arithmetic and comparison refuse a different unit; `.to(unit, table)` refuses a pair the table does not declare. |

## The row text rule (for the SQL mirror)

`row_digest` hashes one text per row. recon's SQL must build the same text, character for character. The rule, in order:

1. A value that is `None` or `""` renders as `~`. Nothing else is the sentinel.
2. Any other value becomes text: a bool is `true` or `false`, the rest go through `str` (numbers should go through `fixed(value, places)` first).
3. In that text, each `\` becomes `\\` (backslash first, so nothing is escaped twice).
4. Then each `~` becomes `\~`.
5. Then each `|` becomes `\|`.
6. Join the fields with `|` and take the MD5, lower-case hex, of the UTF-8 bytes.

Steps 1 to 5 are `normalise`. The literal value `~` renders as `\~` and the sentinel is never escaped (Ruling R66). In SQL: `REPLACE(REPLACE(REPLACE(v, '\', '\\'), '~', '\~'), '|', '\|')` inside `COALESCE(NULLIF(v, ''), '~')`.

The text carries no types, so these fold by design: `None` and `""`, `1` and `"1"`, `True` and `"true"` each hash alike. `fixed(None, n)` is `""`, so a NULL numeric column hashes as NULL. Escaping is done by `normalise` (not `escape_join`, which cannot escape the tilde); a mirror applies it per field.

### Optional: keep NULL distinct from the empty string

The fold in rule 1 is the default and the contract (Ruling R71). A reconciliation that has to catch a loader turning NULL into `""`, or the reverse, can opt out of it with the keyword-only `null_distinct_from_empty=True`, accepted by `normalise`, `fixed`, `row_digest` and `fingerprint`. Both sides must use the same setting. Only rule 1 changes:

1'. `None` renders as `~`; `""` renders as the empty string.

An empty field then joins as nothing between two separators (`["a", "", "c"]` is `a||c`, `["a", None, "c"]` is `a|~|c`), and the digests differ. The rendering is still injective: a real `~` is `\~`, so only a NULL is a bare `~`. Still folded in this mode: `1` and `"1"`, `True` and `"true"`. `fixed(None, n, null_distinct_from_empty=True)` is `None` rather than `""`, so a NULL numeric column stays NULL. The lib trims nothing; a whitespace-only string is its own value (recon's strings are trimmed in SQL before the rule applies, so there `"  "` becomes `""`, not NULL). In SQL the mode is `COALESCE(v, '~')` instead of `COALESCE(NULLIF(v, ''), '~')`; an engine where `''` is NULL (Oracle) cannot mirror it.

Pinned by literal goldens in `tests/test_rowset_fingerprint.py` (`test_row_digest_goldens` and `test_normalise_goldens`), which include values with `~`, `\`, `|`, an empty string and `None`.

```
["a", "b"]       joined  a|b          md5  d0726241020676b14aa6298ce6a18b21
[None] or [""]   joined  ~            md5  4c761f170e016836ff84498202b99827
["~"]            joined  \~           md5  4346c02e1163028122177b9e2e632a19
["a|b", "c"]     joined  a\|b|c       md5  2f4cdcb48b071961205bf7924603ac7d
```

## Behaviour changes from the flat modules

- **Hashes change.** `row_digest` now escapes `~`, `\` and `|` in values, so every fingerprint of a row containing one of them differs from before, and so does every bucket summary (the metric sum is rendered at `places` decimals). Recon's SQL must change with it.
- `fingerprint` totals the metric as exact decimals rendered at `places` (default 6); `Bucket.metric_sum` and `Fingerprint.metric_sum` are `Decimal`. A NaN, an infinity, a bool or text in the metric column raises (`NonFinite` or `InputError`) naming the row; before, a NaN poisoned the sum.
- `fixed` raises on NaN, infinity and a bool, and renders a negative zero as `0.00`.
- `differing_buckets` raises `EmptyInput` when both fingerprints are of no rows: an empty list would read as "they match".
- `row_id` returns `sha256:<hex>` over the length-prefixed parts; before, it joined with `\x1f` and a collision was possible. `Batch.bytes` is still the real serialized size. `pack` now measures each row once instead of re-serializing the growing batch.
- `stream_for` seeds from the length-prefixed `(seed, key, purpose)`; every stream changes, and `ALGORITHM` changed with it. The key, seed and purpose must be `str`: before, a number drew the stream of its text. `shuffled([])` and `choice` on nothing raise `EmptyInput`.
- `Quantity` is no longer a tuple: it does not unpack and is never equal to one. `==`, `<`, `<=`, `>` and `>=` across units, or against a non-`Quantity`, raise `IncompatibleUnits`. `IncompatibleUnits` and `NoConversion` are `InputError`s (before, `TypeError` and `KeyError`).
- `key_fitness.check` on no rows is INCONCLUSIVE (before, "trivially fit"); `assert_fit` raises `Unsatisfied`, not `ValueError`. Key parts are compared by their encoded form, so `1`, `True`, `1.0` and `"1"` are four keys, and a part that is not hashable no longer crashes the check.
- `TooLargeAlone` is an `InputError`.

Copied files:

- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds `ground-rules` by name.
- `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap for the tests.
