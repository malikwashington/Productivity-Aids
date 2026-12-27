# data-classes

The client policy: which classes of data a client has, the decision behind each, and one rule per destination (`dev_copy`, `release`, `message`, `llm`). Package `data_classes`; depends on `column-actions`, found by name.

| Name | What it does |
|---|---|
| `policy.parse_policy(doc)`, `policy.load_policy(path)` | Validate and return a `Policy(version, sha256, classes, unclassified)`; `unclassified` maps a destination to its rule and is empty when the file has none. Anything unusable raises `PolicyError` (exit 2 at a CLI). |
| `policy.rule_for_unclassified(policy, destination)` | The rule for a column with no class: the policy's `unclassified` entry for the destination, else `keep`. column-classify's `resolve_for` passes it to `resolve`. |
| `policy.rules_for(policy, class_names, destination)` | `{class: rule-or-None}` for `column_actions.resolve.resolve`. A destination with no rule is `None`, which resolve counts as `drop` and reports as a gap. An unknown class or destination raises, never left out, because `resolve({})` keeps the column. |

The optional top-level `unclassified` sets what happens to a column the classifier matched nothing in, per destination. Without it, or for a destination it leaves out, the column is kept (source `unclassified`), as before the field existed. Each rule is checked like a class rule; it needs no decision, since it is a default rather than a judgement about known data. A `null` rule there is refused (exit 2): leave the destination out to keep. (In a class's `rules`, `null` means no rule, the same as leaving it out, so the class is a gap for that destination.)

```json
{
  "version": "2026-12-26.1",
  "unclassified": {
    "release": "drop",
    "llm": {"action": "redact"},
    "dev_copy": "keep"
  },
  "classes": {"...": "..."}
}
```

Here an unclassified column is dropped from a release, redacted before an LLM, copied as is to dev and (no `message` entry) kept in a message. A privacy tool that cannot apply the configured action refuses with exit 2 and names it (mask-clone cannot `drop`, for example).

Any other top-level key exits 2 naming it, so a misspelt `unclassified` fails closed. A key starting with `$`, such as `$comment`, is allowed and ignored (it is still part of the hash).

`sha256` is over the canonical JSON of the whole file (sorted keys, no spaces, UTF-8), so key order does not change it and any rule change does. A policy without `unclassified` hashes exactly as it did before the field existed; adding the field changes the hash, so classes written under the old policy are refused until column-classify runs again. `data-classes.example.json` is a template with placeholder decisions.

Copied files:

- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds `column-actions` by name.
- `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap for the tests.
