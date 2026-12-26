# data-classes

The client policy: which classes of data a client has, the decision behind each, and one rule per destination (`dev_copy`, `release`, `message`, `llm`). Package `data_classes`; depends on `column-actions`, found by name.

| Name | What it does |
|---|---|
| `policy.parse_policy(doc)`, `policy.load_policy(path)` | Validate and return a `Policy(version, sha256, classes)`. Anything unusable raises `PolicyError` (exit 2 at a CLI). |
| `policy.rules_for(policy, class_names, destination)` | `{class: rule-or-None}` for `column_actions.resolve.resolve`. A destination with no rule is `None`, which resolve counts as `drop` and reports as a gap. An unknown class or destination raises, never left out, because `resolve({})` keeps the column. |

`sha256` is over the canonical JSON of the whole file (sorted keys, no spaces, UTF-8), so key order does not change it and any rule change does. `data-classes.example.json` is a template with placeholder decisions.

Copied files:

- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds `column-actions` by name.
- `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap for the tests.
