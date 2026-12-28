# outbound-privacy

The privacy decision for text that leaves for a model: a redaction policy for destination `llm`, or an approved opt-out. One file, `outbound_privacy.py`; depends on `redact`, found by name and only once a policy is set.

A config's `"privacy"` value is `{"policy": "<client policy file>", "approval_ref": "<decision id>"}`, or `{"policy": null, "approval_ref": "<decision id>"}` to opt out. The `approval_ref` names who decided, and callers record it on every audit event.

| Name | What it does |
|---|---|
| `load(spec, *, sends, base_dir, who, resolver=None)` | Returns a `Gate`, or None when `spec` is None and `sends` is false. A sending caller with no spec is refused, naming `who` (for example `"mode live"`). A relative policy path is read from `base_dir`. `resolver(name, export)` returns a module export's path from the caller's registry (LookupError when it has none), so the caller's registry decides where redact comes from; None means this lib's `_kitpath.resolve` starting from this lib's folder (not `base_dir`). |
| `Gate.redact_counts(text)` | The text rewritten with the policy's rule for `llm` (unchanged under the opt-out), and the count of replaced spans per label, for audit metadata. The one redaction path. |
| `Gate.redact_text(text)` | `redact_counts(text)[0]`. |
| `Gate.changes(text)` | Whether the policy would rewrite `text`. An identifier, which is sent as it is, is refused when this is true. |
| `Gate.profile()` | `"policy <version> <sha256>"`, or `"opt-out (<approval_ref>)"`. |
| `Gate.approval_ref`, `Gate.policy` | The decision id, and redact's policy object (None under the opt-out). `gate["policy"]` reads the same, as callers did when the decision was a dict. |
| `PrivacyConfigError` | A `ValueError`: the value is missing where required, malformed, or the policy file cannot be read or lacks a rule for a class redact detects; or redact's export is not a readable file. |

A missing `redact` raises `LookupError` (exit 2 in the callers). The redact file is checked (exists, readable) on every `load`; only a successful import is kept, once per resolved path per process. A redact that fails while importing (a SyntaxError, or anything it raises) is `PrivacyConfigError` and is not kept, so the next `load` tries again. llm-client passes its own registry lookup as `resolver` and imports this lib once per process as `outbound_privacy`, so every Client holds the same `Gate` class.

Users: llm-client (`Client.privacy` is a `Gate`).

Copied files:

- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds `redact` by name.
- `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap for the tests.
