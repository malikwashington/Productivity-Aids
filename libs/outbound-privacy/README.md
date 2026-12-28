# outbound-privacy

The privacy decision for text that leaves for a model: a redaction policy for destination `llm`, or an approved opt-out. One file, `outbound_privacy.py`; depends on `redact`, found by name and only once a policy is set.

A config's `"privacy"` value is `{"policy": "<client policy file>", "approval_ref": "<decision id>"}`, or `{"policy": null, "approval_ref": "<decision id>"}` to opt out. The `approval_ref` names who decided, and callers record it on every audit event.

| Name | What it does |
|---|---|
| `load(spec, *, sends, base_dir, who, resolver=None)` | Returns a `Gate`, or None when `spec` is None and `sends` is false. A sending caller with no spec is refused, naming `who` (for example `"mode live"`). A relative policy path is read from `base_dir`. `resolver(name, export)` returns a module export's path from the caller's registry (LookupError when it has none), so the caller's registry decides where redact comes from; None means this lib's `_kitpath.resolve` starting from this lib's folder (not `base_dir`). |
| `Gate.redact_counts(text)` | The text rewritten with the policy's rule for `llm` (unchanged under the opt-out), and the count of replaced spans per label, for audit metadata. The one redaction path. |
| `Gate.redact_text(text)` | `redact_counts(text)[0]`. |
| `Gate.redaction_spans(text)` | Each span `redact_text` replaces, as `(start, end, replacement)` on `text`, in order (redact's `spans_for`); a span the policy keeps is not listed; none under the opt-out. For a caller that must cut text without cutting through a replaced value. |
| `Gate.changes(text)` | Whether the policy would rewrite `text`. An identifier, which is sent as it is, is refused when this is true. |
| `Gate.profile()` | `"policy <version> <sha256>"`, or `"opt-out (<approval_ref>)"`. |
| `Gate.approval_ref`, `Gate.policy` | The decision id, and redact's policy object (None under the opt-out). `gate["policy"]` reads the same, as callers did when the decision was a dict. |
| `PrivacyConfigError` | A `ValueError`: the value is missing where required, malformed, or the policy file cannot be read or lacks a rule for a class redact detects; or redact's export is not a readable file. |

Nothing of redact is kept between loads. Every `load` with a policy looks `redact` up through the resolver, checks that the export is a readable file, and executes it again from the path as the registry gives it (a link is not followed to pick the loader), so what redact checks while it is imported, the modules it needs, is checked each time. A missing `redact`, or a `LookupError` redact raises for a module it needs, is `LookupError` (exit 2 in the callers). An export that is not a readable file, or that fails otherwise while it is imported (a SyntaxError, or anything it raises), is `PrivacyConfigError`. The latest loaded redact is `sys.modules["outbound_privacy_redact"]`; a failed load leaves that entry as it was.

llm-client passes its own registry lookup as `resolver`. It executes this lib from the file its own registry names, once per file and content, so every Client built on one file holds the same `Gate` class; it never takes the lib by its bare module name. A module already imported as `outbound_privacy` is used only when it came from that same file and its `SOURCE_SHA256` (the file's bytes when it was imported) is the file's content now.

A `Gate` refuses to be pickled (`pickle.PicklingError`): it is a decision made in one process against one kit. llm-client pickles a Client without its gate and calls `load` again when the Client is unpickled, so the receiving process makes its own decision by the same checks.

Users: llm-client (`Client.privacy` is a `Gate`).

Copied files:

- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds `redact` by name.
- `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap for the tests.
