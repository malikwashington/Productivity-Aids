# column-actions

The bottom layer of masking: one action vocabulary, one strictness order, the keyed tokenizer, column resolution and the one redaction-manifest writer. Package `column_actions`, no dependencies, standard library only.

| Name | What it does |
|---|---|
| `actions.normalise(spec, where=)` | Turns `"hmac"` or `{"action": "mask", "keep_last": 4}` into an action dict. An unknown action or param, or a bad value, raises `ActionError` naming `where`. |
| `actions.rank`, `actions.stricter` | Position in `STRICTNESS`, strictest first: `drop > null > redact > hmac > fake > mask > preserve > date_shift > generalize > redact:detected > keep`. |
| `actions.require_supported(action, supported, tool=, where=)` | Raises when a tool cannot apply the resolved action. |
| `actions.apply(value, action, key=, label=, row=, scrub=)` | Changes one value. `""` and None come back unchanged. `drop` raises (the caller drops the column), and so does a keyed action without a key or a detector scrub without `scrub`. |
| `resolve.resolve(parents, destination=, overrides=)` | One override for the destination wins. Otherwise the strictest parent rule wins, and a parent with no rule counts as `drop` and is reported as a gap. When distinct actions share the strictest rank (for example mask `keep_last` and mask `keep_domain`), the column gets the constant `redact`, source `tie:<class>,<class>`; identical actions merge. A column with no parents is kept. |
| `resolve.explain(resolution, column=)` | One line: `salary: drop from fail_closed:financial; gaps: financial`. |
| `manifest.write_manifest(path, ...)` | Refuses an empty `outputs` list. Writes `kind: redaction-manifest` with `destination`, `policy`, `key_fingerprint`, `outputs[].sha256` and `flow`, the fields segregation-check needs before it accepts a manifest as evidence. |
| `tokenizer` | Keyed HMAC-SHA256 tokens (`token`, `preserve`, `shift_days`, `key_fingerprint`, `load_key`). |

`redact` is a constant (`text`, default `[REDACTED]`). `{"action": "redact", "scope": "detected"}` scrubs only what the caller's detectors find, so it ranks just above `keep`.

The values that come from the key (`hmac`, `preserve`, `fake`, `date_shift`) feed joins and stored tokens, so they must stay byte-identical to the old tool copies. `tests/test_tokenizer.py` and `tests/test_actions.py` pin goldens recorded from the old code.

Consumers, from folds Tasks 16 to 19: redact, mask-clone, safe-extract, sanitize, data-profile and tenant-isolation.

Copied files:

- `column_actions/tokenizer.py` is the canonical file of drift group `hmac-tokenizer`; the byte-identical copy left in `sanitize` is temporary, until it switches to this lib. The redact, mask-clone and safe-extract copies are gone (folds Tasks 16 and 17); Task 18 drops the group.
- `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`). It is the registry bootstrap that lets a lib's tests import the lib by name.
